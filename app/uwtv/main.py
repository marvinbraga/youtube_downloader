# main.py
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, List, Tuple, Union

from fastapi import FastAPI, HTTPException, Depends, Query, BackgroundTasks, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse
from loguru import logger
import uuid

# Configura logging antes de qualquer outro import
from app.core.logging import setup_logging

setup_logging(level="INFO")

from app.models.video import TokenData, ClientAuth, SortOption
from app.models.audio import (
    AudioDownloadRequest,
    VideoDownloadRequest,
    TranscriptionRequest,
    TranscriptionResponse,
    TranscriptionProvider,
    TranscriptionItem,
    TranscriptionFailedItem,
    TranscriptionBatchRequest,
    TranscriptionBatchResponse,
    TranscriptionDownloadRequest,
    MediaType,
    PlaylistDownloadRequest,
    PlaylistTaskItem,
    PlaylistDownloadResponse,
)
from app.models.folder import (
    FolderCreate,
    FolderUpdate,
    FolderResponse,
    FolderTreeResponse,
    FolderWithItemsResponse,
    FolderPathResponse,
    MoveItemRequest,
    BulkMoveRequest,
    AlbumResponse,
    AlbumDetailResponse,
)
from app.services.configs import (
    video_mapping,
    AUDIO_DIR,
    audio_mapping,
    DOWNLOADS_DIR,
    TRANSCRIPTION_CONCURRENCY,
    DEFAULT_TRANSCRIPTION_PROVIDER,
    DEFAULT_TRANSCRIPTION_LANGUAGE,
    MAX_PLAYLIST_ENTRIES,
)
from app.services.storage import (
    get_storage,
)  # L1: hoisted from per-endpoint lazy imports.
from app.services.files import (
    scan_video_directory,
    generate_video_stream,
    generate_audio_stream,
)
from app.services.managers import (
    VideoStreamManager,
    AudioDownloadManager,
    VideoDownloadManager,
    majority_artist_from_names,
)
from app.services.securities import (
    AUTHORIZED_CLIENTS,
    create_access_token,
    verify_token,
    verify_token_sync,
    verify_stream_token,
    validate_security_config,
    ACCESS_TOKEN_EXPIRE_MINUTES,
)
from app.services.transcription.service import TranscriptionService
from app.services.transcription.errors import (
    INTERRUPTED_MESSAGE,
    NO_CONTENT_MESSAGE,
    describe_transcription_error,
)
from app.services.transcription.export import (
    build_transcriptions_zip,
    transcription_slug,
)
from app.services.transcription.jobs import TranscriptionJob, TranscriptionJobRegistry
from app.services.album_cleanup import wait_and_cleanup_album_errors
from app.services.downloaders import is_playlist_url

_album_cleanup_tasks: set[asyncio.Task] = set()
from app.services.sse_manager import sse_manager
from app.services.download_queue import download_queue, DownloadTask
from app.db.database import (
    init_db,
    migrate_json_to_sqlite,
    get_db_context,
    recompute_album_artists_from_tracks,
)
from app.db.models import Audio, Folder, Video
from app.db.repositories import (
    FolderRepository,
    AudioRepository,
    VideoRepository,
    load_media,
)
from app.uwtv.library_routes import router as library_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gerencia o ciclo de vida da aplicação"""
    # Startup
    # Validate security configuration first: SECRET_KEY is required (no public
    # fallback) and AUTHORIZED_CLIENTS, when set, must be well-formed.
    try:
        validate_security_config()
    except RuntimeError as exc:
        logger.error(f"Invalid security configuration, cannot start: {exc}")
        raise RuntimeError(f"Invalid security configuration: {exc}") from exc

    logger.info("Inicializando banco de dados SQLite...")
    await init_db()

    # Migrar dados do JSON se existirem
    logger.info("Verificando migração de dados JSON -> SQLite...")
    await migrate_json_to_sqlite()

    # Clear playlist-owner names from album.artist; use majority track artists
    logger.info("Recomputando artist de álbuns a partir das faixas...")
    await recompute_album_artists_from_tracks()

    # Configurar callbacks da fila de downloads
    download_queue.on_download_started = on_download_started_callback
    download_queue.on_download_progress = on_download_progress_callback
    download_queue.on_download_completed = on_download_completed_callback
    download_queue.on_download_failed = on_download_failed_callback
    download_queue.on_download_retry = on_download_retry_callback
    download_queue.on_download_cancelled = on_download_cancelled_callback

    # Validate cookie configuration at startup
    try:
        from app.services.configs import get_yt_dlp_cookies_opts

        get_yt_dlp_cookies_opts()
        logger.info("Cookie configuration validated successfully.")
    except ValueError as exc:
        logger.error(f"Invalid cookie configuration, cannot start: {exc}")
        raise RuntimeError(f"Invalid cookie configuration: {exc}") from exc

    # Validate storage configuration at startup
    try:
        from app.services.configs import validate_storage_config

        validate_storage_config()
        # Warm the storage cache: eager-init the singleton during startup so
        # the first request never races on the bare if-check in get_storage().
        storage = get_storage()
        logger.info(f"Storage configuration validated. Backend: {storage.backend_name}")
    except ValueError as exc:
        logger.error(f"Invalid storage configuration, cannot start: {exc}")
        raise RuntimeError(f"Invalid storage configuration: {exc}") from exc

    # Iniciar processamento da fila
    download_queue.start_processing()

    logger.info(
        f"Fila de transcrição: limite de {TRANSCRIPTION_CONCURRENCY} simultâneas"
    )

    # Recuperação de fila no startup: re-enfileira transcrições órfãs. O
    # _transcription_executor (módulo-level) já existe neste ponto e o banco já
    # foi inicializado/migrado acima — pré-requisitos para a recuperação.
    await recover_pending_transcriptions()

    logger.info("Aplicação iniciada com sucesso!")
    yield

    # Shutdown
    logger.info("Encerrando aplicação...")
    # Encerra o executor de transcrições sem bloquear o shutdown nem vazar
    # threads: cancela tarefas ainda enfileiradas e não aguarda as em execução.
    _transcription_executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="Video Streaming API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Categorias e trilhas de estudo (app/uwtv/library_routes.py)
app.include_router(library_router)

# Instâncias globais dos gerenciadores
stream_manager = VideoStreamManager()
audio_manager = AudioDownloadManager()
video_manager = VideoDownloadManager()

# Executor dedicado às transcrições. Limita quantas rodam em paralelo
# (TRANSCRIPTION_CONCURRENCY, default 2): apenas N workers existem, o restante
# das tarefas submetidas aguarda na fila interna do executor sem ocupar threads
# extras do pool padrão do Starlette. Isso evita o pico de memória que vinha
# matando o processo do servidor quando várias transcrições rodavam juntas.
_transcription_executor = ThreadPoolExecutor(
    max_workers=TRANSCRIPTION_CONCURRENCY,
    thread_name_prefix="transcribe",
)

# Jobs ativos por (media_type, id): impede envio duplicado e permite cancelar.
_transcription_jobs = TranscriptionJobRegistry()


# ---------------------------------------------------------------------------
# Núcleo reutilizável de enfileiramento de transcrição
# ---------------------------------------------------------------------------
#
# Tanto o endpoint POST /audio/transcribe quanto a recuperação de fila no
# startup precisam montar e submeter a MESMA tarefa de transcrição (resolução
# do caminho da mídia incl. S3 -> tempfile, checagem de cancelamento, escrita
# de status, submit ao executor dedicado). Para evitar duplicação, essa lógica
# vive em ``enqueue_transcription``. O endpoint mantém suas respostas HTTP
# (already-in-progress, already-ended, 404) inalteradas, mapeando o
# ``EnqueueOutcome`` retornado.


class EnqueueOutcome(str, Enum):
    """Resultado de uma tentativa de (re)enfileirar uma transcrição."""

    SUBMITTED = "submitted"  # tarefa submetida ao executor (status "queued")
    ALREADY_ENDED = "already_ended"  # já transcrito; nada a fazer (idempotente)
    IN_PROGRESS = "in_progress"  # já "queued"/"started"; não re-submeter
    NOT_FOUND = "not_found"  # arquivo/registro não encontrado


@dataclass
class EnqueueResult:
    """Retorno de ``enqueue_transcription``.

    ``transcription_file`` é o caminho .md resolvido (relativo a DOWNLOADS_DIR
    materializado em Path absoluto) quando aplicável — o endpoint o devolve ao
    cliente tal como antes.
    """

    outcome: EnqueueOutcome
    transcription_file: Optional[Path] = None
    detail: Optional[str] = None


async def _resolve_media_path(
    info: Dict[str, Any],
) -> Path:
    """Resolve o caminho local da mídia a partir do registro (áudio/vídeo).

    Para registros S3, materializa o objeto em um tempfile (o chamador é
    responsável por removê-lo após o uso — a closure de transcrição faz isso no
    ``finally``). Para registros locais, valida a existência em disco.
    """
    if info.get("storage_backend") == "s3" and info.get("s3_key"):
        storage = get_storage()
        media_path = await storage.download_to_temp(info["s3_key"])
        logger.info(
            f"Mídia S3 materializada em tempfile para transcrição: {media_path}"
        )
        return Path(media_path)
    # `path` vazio = download ainda não concluído; sem a checagem o resultado
    # seria o próprio DOWNLOADS_DIR, que existe.
    media_path = DOWNLOADS_DIR / (info.get("path") or "")
    if not info.get("path") or not media_path.exists():
        raise FileNotFoundError(str(media_path))
    return media_path


# Status em que há (ou deveria haver) um worker responsável pelo item.
_IN_FLIGHT_STATES = ("queued", "started")


async def _get_media_info(media_type: str, media_id: str) -> Optional[Dict[str, Any]]:
    if media_type == "audio":
        return await audio_manager.get_audio_info(media_id)
    return await video_manager.get_video_info(media_id)


async def _set_transcription_status(
    media_type: str, media_id: str, *args: Any, **kwargs: Any
) -> None:
    manager = audio_manager if media_type == "audio" else video_manager
    await manager.update_transcription_status(media_id, *args, **kwargs)


def _registered_transcription(transcription_path: Optional[str]) -> Optional[Path]:
    """Caminho absoluto do .md registrado na linha, se existir em disco."""
    if not transcription_path:
        return None
    full_path = DOWNLOADS_DIR / transcription_path
    return full_path if full_path.is_file() else None


async def _settle_unfinished_transcription(
    media_type: str,
    media_id: str,
    transcription_path: Optional[str],
    *,
    error: Optional[str] = None,
) -> str:
    """Define o status de um job que não concluiu (falha, cancelamento, restart).

    Se a linha ainda aponta para um .md existente, era uma retranscrição: volta
    para "ended" com o arquivo antigo. Senão, "error" com o motivo ou, quando
    ``error`` é ``None`` (cancelamento), "none". Retorna o status gravado.
    """
    if _registered_transcription(transcription_path) is not None:
        await _set_transcription_status(media_type, media_id, "ended")
        return "ended"
    if error is not None:
        await _set_transcription_status(media_type, media_id, "error", error=error)
        return "error"
    # String vazia porque a coluna é NOT NULL em audios
    await _set_transcription_status(media_type, media_id, "none", "")
    return "none"


def _build_transcribe_task(
    *,
    job: TranscriptionJob,
    info: Optional[Dict[str, Any]],
    media_type: str,
    media_path: Optional[Path],
    media_is_tempfile: bool,
    transcription_file: Path,
    provider: str,
    language: str,
):
    """Monta a closure ``transcribe_task`` executada pelo executor dedicado.

    ``media_path=None`` adia a materialização da mídia S3 para o worker.

    Toda escrita (status ou .md) acontece com ``job.lock`` e depois de
    ``_is_active()``: assim um cancelamento nunca é sobrescrito pelo worker, e
    o .md antigo só é trocado (``replace`` atômico) quando a nova transcrição
    está completa em um temporário no mesmo diretório.
    """
    media_id = info["id"] if info else None

    def _current_row() -> Optional[Dict[str, Any]]:
        return asyncio.run(_get_media_info(media_type, media_id))

    def _is_active() -> bool:
        """Falso se cancelado, ou se a linha sumiu ou saiu da fila."""
        if job.cancelled:
            return False
        if media_id is None:
            return True
        try:
            row = _current_row()
        except Exception as exc:
            logger.warning(f"Falha ao reler status da transcrição {media_id}: {exc}")
            return True
        return bool(row) and row.get("transcription_status") in _IN_FLIGHT_STATES

    def _set_status(*args: Any) -> None:
        if media_id is not None:
            asyncio.run(_set_transcription_status(media_type, media_id, *args))

    def _record_failure(exc: Exception) -> None:
        with job.lock:
            if not _is_active():
                logger.info(f"Transcrição cancelada pelo usuário (após erro): {exc}")
                return
            logger.exception(f"Erro na tarefa de transcrição: {exc}")
            if media_id is None:
                return
            row = _current_row() or {}
            job.finished = True
            status = asyncio.run(
                _settle_unfinished_transcription(
                    media_type,
                    media_id,
                    row.get("transcription_path"),
                    error=describe_transcription_error(exc),
                )
            )
            if status == "ended":
                logger.warning(
                    f"Retranscrição de {media_id} falhou; transcrição anterior mantida"
                )

    def transcribe_task():
        source_path = media_path
        partial_file = transcription_file.with_name(f".{uuid.uuid4().hex}.md.part")
        try:
            with job.lock:
                if not _is_active():
                    logger.info(
                        "Transcrição cancelada enquanto enfileirada; "
                        "abortando antes de iniciar."
                    )
                    return
                # Worker pegou a tarefa de fato: agora sim vira "started".
                _set_status("started")

            if source_path is None:
                source_path = asyncio.run(_resolve_media_path(info))

            replaces_existing = transcription_file.exists() or (
                media_id is not None
                and _registered_transcription(
                    (_current_row() or {}).get("transcription_path")
                )
                is not None
            )

            docs = TranscriptionService.transcribe_audio(
                file_path=str(source_path),
                provider=TranscriptionProvider(provider),
                language=language,
                strict=replaces_existing,
            )
            # Texto vazio não substitui uma transcrição existente.
            if not docs or (
                replaces_existing and not any(d.page_content.strip() for d in docs)
            ):
                raise RuntimeError(NO_CONTENT_MESSAGE)

            with job.lock:
                if not _is_active():
                    logger.info(
                        "Transcrição cancelada pelo usuário; resultado descartado."
                    )
                    return
                TranscriptionService.save_transcription(docs, str(partial_file))
                partial_file.replace(transcription_file)
                job.finished = True
                try:
                    _set_status(
                        "ended", str(transcription_file.relative_to(DOWNLOADS_DIR))
                    )
                except Exception:
                    job.finished = False
                    raise
            logger.success(f"Transcrição concluída: {transcription_file}")
        except Exception as exc:
            try:
                _record_failure(exc)
            except Exception as status_exc:
                logger.exception(
                    f"Falha ao registrar erro da transcrição: {status_exc}"
                )
        finally:
            _transcription_jobs.release(job)
            partial_file.unlink(missing_ok=True)
            # Mídia materializada do S3 em /tmp: remove em sucesso OU erro.
            if media_is_tempfile and source_path is not None:
                _cleanup_tempfile(source_path)

    return transcribe_task


async def enqueue_transcription(
    file_id: str,
    provider: str,
    language: str,
    *,
    is_video: bool = False,
    force: bool = False,
    media_type: Optional[str] = None,
    overwrite: bool = False,
    defer_download: bool = False,
) -> EnqueueResult:
    """Resolve, prepara e submete a transcrição de ``file_id`` ao executor.

    Núcleo reutilizado pelos endpoints de transcrição e pela recuperação de fila
    no startup. NÃO levanta HTTPException (pode rodar fora de um contexto HTTP)
    — sinaliza o resultado via ``EnqueueResult.outcome``.

    Comportamento:
      * Resolve o registro. Com ``media_type``, só naquela tabela e sem busca em
        disco (ids de áudio e vídeo podem colidir). Sem ele, áudio→vídeo→busca;
        ``is_video`` é a dica da recuperação para pular direto ao vídeo.
      * Idempotência: se já existe transcrição -> ``ALREADY_ENDED`` (vale mesmo
        com ``force=True``), exceto com ``overwrite=True``, que retranscreve
        mantendo o .md atual até a nova dar certo.
      * Se já "queued"/"started" -> ``IN_PROGRESS``, também com ``overwrite``. A
        recuperação passa ``force=True`` para PULAR essa guarda: itens órfãos
        estão justamente em "queued"/"started".
      * Caso contrário: marca "queued" junto com provider e idioma, monta a task
        e submete ao executor; retorna ``SUBMITTED`` com o
        ``transcription_file``. Com ``force`` em item já "queued", a linha não é
        regravada: mantém as opções e a posição do envio original.
      * ``defer_download`` deixa o download da mídia S3 para o worker (lote).
    """
    info: Optional[Dict[str, Any]] = None
    media_path: Optional[Path] = None

    if media_type is not None:
        lookup_order = [media_type]
    else:
        lookup_order = ["video"] if is_video else ["audio", "video"]
    kind = lookup_order[0]
    for kind in lookup_order:
        info = await _get_media_info(kind, file_id)
        if info is not None:
            break

    is_s3 = bool(info and info.get("storage_backend") == "s3" and info.get("s3_key"))

    if info is not None:
        # Mídia S3 só é baixada depois das checagens abaixo.
        if not is_s3:
            try:
                media_path = await _resolve_media_path(info)
            except FileNotFoundError as exc:
                label = "áudio" if kind == "audio" else "vídeo"
                detail = f"Arquivo de {label} não encontrado: {exc}"
                logger.error(detail)
                return EnqueueResult(EnqueueOutcome.NOT_FOUND, detail=detail)

        transcription_status = info.get("transcription_status", "none")

        if transcription_status == "ended" and not overwrite:
            registered = _registered_transcription(info.get("transcription_path"))
            if registered is not None:
                logger.info(f"Transcrição já existe: {registered}")
                return EnqueueResult(
                    EnqueueOutcome.ALREADY_ENDED, transcription_file=registered
                )
        elif transcription_status in _IN_FLIGHT_STATES and not force:
            logger.info(f"Transcrição já está em andamento para: {file_id}")
            return EnqueueResult(EnqueueOutcome.IN_PROGRESS)
        elif transcription_status == "error":
            logger.warning("Erro anterior na transcrição. Tentando novamente.")
    else:
        not_found = EnqueueResult(
            EnqueueOutcome.NOT_FOUND,
            detail=f"Arquivo de áudio/vídeo não encontrado: {file_id}",
        )
        if media_type is not None:
            logger.error(f"{media_type} não encontrado: '{file_id}'")
            return not_found
        # Sem registro: tenta localizar o arquivo por busca no disco local.
        try:
            media_path = await TranscriptionService.find_audio_file(file_id)
            logger.debug(f"Arquivo encontrado por busca: {media_path}")
        except FileNotFoundError:
            logger.error(f"Arquivo de áudio/vídeo não encontrado: '{file_id}'")
            return not_found

    # Caminho do .md derivado da coluna `path` do registro (sempre relativa a
    # DOWNLOADS_DIR), pois para registros S3 media_path é um /tmp/... e os
    # irmãos dele não ficam sob DOWNLOADS_DIR. Fallback (sem registro):
    # media_path é um arquivo real em disco sob DOWNLOADS_DIR.
    if info and info.get("path"):
        transcription_file = DOWNLOADS_DIR / Path(info["path"]).with_suffix(".md")
    elif media_path is not None:
        transcription_file = media_path.with_suffix(".md")
    else:
        return EnqueueResult(
            EnqueueOutcome.NOT_FOUND, detail=f"Mídia sem caminho registrado: {file_id}"
        )

    # .md em disco que a linha não referencia: ao sobrescrever, é registrado já
    # no enfileiramento para poder ser restaurado se a retranscrição não concluir.
    unregistered_path: Optional[str] = None
    if transcription_file.exists():
        rel_path = str(transcription_file.relative_to(DOWNLOADS_DIR))
        if not overwrite:
            logger.info(f"Transcrição já existe: {transcription_file}")
            if info:
                await _set_transcription_status(kind, info["id"], "ended", rel_path)
            return EnqueueResult(
                EnqueueOutcome.ALREADY_ENDED, transcription_file=transcription_file
            )
        if info and _registered_transcription(info.get("transcription_path")) is None:
            unregistered_path = rel_path

    if is_s3 and not defer_download:
        media_path = await _resolve_media_path(info)

    # Reserva síncrona: dois pedidos simultâneos não geram dois jobs.
    job_key = (kind, info["id"]) if info else ("file", str(media_path))
    job = _transcription_jobs.claim(job_key)
    if job is None:
        logger.info(f"Transcrição já está em andamento para: {file_id}")
        if is_s3 and media_path is not None:
            _cleanup_tempfile(media_path)
        return EnqueueResult(EnqueueOutcome.IN_PROGRESS)

    marked_queued = False
    try:
        # Garante o diretório de saída (o dir-pai da mídia pode ter sido limpo
        # após upload para S3).
        transcription_file.parent.mkdir(parents=True, exist_ok=True)

        # O item entra como "queued"; só vira "started" dentro de
        # transcribe_task, quando um worker do executor pega a tarefa.
        if info:
            if not (force and info.get("transcription_status") == "queued"):
                extra = (unregistered_path,) if unregistered_path else ()
                await _set_transcription_status(
                    kind,
                    info["id"],
                    "queued",
                    *extra,
                    provider=provider,
                    language=language,
                )
            marked_queued = True

        # Se já houver TRANSCRIPTION_CONCURRENCY transcrições rodando, esta
        # aguarda na fila interna do executor.
        _transcription_executor.submit(
            _build_transcribe_task(
                job=job,
                info=info,
                media_type=kind,
                media_path=media_path,
                media_is_tempfile=is_s3,
                transcription_file=transcription_file,
                provider=provider,
                language=language,
            )
        )
    except Exception as exc:
        _transcription_jobs.release(job)
        if is_s3 and media_path is not None:
            _cleanup_tempfile(media_path)
        if marked_queued:
            await _settle_unfinished_transcription(
                kind,
                info["id"],
                unregistered_path or info.get("transcription_path"),
                error=describe_transcription_error(exc),
            )
        raise

    return EnqueueResult(
        EnqueueOutcome.SUBMITTED, transcription_file=transcription_file
    )


def _cleanup_tempfile(path: Path) -> None:
    """Remove um tempfile S3 best-effort, logando falhas sem propagar."""
    try:
        Path(path).unlink(missing_ok=True)
    except Exception as cleanup_err:
        logger.warning(f"Falha ao remover tempfile S3 {path}: {cleanup_err}")


# Estados de transcrição que ficam órfãos quando o servidor reinicia: a fila
# vivia só na memória do executor, então itens "queued" (esperando) e "started"
# (que estavam rodando) nunca mais progridem após um restart.
_PENDING_TRANSCRIPTION_STATES = list(_IN_FLIGHT_STATES)


def _recovery_options(media: Union[Audio, Video]) -> Tuple[str, str]:
    """Provider e idioma do envio original; o que faltar cai no default.

    Falta em linhas enfileiradas antes de as colunas existirem; um provider
    desconhecido (removido do enum) também cai no default.
    """
    provider = media.transcription_provider
    try:
        provider = TranscriptionProvider(provider).value
    except ValueError:
        if provider:
            logger.warning(
                f"Recuperação de fila: provider '{provider}' de {media.id} "
                f"desconhecido; usando '{DEFAULT_TRANSCRIPTION_PROVIDER}'"
            )
        provider = DEFAULT_TRANSCRIPTION_PROVIDER
    return provider, media.transcription_language or DEFAULT_TRANSCRIPTION_LANGUAGE


async def recover_pending_transcriptions() -> int:
    """Recupera transcrições órfãs no startup.

    Busca áudios E vídeos com ``transcription_status`` em ("queued","started").
    Para cada item:
      * com transcrição anterior registrada e em disco (era uma retranscrição):
        volta para "ended" com o .md antigo, sem re-enfileirar.
      * ``queued`` (nunca chegou a rodar; só perdeu a fila in-memory): re-enfileira
        com ``enqueue_transcription(..., force=True)`` e o provider/idioma do
        envio original (ver ``_recovery_options``), na ordem em que os itens
        foram enviados, áudios e vídeos juntos. A linha não é regravada, então
        a ordem e as opções sobrevivem a restarts seguidos.
      * ``started`` (worker em voo quando o processo morreu — OOM, kill, crash):
        NÃO re-enfileira. Marca ``error`` com o motivo, para a UI tostar e
        voltar a "Não transcrito". Re-submeter um job que já OOM-matou o container
        geraria um loop infinito de restarts.

    Idempotência: itens já "ended" não são selecionados pela query, e a própria
    ``enqueue_transcription`` retorna ``ALREADY_ENDED`` se o arquivo .md já
    existir, sem re-submeter. Erros são tratados por item — uma falha não aborta
    o startup nem impede a recuperação dos demais. Retorna quantos itens
    ``queued`` foram de fato re-submetidos (órfãos ``started`` não entram na
    contagem).
    """
    try:
        async with get_db_context() as session:
            audios = await AudioRepository(session).get_by_transcription_status(
                _PENDING_TRANSCRIPTION_STATES
            )
            videos = await VideoRepository(session).get_by_transcription_status(
                _PENDING_TRANSCRIPTION_STATES
            )
    except Exception as exc:
        logger.exception(
            f"Recuperação de fila: falha ao listar transcrições pendentes: {exc}"
        )
        return 0

    pending = [*audios, *videos]
    if not pending:
        logger.info("Recuperação de fila: nenhuma transcrição pendente encontrada.")
        return 0

    # Linhas enfileiradas antes de a coluna existir não têm o momento do envio;
    # nelas, modified_date é a melhor aproximação.
    pending.sort(key=lambda m: m.transcription_queued_at or m.modified_date)

    logger.info(
        f"Recuperação de fila: {len(pending)} transcrição(ões) pendente(s) "
        f"encontrada(s) ({len(audios)} áudio, {len(videos)} vídeo)."
    )

    recovered = 0

    async def _recover_one(media: Union[Audio, Video]) -> None:
        nonlocal recovered
        file_id = media.id
        transcription_path = media.transcription_path
        is_video = isinstance(media, Video)
        kind = "vídeo" if is_video else "áudio"
        media_type = "video" if is_video else "audio"
        try:
            # Retranscrição interrompida: a transcrição anterior continua válida.
            if _registered_transcription(transcription_path) is not None:
                await _settle_unfinished_transcription(
                    media_type, file_id, transcription_path
                )
                logger.warning(
                    f"Recuperação de fila: retranscrição de {kind} {file_id} "
                    f"interrompida; transcrição anterior mantida."
                )
                return

            # started: o worker em voo sumiu com o processo (OOM/kill/crash).
            # Não re-enfileira — um job que já derrubou o container voltaria a
            # fazê-lo. Marca error para a UI tostar e resetar o badge.
            if media.transcription_status == "started":
                await _settle_unfinished_transcription(
                    media_type, file_id, transcription_path, error=INTERRUPTED_MESSAGE
                )
                logger.warning(
                    f"Recuperação de fila: {kind} {file_id} estava 'started' quando "
                    f"o processo morreu; job em voo marcado como 'error' "
                    f"(não re-enfileirado) para a UI exibir o erro e voltar a "
                    f"'Não transcrito'."
                )
                return

            # queued: só perdeu a fila in-memory. force=True bypassa a guarda
            # in-progress (o órfão já está "queued"; sem isso o re-enfileiramento
            # seria um no-op silencioso).
            provider, language = _recovery_options(media)
            result = await enqueue_transcription(
                file_id,
                provider=provider,
                language=language,
                is_video=is_video,
                force=True,
                # Não baixa mídia S3 antes de o servidor começar a atender.
                defer_download=True,
            )
            if result.outcome is EnqueueOutcome.SUBMITTED:
                recovered += 1
                logger.info(
                    f"Recuperação de fila: {kind} {file_id} re-submetido ao executor."
                )
            else:
                logger.info(
                    f"Recuperação de fila: {kind} {file_id} pulado "
                    f"(outcome={result.outcome.value})."
                )
        except Exception as exc:
            logger.exception(
                f"Recuperação de fila: falha ao re-enfileirar {kind} {file_id}: {exc}"
            )

    for media in pending:
        await _recover_one(media)

    logger.info(
        f"Recuperação de fila: {recovered} transcrições re-enfileiradas no startup."
    )
    return recovered


# Callbacks da fila de downloads
async def on_download_started_callback(task: DownloadTask):
    await sse_manager.download_started(
        task.audio_id, f"Download iniciado na fila (posição: {task.priority})"
    )


async def on_download_progress_callback(task: DownloadTask, progress: int):
    await sse_manager.download_progress(task.audio_id, progress)


async def on_download_completed_callback(task: DownloadTask):
    await sse_manager.download_completed(task.audio_id, "Download concluído pela fila")


async def on_download_failed_callback(task: DownloadTask, error: str):
    # Só falhas definitivas chegam aqui (retries pendentes usam o callback abaixo).
    await sse_manager.download_error(task.audio_id, error)


async def on_download_retry_callback(task: DownloadTask, error: str):
    # Retry pendente não é erro final: notifica como progresso.
    await sse_manager.download_progress(
        task.audio_id,
        0,
        f"Falha temporária, nova tentativa {task.retry_count}/{task.max_retries} "
        f"agendada: {error[:200]}",
    )


async def on_download_cancelled_callback(task: DownloadTask):
    await sse_manager.download_error(task.audio_id, "Download cancelado pelo usuário")


@app.post("/auth/token", response_model=TokenData)
async def login_for_access_token(client: ClientAuth):
    """Endpoint para autenticação do cliente"""
    if (
        client.client_id not in AUTHORIZED_CLIENTS
        or AUTHORIZED_CLIENTS[client.client_id]["secret"] != client.client_secret
    ):
        logger.error("Credenciais inválidas.")
        raise HTTPException(status_code=401, detail="Credenciais inválidas")

    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": client.client_id}, expires_delta=access_token_expires
    )

    result = {"access_token": access_token, "token_type": "bearer"}
    logger.debug(f"Credenciais: {result}")
    return result


@app.get("/videos")
async def list_videos(
    sort_by: SortOption = Query(SortOption.NONE),
    token_data: dict = Depends(verify_token),
):
    """Lista todos os vídeos (requer autenticação)"""
    logger.debug(f"Listando vídeos. Token: {token_data}")
    try:
        videos = scan_video_directory(sort_by)
        return {"videos": videos}
    except Exception as e:
        logger.error(f"Erro ao listar vídeos: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao listar vídeos: {str(e)}")


@app.get("/video/list-downloads")
async def list_video_downloads(token_data: dict = Depends(verify_token)):
    """Lista todos os vídeos baixados"""
    try:
        logger.debug("Listando vídeos do banco de dados")

        videos = await video_manager.get_all_videos()

        logger.info(f"Encontrados {len(videos)} vídeos")
        return {"videos": videos}
    except Exception as e:
        logger.exception(f"Erro ao listar vídeos: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao listar vídeos: {str(e)}")


@app.get("/video/{video_id}")
async def stream_video(video_id: str, token_data: dict = Depends(verify_token)):
    """Stream de vídeo (legacy mapping fast-path; falls back to DB for S3 rows)."""
    # L3: `video_mapping` is an in-memory dict populated by VideoDownloadManager
    # at download time. It's a fast path for the common case (local backend,
    # session-warm). When the lookup misses we fall through to the DB, which:
    #   (a) handles S3-backed rows (no mapping entry by design — we redirect),
    #   (b) handles process-restart cases (mapping is lost; DB is the source of
    #       truth), and
    #   (c) handles stale mappings pointing at a deleted/missing file.
    # Net effect: the mapping is a cache; the DB is the system of record.
    if video_id in video_mapping:
        video_source = video_mapping[video_id]

        if isinstance(video_source, str) and video_source.startswith("http"):
            logger.debug(f"Iniciando streaming do YouTube: {video_source}")
            return StreamingResponse(
                stream_manager.stream_youtube_video(video_source),
                media_type="video/mp4",
            )

        video_path = video_source
        content_types = {".mp4": "video/mp4", ".webm": "video/webm"}
        content_type = content_types.get(video_path.suffix.lower())
        if not content_type:
            logger.error("Formato de vídeo não suportado.")
            raise HTTPException(
                status_code=400, detail="Formato de vídeo não suportado"
            )
        return StreamingResponse(
            generate_video_stream(video_path), media_type=content_type
        )

    # Not in mapping — could be an S3-backed row. Look it up in the DB.
    video_info = await video_manager.get_video_info(video_id)
    if not video_info:
        video_info = await video_manager.get_video_by_youtube_id(video_id)
    if not video_info:
        logger.error("Vídeo não encontrado.")
        raise HTTPException(status_code=404, detail="Vídeo não encontrado")

    backend = video_info.get("storage_backend", "local")
    if backend == "s3" and video_info.get("s3_key"):
        storage = get_storage()
        url = await storage.get_url(
            video_info["s3_key"], filename=video_info.get("name")
        )
        return RedirectResponse(url=url, status_code=302)

    # Local row that wasn't yet mapped — serve directly from disk.
    relative_path = video_info.get("path", "")
    video_path = DOWNLOADS_DIR / relative_path
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Vídeo não encontrado")
    content_types = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
    }
    content_type = content_types.get(video_path.suffix.lower(), "video/mp4")
    return StreamingResponse(generate_video_stream(video_path), media_type=content_type)


@app.get("/audios/{audio_id}/stream/")
async def stream_audio(audio_id: str, token_data: dict = Depends(verify_token)):
    """Streaming de áudio (legacy mapping fast-path; falls back to DB for S3 rows)."""
    try:
        logger.debug(f"Solicitado streaming do áudio: {audio_id}")

        # L3: `audio_mapping` is an in-memory cache populated by
        # AudioDownloadManager at download time. Same semantics as
        # `video_mapping` (see stream_video for the full note): a fast path
        # for local files in a warm process, with graceful fallback to the DB
        # for S3-backed rows, post-restart lookups, and stale-mapping cases.
        if audio_id in audio_mapping:
            audio_path = audio_mapping[audio_id]
            if audio_path.exists():
                content_type = "audio/mp4"
                suffix = audio_path.suffix.lower()
                if suffix == ".m4a":
                    content_type = "audio/mp4"
                elif suffix == ".mp3":
                    content_type = "audio/mpeg"
                elif suffix == ".wav":
                    content_type = "audio/wav"
                elif suffix == ".ogg":
                    content_type = "audio/ogg"
                logger.info(
                    f"Streaming áudio local {audio_id}: {audio_path} ({content_type})"
                )
                return StreamingResponse(
                    generate_audio_stream(audio_path), media_type=content_type
                )
            logger.warning(
                f"Mapeamento aponta para arquivo inexistente: {audio_path}; "
                f"caindo no DB para resolução."
            )

        # Not in mapping (or stale mapping) — look up in DB.
        audio_info = await audio_manager.get_audio_info(audio_id)
        if not audio_info:
            logger.warning(f"Áudio não encontrado no mapeamento nem no DB: {audio_id}")
            raise HTTPException(status_code=404, detail="Áudio não encontrado")

        backend = audio_info.get("storage_backend", "local")
        if backend == "s3" and audio_info.get("s3_key"):
            storage = get_storage()
            url = await storage.get_url(
                audio_info["s3_key"], filename=audio_info.get("name")
            )
            return RedirectResponse(url=url, status_code=302)

        # Local row, not in mapping (rare — should only happen if mapping
        # wasn't rebuilt after app restart). Serve from disk.
        audio_file_path = AUDIO_DIR.parent / audio_info["path"]
        if not audio_file_path.exists():
            raise HTTPException(
                status_code=404, detail="Arquivo de áudio não encontrado"
            )
        content_type = "audio/mp4"
        suffix = audio_file_path.suffix.lower()
        if suffix == ".mp3":
            content_type = "audio/mpeg"
        elif suffix == ".wav":
            content_type = "audio/wav"
        return StreamingResponse(
            generate_audio_stream(audio_file_path), media_type=content_type
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao fazer streaming do áudio {audio_id}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Erro interno ao fazer streaming do áudio: {str(e)}",
        )


@app.get("/audio/check_exists")
async def check_audio_exists(
    youtube_url: str, token_data: dict = Depends(verify_token)
):
    """Verifica se um áudio de um vídeo do YouTube já foi baixado"""
    try:
        logger.info(f"Verificando se áudio já existe para URL: {youtube_url}")

        youtube_id = audio_manager.extract_youtube_id(youtube_url)

        if not youtube_id:
            logger.warning(
                f"Não foi possível extrair o ID do YouTube da URL: {youtube_url}"
            )
            return {"exists": False, "message": "URL inválida ou não reconhecida"}

        # Busca no banco de dados
        audio_info = await audio_manager.get_audio_by_youtube_id(youtube_id)

        if not audio_info:
            logger.info(f"Áudio com ID '{youtube_id}' não encontrado no sistema")
            return {"exists": False, "message": "Áudio não encontrado no sistema"}

        download_status = audio_info.get("download_status", "unknown")

        if download_status not in ["ready", "completed"]:
            logger.info(
                f"Áudio com ID '{youtube_id}' existe mas não foi baixado. Status: {download_status}"
            )
            return {
                "exists": False,
                "message": f"Áudio existe mas não foi baixado completamente (status: {download_status})",
                "audio_info": audio_info,
            }

        # Verifica se o arquivo existe
        if audio_info.get("path"):
            audio_file_path = AUDIO_DIR.parent / audio_info["path"]
            if not audio_file_path.exists():
                logger.warning(f"Arquivo não encontrado: {audio_file_path}")
                return {
                    "exists": False,
                    "message": "Áudio registrado mas arquivo não encontrado",
                    "audio_info": audio_info,
                }

            file_size = audio_file_path.stat().st_size
            if file_size == 0:
                logger.warning(f"Arquivo vazio: {audio_file_path}")
                return {
                    "exists": False,
                    "message": "Áudio existe mas o arquivo está vazio",
                    "audio_info": audio_info,
                }
        else:
            logger.warning("Áudio sem caminho definido")
            return {
                "exists": False,
                "message": "Áudio registrado mas caminho não definido",
                "audio_info": audio_info,
            }

        logger.info(f"Áudio com ID '{youtube_id}' já existe e foi baixado")
        return {
            "exists": True,
            "message": "Este áudio já foi baixado com sucesso",
            "audio_info": audio_info,
        }

    except Exception as e:
        logger.exception(f"Erro ao verificar existência do áudio: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao verificar existência do áudio: {str(e)}"
        )


async def _assign_downloaded_audio_to_album(audio_id: str, folder_id: str) -> None:
    """Attach a standalone download to an existing album. No album cleanup."""
    async with get_db_context() as session:
        folder_repo = FolderRepository(session)
        folder = await folder_repo.get_by_id(folder_id)
        if folder is None:
            raise HTTPException(
                status_code=404, detail=f"Pasta não encontrada: {folder_id}"
            )
        if (folder.kind or "folder") != "album":
            raise HTTPException(
                status_code=400,
                detail=f"A pasta informada não é um álbum: {folder_id}",
            )
        audio_repo = AudioRepository(session)
        existing = await audio_repo.get_by_folder(folder_id)
        max_track = 0
        for track in existing:
            track_number = track.track_number
            if track_number is not None and track_number > max_track:
                max_track = track_number
        await audio_repo.update(
            audio_id, folder_id=folder_id, track_number=max_track + 1
        )
        logger.info(
            f"Áudio {audio_id} associado ao álbum {folder_id} (faixa {max_track + 1})"
        )


@app.post("/audio/download")
async def download_audio(
    request: AudioDownloadRequest,
    background_tasks: BackgroundTasks,
    token_data: dict = Depends(verify_token),
):
    """Faz o download apenas do áudio de um vídeo do YouTube"""
    # Guarda fora do try: HTTPException é subclasse de Exception e seria
    # reembrulhada como 500 pelo handler abaixo se levantada dentro dele.
    if is_playlist_url(str(request.url)):
        raise HTTPException(
            status_code=400,
            detail=(
                "URL de playlist detectada. Use o endpoint POST /audio/playlist "
                "para baixar playlists."
            ),
        )

    try:
        logger.info(f"Solicitação de download de áudio: {request.url}")

        # Registra o áudio com status 'downloading'
        try:
            audio_id = await audio_manager.register_audio_for_download(str(request.url))
            logger.info(f"Áudio registrado com ID: {audio_id}")
        except Exception as e:
            logger.error(f"Erro ao registrar áudio: {str(e)}")
            raise HTTPException(
                status_code=500, detail=f"Erro ao registrar áudio: {str(e)}"
            )

        album_folder_id = (request.folder_id or "").strip()
        if album_folder_id:
            await _assign_downloaded_audio_to_album(audio_id, album_folder_id)

        # Adicionar à fila de downloads
        task_id = await download_queue.add_download(
            audio_id=audio_id,
            url=str(request.url),
            high_quality=request.high_quality,
            priority=0,
        )

        return {
            "status": "processando",
            "message": "O áudio foi registrado e adicionado à fila de downloads",
            "audio_id": audio_id,
            "task_id": task_id,
            "url": str(request.url),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao iniciar download de áudio: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao iniciar download de áudio: {str(e)}"
        )


def _is_downloaded_or_pending(item: Optional[dict]) -> bool:
    """True for a known item that is not in error (it is skipped on import)."""
    return item is not None and item.get("download_status", "") not in ("error", "")


async def _resolve_playlist_folder(
    *,
    kind: str,
    name: str,
    source_url: str,
    external_playlist_id: Optional[str],
    cover_url: Optional[str],
    artist: Optional[str],
    existing_items: List[dict],
) -> tuple[str, bool]:
    """Return ``(folder_id, reused)`` for a playlist import.

    Re-importing the same playlist must not create a second album/collection.
    A folder of ``kind`` is reused when it is already linked to
    ``external_playlist_id``; failing that, a folder of ``kind`` not linked
    to any playlist that holds most of this playlist's already-downloaded
    items, and whose items are mostly from this playlist (a folder made by
    hand, or before the playlist id was stored). A folder linked to another
    playlist is never taken. A reused folder gets the
    playlist link and empty metadata filled in, so the next import finds it by
    id. Only when neither exists is a new folder created.
    """
    async with get_db_context() as session:
        folder_repo = FolderRepository(session)

        folder: Optional[Folder] = None
        if external_playlist_id:
            folder = await folder_repo.get_by_external_playlist_id(
                external_playlist_id, kind
            )

        if folder is None:
            counts = Counter(
                item["folder_id"] for item in existing_items if item.get("folder_id")
            )
            media_key = "audios" if kind == "album" else "videos"
            for candidate_id, shared in counts.most_common():
                # Majority both ways: most of the playlist's known items are
                # there, and most of the folder is this playlist. A large
                # hand-made folder sharing a few tracks is never taken over.
                if shared * 2 <= len(existing_items):
                    break
                candidate = await folder_repo.get_by_id(candidate_id)
                if (
                    candidate is None
                    or candidate.kind != kind
                    or candidate.external_playlist_id
                ):
                    continue
                folder_total = (await folder_repo.count_items(candidate_id))[media_key]
                if shared * 2 > folder_total:
                    folder = candidate
                    break

        if folder is not None:
            backfill: Dict[str, Any] = {}
            if external_playlist_id and not folder.external_playlist_id:
                backfill["external_playlist_id"] = external_playlist_id
            if source_url and not folder.source_url:
                backfill["source_url"] = source_url
            if cover_url and not folder.cover_url:
                backfill["cover_url"] = cover_url
            if artist and not folder.artist:
                backfill["artist"] = artist[:500]
            if backfill:
                await folder_repo.update(folder.id, **backfill)
            return folder.id, True

        created = await folder_repo.create(
            Folder(
                name=name[:255],
                description="Playlist",
                icon="playlist",
                kind=kind,
                source_url=source_url,
                external_playlist_id=external_playlist_id,
                cover_url=cover_url,
                artist=(artist[:500] if artist else None),
            )
        )
        return created.id, False


@app.post("/audio/playlist", response_model=PlaylistDownloadResponse)
async def download_audio_playlist(
    request: PlaylistDownloadRequest,
    token_data: dict = Depends(verify_token),
):
    try:
        logger.info(f"Audio playlist download requested: {request.url}")

        try:
            playlist_info = await audio_manager.extract_playlist_info(str(request.url))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        entries = playlist_info["entries"]
        playlist_title = playlist_info["title"]
        playlist_url = playlist_info["webpage_url"]
        cover_url = playlist_info.get("thumbnail")
        if not cover_url and entries:
            cover_url = f"https://i.ytimg.com/vi/{entries[0]['id']}/hqdefault.jpg"
        # Music fields / majority track artist only — never playlist owner/uploader
        artist = playlist_info.get("album_artist")
        if not artist:
            artist = majority_artist_from_names(
                [e.get("artist") for e in entries],
                total=len(entries),
            )
        external_playlist_id = playlist_info.get("playlist_id")

        if len(entries) > MAX_PLAYLIST_ENTRIES:
            raise HTTPException(
                status_code=400,
                detail=f"A playlist tem {len(entries)} itens; o máximo permitido é {MAX_PLAYLIST_ENTRIES}.",
            )

        logger.info(f"Playlist '{playlist_title}' found with {len(entries)} entries")

        existing_by_id = {
            entry["id"]: await audio_manager.get_audio_by_youtube_id(entry["id"])
            for entry in entries
        }

        folder_id, reused_folder = await _resolve_playlist_folder(
            kind="album",
            name=playlist_title,
            source_url=playlist_url,
            external_playlist_id=external_playlist_id,
            cover_url=cover_url,
            artist=artist,
            existing_items=[
                item
                for item in existing_by_id.values()
                if _is_downloaded_or_pending(item)
            ],
        )

        logger.info(
            f"Album folder {'reused' if reused_folder else 'created'}: "
            f"{folder_id} ('{playlist_title}')"
        )

        tasks: List[PlaylistTaskItem] = []
        queued_count = 0
        skipped_count = 0
        failed_count = 0

        for track_number, entry in enumerate(entries, start=1):
            video_id = entry["id"]
            title = entry["title"]
            watch_url = entry["url"]
            entry_artist = entry.get("artist")
            if isinstance(entry_artist, str):
                entry_artist = entry_artist[:500]
            else:
                entry_artist = None

            # Fresh lookup: a video repeated in the playlist was registered
            # by its first occurrence and must be skipped here.
            existing = await audio_manager.get_audio_by_youtube_id(video_id)
            already_exists = _is_downloaded_or_pending(existing)

            if already_exists and request.skip_existing:
                async with get_db_context() as session:
                    repo = AudioRepository(session)
                    update_kwargs = {"track_number": track_number}
                    if existing.get("folder_id") is None:
                        update_kwargs["folder_id"] = folder_id
                    if entry_artist:
                        update_kwargs["artist"] = entry_artist
                    await repo.update(existing["id"], **update_kwargs)

                tasks.append(
                    PlaylistTaskItem(
                        item_id=existing["id"],
                        youtube_id=video_id,
                        item_type="audio",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=True,
                    )
                )
                skipped_count += 1
                logger.debug(f"Skipped existing audio: {video_id}")
                continue

            try:
                audio_id = await audio_manager.register_audio_for_download(watch_url)
            except Exception as reg_err:
                logger.error("Failed to register {}: {}", video_id, str(reg_err)[:200])
                tasks.append(
                    PlaylistTaskItem(
                        item_id=None,
                        youtube_id=video_id,
                        item_type="audio",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=False,
                    )
                )
                failed_count += 1
                continue

            try:
                async with get_db_context() as session:
                    repo = AudioRepository(session)
                    update_kwargs = {
                        "folder_id": folder_id,
                        "track_number": track_number,
                    }
                    if entry_artist:
                        update_kwargs["artist"] = entry_artist
                    await repo.update(audio_id, **update_kwargs)

                task_id = await download_queue.add_download(
                    audio_id=audio_id,
                    url=watch_url,
                    high_quality=request.high_quality,
                    priority=0,
                )

                tasks.append(
                    PlaylistTaskItem(
                        item_id=audio_id,
                        youtube_id=video_id,
                        item_type="audio",
                        task_id=task_id,
                        title=title,
                        url=watch_url,
                        skipped=False,
                    )
                )
                queued_count += 1
            except Exception as post_err:
                logger.error(
                    "Post-registration failure for {}: {}",
                    video_id,
                    str(post_err)[:200],
                )
                try:
                    async with get_db_context() as session:
                        repo = AudioRepository(session)
                        await repo.update_download_status(audio_id, "error")
                except Exception:
                    pass
                tasks.append(
                    PlaylistTaskItem(
                        item_id=None,
                        youtube_id=video_id,
                        item_type="audio",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=False,
                    )
                )
                failed_count += 1

        logger.info(
            f"Playlist '{playlist_title}': {queued_count} queued, "
            f"{skipped_count} skipped, folder={folder_id}"
        )

        # Idle-folder cleanup is async; do not block the playlist HTTP response.
        # Keep a strong reference so Python 3.12 does not GC the long-running task.
        cleanup_task = asyncio.create_task(wait_and_cleanup_album_errors(folder_id))
        _album_cleanup_tasks.add(cleanup_task)
        cleanup_task.add_done_callback(_album_cleanup_tasks.discard)

        return PlaylistDownloadResponse(
            playlist_title=playlist_title,
            playlist_url=playlist_url,
            folder_id=folder_id,
            total_items=len(entries),
            queued_items=queued_count,
            skipped_items=skipped_count,
            failed_items=failed_count,
            tasks=tasks,
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error processing audio playlist: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Erro interno ao processar a playlist. Verifique os logs do servidor.",
        )


@app.post("/video/download")
async def download_video(
    request: VideoDownloadRequest,
    background_tasks: BackgroundTasks,
    token_data: dict = Depends(verify_token),
):
    """Faz o download de um vídeo do YouTube"""
    # Guarda fora do try: HTTPException é subclasse de Exception e seria
    # reembrulhada como 500 pelo handler abaixo se levantada dentro dele.
    if is_playlist_url(str(request.url)):
        raise HTTPException(
            status_code=400,
            detail=(
                "URL de playlist detectada. Use o endpoint POST /video/playlist "
                "para baixar playlists."
            ),
        )

    try:
        logger.info(
            f"Solicitação de download de vídeo: {request.url} (resolução: {request.resolution})"
        )

        # Registra o vídeo com status 'downloading'
        try:
            video_id = await video_manager.register_video_for_download(
                str(request.url), resolution=request.resolution
            )
            logger.info(f"Vídeo registrado com ID: {video_id}")
        except Exception as e:
            logger.error(f"Erro ao registrar vídeo: {str(e)}")
            raise HTTPException(
                status_code=500, detail=f"Erro ao registrar vídeo: {str(e)}"
            )

        # Inicia o download em background
        background_tasks.add_task(
            video_manager.download_video_with_status_async,
            video_id,
            str(request.url),
            request.resolution,
            sse_manager,
        )

        return {
            "status": "processando",
            "message": "O vídeo foi registrado e o download foi iniciado",
            "video_id": video_id,
            "resolution": request.resolution,
            "url": str(request.url),
        }
    except Exception as e:
        logger.exception(f"Erro ao iniciar download de vídeo: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao iniciar download de vídeo: {str(e)}"
        )


@app.post("/video/playlist", response_model=PlaylistDownloadResponse)
async def download_video_playlist(
    request: PlaylistDownloadRequest,
    background_tasks: BackgroundTasks,
    token_data: dict = Depends(verify_token),
):
    try:
        logger.info(f"Video playlist download requested: {request.url}")

        try:
            playlist_info = await video_manager.extract_playlist_info(str(request.url))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        entries = playlist_info["entries"]
        playlist_title = playlist_info["title"]
        playlist_url = playlist_info["webpage_url"]
        cover_url = playlist_info.get("thumbnail")
        if not cover_url and entries:
            cover_url = f"https://i.ytimg.com/vi/{entries[0]['id']}/hqdefault.jpg"
        # Music fields / majority entry artist only — never playlist owner
        artist = playlist_info.get("album_artist")
        if not artist:
            artist = majority_artist_from_names(
                [e.get("artist") for e in entries],
                total=len(entries),
            )
        external_playlist_id = playlist_info.get("playlist_id")

        if len(entries) > MAX_PLAYLIST_ENTRIES:
            raise HTTPException(
                status_code=400,
                detail=f"A playlist tem {len(entries)} itens; o máximo permitido é {MAX_PLAYLIST_ENTRIES}.",
            )

        logger.info(
            f"Video playlist '{playlist_title}' found with {len(entries)} entries"
        )

        existing_by_id = {
            entry["id"]: await video_manager.get_video_by_youtube_id(entry["id"])
            for entry in entries
        }

        folder_id, reused_folder = await _resolve_playlist_folder(
            kind="playlist",
            name=playlist_title,
            source_url=playlist_url,
            external_playlist_id=external_playlist_id,
            cover_url=cover_url,
            artist=artist,
            existing_items=[
                item
                for item in existing_by_id.values()
                if _is_downloaded_or_pending(item)
            ],
        )

        logger.info(
            f"Video playlist folder {'reused' if reused_folder else 'created'}: "
            f"{folder_id} ('{playlist_title}')"
        )

        tasks: List[PlaylistTaskItem] = []
        to_download: List[dict] = []
        skipped_count = 0
        failed_count = 0

        for track_number, entry in enumerate(entries, start=1):
            video_id = entry["id"]
            title = entry["title"]
            watch_url = entry["url"]

            # Fresh lookup: a video repeated in the playlist was registered
            # by its first occurrence and must be skipped here.
            existing = await video_manager.get_video_by_youtube_id(video_id)
            already_exists = _is_downloaded_or_pending(existing)

            if already_exists and request.skip_existing:
                async with get_db_context() as session:
                    repo = VideoRepository(session)
                    update_kwargs = {"track_number": track_number}
                    if existing.get("folder_id") is None:
                        update_kwargs["folder_id"] = folder_id
                    await repo.update(existing["id"], **update_kwargs)

                tasks.append(
                    PlaylistTaskItem(
                        item_id=existing["id"],
                        youtube_id=video_id,
                        item_type="video",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=True,
                    )
                )
                skipped_count += 1
                logger.debug(f"Skipped existing video: {video_id}")
                continue

            try:
                registered_id = await video_manager.register_video_for_download(
                    watch_url, resolution=request.resolution
                )
            except Exception as reg_err:
                logger.error(
                    "Failed to register video {}: {}", video_id, str(reg_err)[:200]
                )
                tasks.append(
                    PlaylistTaskItem(
                        item_id=None,
                        youtube_id=video_id,
                        item_type="video",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=False,
                    )
                )
                failed_count += 1
                continue

            try:
                async with get_db_context() as session:
                    repo = VideoRepository(session)
                    await repo.update(
                        registered_id,
                        folder_id=folder_id,
                        track_number=track_number,
                    )

                tasks.append(
                    PlaylistTaskItem(
                        item_id=registered_id,
                        youtube_id=video_id,
                        item_type="video",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=False,
                    )
                )
                to_download.append(
                    {
                        "video_id": registered_id,
                        "url": watch_url,
                        "resolution": request.resolution,
                    }
                )
            except Exception as post_err:
                logger.error(
                    "Post-registration failure for video {}: {}",
                    video_id,
                    str(post_err)[:200],
                )
                try:
                    async with get_db_context() as session:
                        repo = VideoRepository(session)
                        await repo.update_download_status(registered_id, "error")
                except Exception:
                    pass
                tasks.append(
                    PlaylistTaskItem(
                        item_id=None,
                        youtube_id=video_id,
                        item_type="video",
                        task_id=None,
                        title=title,
                        url=watch_url,
                        skipped=False,
                    )
                )
                failed_count += 1

        queued_count = len(to_download)

        async def _download_playlist_serially(items: list):
            for item in items:
                try:
                    await video_manager.download_video_with_status_async(
                        item["video_id"],
                        item["url"],
                        resolution=item["resolution"],
                        sse_manager=sse_manager,
                    )
                    logger.success(f"Playlist video done: {item['video_id']}")
                except Exception as exc:
                    logger.error(
                        "Playlist video failed: {} — {}",
                        item["video_id"],
                        str(exc)[:200],
                    )

        if to_download:
            background_tasks.add_task(_download_playlist_serially, to_download)

        logger.info(
            f"Video playlist '{playlist_title}': {queued_count} scheduled, "
            f"{skipped_count} skipped, folder={folder_id}"
        )

        return PlaylistDownloadResponse(
            playlist_title=playlist_title,
            playlist_url=playlist_url,
            folder_id=folder_id,
            total_items=len(entries),
            queued_items=queued_count,
            skipped_items=skipped_count,
            failed_items=failed_count,
            tasks=tasks,
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error processing video playlist: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Erro interno ao processar a playlist. Verifique os logs do servidor.",
        )


@app.get("/video/download-status/{video_id}")
async def get_video_download_status(
    video_id: str, token_data: dict = Depends(verify_token)
):
    """Obtém o status de download de um vídeo"""
    try:
        video_info = await video_manager.get_video_info(video_id)

        if not video_info:
            raise HTTPException(
                status_code=404, detail=f"Vídeo não encontrado: {video_id}"
            )

        return {
            "video_id": video_id,
            "download_status": video_info.get("download_status", "unknown"),
            "download_progress": video_info.get("download_progress", 0),
            "download_error": video_info.get("download_error", ""),
            "resolution": video_info.get("resolution", ""),
            "duration": video_info.get("duration"),
            "filesize": video_info.get("filesize", 0),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter status de download: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao obter status: {str(e)}")


@app.get("/video/stream/{video_id}")
async def stream_downloaded_video(
    video_id: str, token_data: dict = Depends(verify_stream_token)
):
    """Streaming de vídeo baixado (local c/ HTTP Range) ou redirect para S3.

    Auth obrigatória: header ``Authorization: Bearer`` (precedência) ou
    ``?token=`` — permite ``<video src=...?token=...>`` com seek nativo.
    401 se ausente, 403 se inválido. Arquivos locais saem via FileResponse
    (``Accept-Ranges: bytes``; ``Range`` -> 206 + ``Content-Range``).
    """
    try:
        logger.debug(f"Solicitado streaming do vídeo: {video_id}")

        video_info = await video_manager.get_video_by_youtube_id(video_id)
        if not video_info:
            # Fallback: maybe the path param is the row id, not the YouTube id.
            video_info = await video_manager.get_video_info(video_id)

        if not video_info:
            logger.warning(f"Vídeo não encontrado: {video_id}")
            raise HTTPException(status_code=404, detail="Vídeo não encontrado")

        if video_info.get("download_status") != "ready":
            logger.warning(f"Vídeo ainda não está pronto: {video_id}")
            raise HTTPException(
                status_code=400,
                detail=f"Vídeo ainda não está pronto. Status: {video_info.get('download_status')}",
            )

        backend = video_info.get("storage_backend", "local")

        if backend == "s3":
            s3_key = video_info.get("s3_key")
            if not s3_key:
                logger.error(f"S3 row sem s3_key: {video_id}")
                raise HTTPException(status_code=500, detail="Row S3 sem s3_key")
            storage = get_storage()
            url = await storage.get_url(s3_key, filename=video_info.get("name"))
            logger.info(f"Redirecting video {video_id} to S3 presigned URL")
            return RedirectResponse(url=url, status_code=302)

        # Local backend (legacy behavior)
        relative_path = video_info.get("path", "")
        video_path = DOWNLOADS_DIR / relative_path

        if not video_path.exists():
            logger.error(f"Arquivo de vídeo não encontrado: {video_path}")
            raise HTTPException(
                status_code=404, detail="Arquivo de vídeo não encontrado"
            )

        content_types = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
        }
        content_type = content_types.get(video_path.suffix.lower(), "video/mp4")

        logger.info(f"Iniciando streaming local do vídeo: {video_path}")
        # FileResponse (Starlette >= 0.39) honra Range/If-Range: 206 parcial,
        # 416 fora do arquivo. Disposition inline para tocar no navegador.
        return FileResponse(
            path=str(video_path),
            media_type=content_type,
            filename=video_path.name,
            content_disposition_type="inline",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao fazer streaming do vídeo {video_id}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Erro interno ao fazer streaming do vídeo: {str(e)}",
        )


@app.get("/audio/list")
async def list_audio_files(token_data: dict = Depends(verify_token)):
    """Lista todos os arquivos de áudio disponíveis"""
    try:
        logger.debug("Listando arquivos de áudio do banco de dados")

        # Usa o gerenciador que agora consulta o SQLite
        audio_files = await audio_manager.get_all_audios()

        logger.info(f"Encontrados {len(audio_files)} arquivos de áudio")
        return {"audio_files": audio_files}
    except Exception as e:
        logger.exception(f"Erro ao listar arquivos de áudio: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao listar arquivos de áudio: {str(e)}"
        )


@app.post("/audio/transcribe", response_model=TranscriptionResponse)
async def transcribe_audio(
    request: TranscriptionRequest,
    token_data: dict = Depends(verify_token),
):
    """Transcreve um arquivo de áudio ou vídeo.

    Delegação fina ao núcleo reutilizável ``enqueue_transcription`` — o mesmo
    usado pela recuperação de fila no startup. As respostas HTTP (processing,
    success, 404) são preservadas exatamente como antes.
    """
    try:
        logger.info(f"Solicitação de transcrição para arquivo ID: '{request.file_id}'")

        result = await enqueue_transcription(
            request.file_id,
            provider=request.provider.value,
            language=request.language,
            media_type=request.media_type,
            overwrite=request.overwrite,
        )

        if result.outcome is EnqueueOutcome.NOT_FOUND:
            raise HTTPException(
                status_code=404,
                detail=result.detail
                or f"Arquivo de áudio/vídeo não encontrado: {request.file_id}",
            )

        if result.outcome is EnqueueOutcome.IN_PROGRESS:
            return TranscriptionResponse(
                file_id=request.file_id,
                transcription_path="",
                status="processing",
                message="A transcrição já está em andamento",
            )

        if result.outcome is EnqueueOutcome.ALREADY_ENDED:
            return TranscriptionResponse(
                file_id=request.file_id,
                transcription_path=str(result.transcription_file),
                status="success",
                message="Transcrição já existe",
            )

        # SUBMITTED
        return TranscriptionResponse(
            file_id=request.file_id,
            transcription_path=str(result.transcription_file),
            status="processing",
            message="A transcrição foi enfileirada",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao iniciar transcrição: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao iniciar transcrição: {str(e)}"
        )


async def _load_media_infos(
    items: Iterable[TranscriptionItem],
) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Carrega em bloco (pela chave primária) os registros dos itens."""
    refs = {(item.media_type, item.file_id) for item in items}
    async with get_db_context() as session:
        rows = await load_media(session, refs)
        return {ref: row.to_dict() for ref, row in rows.items()}


@app.post("/audio/transcribe/batch", response_model=TranscriptionBatchResponse)
async def transcribe_batch(
    request: TranscriptionBatchRequest,
    token_data: dict = Depends(verify_token),
):
    """Enfileira a transcrição de vários áudios/vídeos.

    Itens já transcritos ou já na fila voltam em ``skipped``; a falha de um item
    vai para ``failed`` sem interromper os demais. Nunca sobrescreve.
    """
    response = TranscriptionBatchResponse(submitted=[], skipped=[], failed=[])
    infos = await _load_media_infos(request.items)

    for item in request.items:
        info = infos.get((item.media_type, item.file_id)) or {}
        status = info.get("transcription_status")
        if status in _IN_FLIGHT_STATES or (
            status == "ended"
            and _registered_transcription(info.get("transcription_path"))
        ):
            response.skipped.append(item)
            continue

        try:
            result = await enqueue_transcription(
                item.file_id,
                provider=request.provider.value,
                language=request.language,
                media_type=item.media_type,
                defer_download=True,
            )
        except Exception as exc:
            logger.exception(f"Lote: falha ao enfileirar {item.file_id}: {exc}")
            detail = describe_transcription_error(exc)
        else:
            if result.outcome is EnqueueOutcome.SUBMITTED:
                response.submitted.append(item)
                continue
            if result.outcome is not EnqueueOutcome.NOT_FOUND:
                response.skipped.append(item)
                continue
            detail = describe_transcription_error(
                result.detail or "Arquivo não encontrado"
            )
        response.failed.append(
            TranscriptionFailedItem(**item.model_dump(), detail=detail)
        )

    logger.info(
        f"Lote de transcrição: {len(response.submitted)} enfileiradas, "
        f"{len(response.skipped)} puladas, {len(response.failed)} com falha"
    )
    return response


@app.post("/transcription/download")
async def download_transcriptions(
    request: TranscriptionDownloadRequest,
    token_data: dict = Depends(verify_token),
):
    """Baixa em ZIP as transcrições concluídas dos itens; ignora os sem .md."""
    infos = await _load_media_infos(request.items)
    entries = []
    # dict.fromkeys: ordem do pedido, sem repetir o mesmo item
    for ref in dict.fromkeys((i.media_type, i.file_id) for i in request.items):
        info = infos.get(ref) or {}
        if info.get("transcription_status") == "ended" and info.get(
            "transcription_path"
        ):
            entries.append(
                (
                    transcription_slug(info.get("name"), info["id"]),
                    DOWNLOADS_DIR / info["transcription_path"],
                )
            )

    archive, size = await asyncio.to_thread(
        build_transcriptions_zip, entries, DOWNLOADS_DIR
    )
    if archive is None:
        raise HTTPException(
            status_code=404, detail="Nenhuma transcrição encontrada para os itens"
        )

    def _chunks():
        with archive:
            while chunk := archive.read(64 * 1024):
                yield chunk

    return StreamingResponse(
        _chunks(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="transcricoes.zip"',
            "Content-Length": str(size),
        },
    )


@app.post("/transcription/queue/cancel")
async def cancel_transcription_queue(token_data: dict = Depends(verify_token)):
    """Cancela as transcrições que aguardam na fila.

    A que já está em andamento ("started") continua, e retranscrições canceladas
    voltam para "ended" com o texto anterior.
    """
    async with get_db_context() as session:
        audios = await AudioRepository(session).get_by_transcription_status(["queued"])
        videos = await VideoRepository(session).get_by_transcription_status(["queued"])
        refs = [("audio", a.id) for a in audios] + [("video", v.id) for v in videos]

    cancelled = 0
    # Do fim para o começo: o worker consome pela frente e, assim, pega o
    # mínimo de itens enquanto a fila é esvaziada.
    for kind, media_id in reversed(refs):
        try:
            if await _cancel_if_queued(kind, media_id):
                cancelled += 1
        except Exception as exc:
            logger.exception(f"Falha ao cancelar transcrição {media_id}: {exc}")

    logger.info(f"Fila de transcrição cancelada: {cancelled} de {len(refs)} itens")
    return {"cancelled": cancelled}


async def _cancel_if_queued(kind: str, media_id: str) -> bool:
    """Cancela o item só se ele ainda não começou a ser transcrito."""
    info = await _get_media_info(kind, media_id)
    if not info or info.get("transcription_status") != "queued":
        return False
    await _transcription_jobs.cancel((kind, media_id))
    # Relê: o worker pode ter concluído entre a leitura e o cancelamento.
    info = await _get_media_info(kind, media_id)
    if not info or info.get("transcription_status") not in _IN_FLIGHT_STATES:
        return False
    await _settle_unfinished_transcription(
        kind, media_id, info.get("transcription_path")
    )
    return True


@app.get("/audio/transcription/{file_id}")
async def get_transcription(
    file_id: str,
    media_type: Optional[MediaType] = Query(
        None, description="audio ou video; omitido = áudio e, se não houver, vídeo"
    ),
    token_data: dict = Depends(verify_token),
):
    """Obtém o arquivo de transcrição"""
    try:
        logger.info(f"Solicitação de obtenção de transcrição para ID: {file_id}")

        # Ids de áudio e vídeo podem colidir: com o tipo informado, só aquela
        # linha vale, sem busca em disco (que poderia trazer o texto da outra).
        if media_type is not None:
            info = await _get_media_info(media_type, file_id) or {}
            registered = _registered_transcription(info.get("transcription_path"))
            if registered is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Transcrição não encontrada para: {file_id}",
                )
            return FileResponse(
                path=registered, media_type="text/markdown", filename=registered.name
            )

        audio_info = await audio_manager.get_audio_info(file_id)

        # Durante uma retranscrição, a versão anterior continua disponível.
        if audio_info and audio_info.get("transcription_status") in (
            "ended",
            *_IN_FLIGHT_STATES,
        ):
            transcription_path = DOWNLOADS_DIR / (
                audio_info["transcription_path"] or ""
            )

            if transcription_path.is_file():
                logger.debug(f"Transcrição encontrada: {transcription_path}")
                return FileResponse(
                    path=transcription_path,
                    media_type="text/markdown",
                    filename=transcription_path.name,
                )
            else:
                logger.warning(
                    f"Caminho de transcrição não existe: {transcription_path}"
                )

        # C1 fix: also try video_info before falling back to find_audio_file (which,
        # for S3-backed rows, downloads to /tmp and would produce a /tmp/.md path
        # that never matches the deterministic on-disk transcript location).
        video_info = await video_manager.get_video_info(file_id)
        # Durante uma retranscrição, a versão anterior continua disponível.
        if video_info and video_info.get("transcription_status") in (
            "ended",
            *_IN_FLIGHT_STATES,
        ):
            transcription_path = DOWNLOADS_DIR / (
                video_info["transcription_path"] or ""
            )
            if transcription_path.is_file():
                logger.debug(f"Transcrição encontrada: {transcription_path}")
                return FileResponse(
                    path=transcription_path,
                    media_type="text/markdown",
                    filename=transcription_path.name,
                )

        try:
            audio_file = await TranscriptionService.find_audio_file(file_id)
            # C1 fix: derive transcript path from the row's `path` column when available
            # (deterministic under DOWNLOADS_DIR). Only fall back to `audio_file.with_suffix`
            # when there's no row — that branch is local-only (find_audio_file scanned disk).
            media_is_tempfile = False
            if audio_info and audio_info.get("path"):
                transcription_file = DOWNLOADS_DIR / Path(
                    audio_info["path"]
                ).with_suffix(".md")
                if audio_info.get("storage_backend") == "s3":
                    media_is_tempfile = True
            elif video_info and video_info.get("path"):
                transcription_file = DOWNLOADS_DIR / Path(
                    video_info["path"]
                ).with_suffix(".md")
                if video_info.get("storage_backend") == "s3":
                    media_is_tempfile = True
            else:
                transcription_file = audio_file.with_suffix(".md")

            # M1 fix: if find_audio_file pulled the media from S3 into /tmp, clean
            # up immediately — the media file is not needed by this endpoint, only
            # the (already-on-disk) transcript is read below.
            if media_is_tempfile:
                try:
                    Path(audio_file).unlink(missing_ok=True)
                except Exception as cleanup_err:
                    logger.warning(
                        f"Falha ao remover tempfile S3 {audio_file}: {cleanup_err}"
                    )

            if not transcription_file.exists():
                logger.error(f"Transcrição não encontrada para: {file_id}")
                raise HTTPException(
                    status_code=404,
                    detail=f"Transcrição não encontrada para: {file_id}",
                )

            logger.debug(f"Transcrição encontrada: {transcription_file}")

            # Não mexe no status de um item na fila: quem o conclui é o worker.
            if audio_info and audio_info.get("transcription_status") not in (
                "ended",
                *_IN_FLIGHT_STATES,
            ):
                rel_path = str(transcription_file.relative_to(DOWNLOADS_DIR))
                await audio_manager.update_transcription_status(
                    audio_info["id"], "ended", rel_path
                )

        except FileNotFoundError:
            transcription_files = list(AUDIO_DIR.glob("**/*.md"))

            matching_transcriptions = []
            for tf in transcription_files:
                if TranscriptionService.calculate_similarity(file_id, tf.stem) > 0.3:
                    matching_transcriptions.append(tf)

            if not matching_transcriptions:
                logger.error(f"Arquivo não encontrado: {file_id}")
                raise HTTPException(
                    status_code=404, detail=f"Arquivo não encontrado: {file_id}"
                )

            transcription_file = matching_transcriptions[0]
            logger.debug(f"Transcrição encontrada por busca: {transcription_file}")

            if (
                audio_info
                and audio_info.get("transcription_status") not in _IN_FLIGHT_STATES
            ):
                rel_path = str(transcription_file.relative_to(DOWNLOADS_DIR))
                await audio_manager.update_transcription_status(
                    audio_info["id"], "ended", rel_path
                )

        return FileResponse(
            path=transcription_file,
            media_type="text/markdown",
            filename=transcription_file.name,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter transcrição: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao obter transcrição: {str(e)}"
        )


@app.get("/audio/stream/{audio_id}")
async def stream_audio_file(
    audio_id: str, token_data: dict = Depends(verify_stream_token)
):
    """Servir áudio (local FileResponse c/ Range) ou redirect para S3 presigned.

    Auth obrigatória: header ``Authorization: Bearer`` ou ``?token=``
    (401 se ausente, 403 se inválido).
    """
    try:
        logger.debug(f"Solicitado stream do áudio: {audio_id}")

        audio = await audio_manager.get_audio_info(audio_id)
        if not audio:
            logger.warning(f"Áudio não encontrado: {audio_id}")
            raise HTTPException(status_code=404, detail="Áudio não encontrado")

        backend = audio.get("storage_backend", "local")

        if backend == "s3":
            s3_key = audio.get("s3_key")
            if not s3_key:
                logger.error(f"S3 row sem s3_key: {audio_id}")
                raise HTTPException(status_code=500, detail="Row S3 sem s3_key")
            storage = get_storage()
            url = await storage.get_url(s3_key, filename=audio.get("name"))
            logger.info(f"Redirecting audio {audio_id} to S3 presigned URL")
            return RedirectResponse(url=url, status_code=302)

        # Local backend
        audio_file_path = AUDIO_DIR.parent / audio["path"]
        if not audio_file_path.exists():
            logger.warning(f"Arquivo não encontrado: {audio_file_path}")
            raise HTTPException(
                status_code=404, detail="Arquivo de áudio não encontrado"
            )

        content_type = "audio/mp4"
        if audio_file_path.suffix.lower() == ".m4a":
            content_type = "audio/mp4"
        elif audio_file_path.suffix.lower() == ".mp3":
            content_type = "audio/mpeg"
        elif audio_file_path.suffix.lower() == ".wav":
            content_type = "audio/wav"

        logger.info(
            f"Servindo áudio local {audio_id}: {audio_file_path} ({content_type})"
        )
        return FileResponse(
            path=str(audio_file_path),
            media_type=content_type,
            filename=f"{audio['name']}",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao servir áudio {audio_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao servir áudio: {str(e)}")


@app.get("/audio/transcription_status/{file_id}")
async def get_transcription_status(
    file_id: str, token_data: dict = Depends(verify_token)
):
    """Obtém o status atual da transcrição de áudio ou vídeo"""
    try:
        logger.info(f"Solicitação de status de transcrição para ID: {file_id}")

        # Primeiro tenta buscar como áudio
        audio_info = await audio_manager.get_audio_info(file_id)
        media_info = None
        media_type = None

        if audio_info:
            media_info = audio_info
            media_type = "audio"
        else:
            # Se não encontrou como áudio, tenta como vídeo
            video_info = await video_manager.get_video_info(file_id)
            if video_info:
                media_info = video_info
                media_type = "video"

        if not media_info:
            logger.warning(f"Áudio/vídeo não encontrado: {file_id}")
            raise HTTPException(
                status_code=404, detail=f"Áudio/vídeo não encontrado: {file_id}"
            )

        transcription_status = media_info.get("transcription_status", "none")

        transcription_path = None
        if transcription_status == "ended" and media_info.get("transcription_path"):
            transcription_path = media_info["transcription_path"]

        return {
            "file_id": file_id,
            "status": transcription_status,
            "transcription_path": transcription_path,
            "media_type": media_type,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter status da transcrição: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao obter status da transcrição: {str(e)}"
        )


@app.delete("/audio/transcription/{file_id}")
async def delete_transcription(
    file_id: str,
    media_type: Optional[MediaType] = Query(
        None, description="audio ou video; omitido = áudio e, se não houver, vídeo"
    ),
    token_data: dict = Depends(verify_token),
):
    """Exclui ou cancela a transcrição de um áudio ou vídeo.

    Aceita qualquer status diferente de "none" — permite limpar transcrições
    travadas em "started" (processo morto sem finalizar) ou em "error".
    Cancelar uma retranscrição mantém a transcrição anterior ("ended").
    """
    try:
        logger.info(f"Solicitação de exclusão de transcrição para ID: {file_id}")

        info = None
        kind = "audio"
        for kind in [media_type] if media_type else ["audio", "video"]:
            info = await _get_media_info(kind, file_id)
            if info:
                break

        if not info:
            logger.warning(f"Áudio/vídeo não encontrado: {file_id}")
            raise HTTPException(
                status_code=404, detail=f"Áudio/vídeo não encontrado: {file_id}"
            )

        media_id = info["id"]
        transcription_status = info.get("transcription_status", "none")

        if transcription_status == "none":
            logger.warning(f"Sem transcrição para excluir: {file_id}")
            raise HTTPException(
                status_code=404, detail=f"Transcrição não encontrada para: {file_id}"
            )

        if transcription_status in _IN_FLIGHT_STATES:
            action = "cancelada"
            # Depois do cancel o worker não escreve mais; relê porque ele pode
            # ter concluído entre a primeira leitura e o cancelamento.
            await _transcription_jobs.cancel((kind, media_id))
            info = await _get_media_info(kind, media_id) or {}
            if info.get("transcription_status") == "ended":
                action = "já havia sido concluída; nada foi cancelado"
            elif info:
                await _settle_unfinished_transcription(
                    kind, media_id, info.get("transcription_path")
                )
        else:
            action = "excluída"
            if info.get("transcription_path"):
                full_path = DOWNLOADS_DIR / info["transcription_path"]
                if full_path.exists():
                    full_path.unlink()
                    logger.info(f"Arquivo de transcrição removido: {full_path}")
                else:
                    logger.warning(f"Arquivo de transcrição não existe: {full_path}")
            # String vazia porque a coluna é NOT NULL em audios
            await _set_transcription_status(kind, media_id, "none", "")

        message = f"Transcrição {action}"
        if action in ("cancelada", "excluída"):
            message += " com sucesso"
        logger.success(f"{message}: {file_id}")

        return {
            "status": "success",
            "message": message,
            "file_id": file_id,
            "previous_status": transcription_status,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao excluir transcrição: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao excluir transcrição: {str(e)}"
        )


# Busca em transcrições

# Cap defensivo: arquivos maiores que isso são pulados na busca de conteúdo.
# Transcrições reais raramente passam de 1-2 MB; 5 MB cobre folga e evita
# que um .md corrompido ou anômalo carregue muita RAM por requisição.
MAX_TRANSCRIPTION_SEARCH_BYTES = 5 * 1024 * 1024
MAX_TRANSCRIPTION_SEARCH_RESULTS = 100
SNIPPET_RADIUS = 80


def _build_snippet(text: str, term_lower: str, term_len: int) -> tuple[str, int]:
    """Conta ocorrências e devolve snippet HTML-escapado com <mark> ao redor
    da primeira ocorrência (case-insensitive).
    """
    import html as _html

    lower = text.lower()
    count = lower.count(term_lower)
    if count == 0:
        return "", 0

    idx = lower.find(term_lower)
    start = max(0, idx - SNIPPET_RADIUS)
    end = min(len(text), idx + term_len + SNIPPET_RADIUS)
    before = _html.escape(text[start:idx])
    match = _html.escape(text[idx : idx + term_len])
    after = _html.escape(text[idx + term_len : end])
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    snippet = f"{prefix}{before}<mark>{match}</mark>{after}{suffix}"
    return snippet, count


@app.get("/transcription/search")
async def search_transcriptions(
    q: str = Query(..., min_length=2, max_length=200, description="Termo de busca"),
    kind: str = Query(
        "all", regex="^(all|audio|video)$", description="Filtrar por tipo de mídia"
    ),
    token_data: dict = Depends(verify_token),
):
    """Busca dentro do conteúdo dos arquivos de transcrição (.md).

    Itera sobre áudios e vídeos com transcrição concluída e procura ``q``
    case-insensitive no texto. Retorna até 100 resultados com snippet curto.
    """
    try:
        term = q.strip()
        if len(term) < 2:
            raise HTTPException(
                status_code=400,
                detail="Termo de busca muito curto (mínimo 2 caracteres)",
            )
        term_lower = term.lower()
        term_len = len(term)

        results: list[dict] = []
        scanned = 0

        async def _scan(items: list, media_type: str) -> None:
            nonlocal scanned
            for item in items:
                file_id = item.get("id")
                if not file_id:
                    continue
                status = item.get("transcription_status")
                rel_path = item.get("transcription_path")
                if status != "ended" or not rel_path:
                    continue
                full_path = DOWNLOADS_DIR / rel_path
                try:
                    if not full_path.exists() or not full_path.is_file():
                        continue
                    size = full_path.stat().st_size
                    if size > MAX_TRANSCRIPTION_SEARCH_BYTES:
                        logger.warning(
                            f"Transcrição {full_path} excede {MAX_TRANSCRIPTION_SEARCH_BYTES} bytes; pulando"
                        )
                        continue
                    text = await asyncio.to_thread(
                        full_path.read_text, encoding="utf-8", errors="replace"
                    )
                    scanned += 1
                except OSError as e:
                    logger.warning(f"Falha ao ler transcrição {full_path}: {e}")
                    continue

                snippet, count = _build_snippet(text, term_lower, term_len)
                if count == 0:
                    continue
                results.append(
                    {
                        "file_id": file_id,
                        "media_type": media_type,
                        "title": item.get("title") or item.get("name") or "",
                        "snippet": snippet,
                        "match_count": count,
                    }
                )

        # Coleta de TODOS os matches em ambos os tipos antes do sort/cap, para
        # evitar o viés audio-first que esconderia matches de vídeo quando
        # áudios sozinhos já fossem suficientes para preencher o cap.
        if kind in ("all", "audio"):
            audios = await audio_manager.get_all_audios()
            await _scan(audios, "audio")
        if kind in ("all", "video"):
            videos = await video_manager.get_all_videos()
            await _scan(videos, "video")

        total_matches = len(results)
        results.sort(key=lambda r: r["match_count"], reverse=True)
        truncated = total_matches > MAX_TRANSCRIPTION_SEARCH_RESULTS
        if truncated:
            results = results[:MAX_TRANSCRIPTION_SEARCH_RESULTS]

        logger.info(
            f"Busca em transcrições: q='{term}' kind={kind} scanned={scanned} "
            f"matches={total_matches} truncated={truncated}"
        )

        return {
            "query": term,
            "kind": kind,
            "scanned": scanned,
            "truncated": truncated,
            "total_matches": total_matches,
            "results": results,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro na busca de transcrições: {e}")
        raise HTTPException(status_code=500, detail=f"Erro na busca: {e}")


# SSE e status de download


@app.get("/audio/download-events")
async def download_events_stream(
    token: str = Query(None, description="Token de autenticação"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    """Stream de eventos SSE para atualizações de download"""
    auth_token = None
    if authorization:
        if authorization.startswith("Bearer "):
            auth_token = authorization[7:]
    elif token:
        auth_token = token

    if not auth_token:
        raise HTTPException(status_code=403, detail="Token de autenticação necessário")

    try:
        verify_token_sync(auth_token)
    except HTTPException:
        raise HTTPException(status_code=403, detail="Token inválido")

    client_id = str(uuid.uuid4())

    async def event_generator():
        try:
            queue = await sse_manager.connect(client_id)

            while True:
                event_data = await queue.get()
                yield event_data

        except asyncio.CancelledError:
            logger.info(f"Stream SSE cancelado para cliente {client_id}")
        finally:
            sse_manager.disconnect(client_id)

    return EventSourceResponse(event_generator())


@app.get("/audio/download-status/{audio_id}")
async def get_download_status(audio_id: str, token_data: dict = Depends(verify_token)):
    """Obtém o status atual de um download específico"""
    try:
        audio_info = await audio_manager.get_audio_info(audio_id)
        sse_status = sse_manager.get_download_status(audio_id)

        if not audio_info and not sse_status:
            raise HTTPException(
                status_code=404, detail=f"Áudio não encontrado: {audio_id}"
            )

        # Banco de dados é a fonte da verdade
        db_status = (
            audio_info.get("download_status", "unknown") if audio_info else "unknown"
        )
        db_progress = audio_info.get("download_progress", 0) if audio_info else 0
        db_error = audio_info.get("download_error", "") if audio_info else ""

        status = {
            "audio_id": audio_id,
            "download_status": db_status,
            "download_progress": db_progress,
            "download_error": db_error,
            "live_updates": sse_status is not None,
        }

        # Só usa SSE se o banco ainda não marcou como pronto/erro
        # e o SSE tem informação mais recente de progresso
        if sse_status and db_status not in ["ready", "completed", "error"]:
            sse_progress = sse_status.get("progress", 0)
            sse_stat = sse_status.get("status", "")

            # SSE completed significa que deve estar pronto no banco em breve
            if sse_stat == "completed":
                status["download_status"] = "ready"
                status["download_progress"] = 100
            elif sse_progress > db_progress:
                # SSE tem progresso mais recente
                status["download_progress"] = sse_progress

        return status

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter status do download: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao obter status do download: {str(e)}"
        )


@app.delete("/audio/{audio_id}")
async def delete_audio(audio_id: str, token_data: dict = Depends(verify_token)):
    """Exclui um áudio do banco de dados e remove os arquivos físicos"""
    try:
        result = await audio_manager.delete_audio(audio_id)
        if result:
            await _transcription_jobs.cancel(("audio", audio_id))
            return {
                "status": "success",
                "message": f"Áudio {audio_id} excluído com sucesso",
            }
        else:
            raise HTTPException(
                status_code=404, detail=f"Áudio não encontrado: {audio_id}"
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao excluir áudio: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao excluir áudio: {str(e)}")


@app.delete("/video/{video_id}")
async def delete_video(video_id: str, token_data: dict = Depends(verify_token)):
    """Exclui um vídeo do banco de dados e remove os arquivos físicos"""
    try:
        result = await video_manager.delete_video(video_id)
        if result:
            await _transcription_jobs.cancel(("video", video_id))
            return {
                "status": "success",
                "message": f"Vídeo {video_id} excluído com sucesso",
            }
        else:
            raise HTTPException(
                status_code=404, detail=f"Vídeo não encontrado: {video_id}"
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao excluir vídeo: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao excluir vídeo: {str(e)}")


# Endpoints para gerenciamento da fila


@app.get("/downloads/queue/status")
async def get_queue_status(token_data: dict = Depends(verify_token)):
    """Obtém o status atual da fila de downloads"""
    try:
        status = await download_queue.get_queue_status()
        return status
    except Exception as e:
        logger.exception(f"Erro ao obter status da fila: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao obter status da fila: {str(e)}"
        )


@app.get("/downloads/queue/tasks")
async def get_queue_tasks(
    status: Optional[str] = None,
    audio_id: Optional[str] = None,
    token_data: dict = Depends(verify_token),
):
    """Lista tasks na fila com filtros opcionais"""
    try:
        if audio_id:
            tasks = await download_queue.get_tasks_by_audio_id(audio_id)
        else:
            async with download_queue.queue_lock:
                tasks = list(download_queue.tasks.values())

        if status:
            tasks = [task for task in tasks if task.status == status]

        task_list = []
        for task in tasks:
            task_dict = {
                "id": task.id,
                "audio_id": task.audio_id,
                "url": task.url,
                "high_quality": task.high_quality,
                "status": task.status,
                "priority": task.priority,
                "created_at": task.created_at.isoformat(),
                "started_at": task.started_at.isoformat() if task.started_at else None,
                "completed_at": task.completed_at.isoformat()
                if task.completed_at
                else None,
                "error_message": task.error_message,
                "retry_count": task.retry_count,
                "max_retries": task.max_retries,
                "next_retry_at": task.next_retry_at.isoformat()
                if task.next_retry_at
                else None,
                "progress": task.progress,
            }
            task_list.append(task_dict)

        return {"tasks": task_list}

    except Exception as e:
        logger.exception(f"Erro ao listar tasks da fila: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao listar tasks da fila: {str(e)}"
        )


@app.post("/downloads/queue/cancel/{task_id}")
async def cancel_download_task(task_id: str, token_data: dict = Depends(verify_token)):
    """Cancela um download específico na fila"""
    try:
        success = await download_queue.cancel_download(task_id)

        if success:
            return {
                "success": True,
                "message": f"Download {task_id} cancelado com sucesso",
            }
        else:
            raise HTTPException(
                status_code=404, detail=f"Task {task_id} não encontrada"
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao cancelar download: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao cancelar download: {str(e)}"
        )


@app.post("/downloads/queue/retry/{task_id}")
async def retry_download_task(task_id: str, token_data: dict = Depends(verify_token)):
    """Força retry de um download falhado"""
    try:
        task = await download_queue.get_task_status(task_id)

        if not task:
            raise HTTPException(
                status_code=404, detail=f"Task {task_id} não encontrada"
            )

        if task.status != "failed":
            raise HTTPException(
                status_code=400, detail=f"Task {task_id} não está em estado de falha"
            )

        async with download_queue.queue_lock:
            task.status = "queued"
            task.error_message = None
            task.next_retry_at = None

        return {"success": True, "message": f"Download {task_id} recolocado na fila"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao fazer retry do download: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao fazer retry do download: {str(e)}"
        )


@app.delete("/downloads/queue/cleanup")
async def cleanup_queue(
    max_age_hours: int = 24, token_data: dict = Depends(verify_token)
):
    """Remove tasks antigas da fila para limpeza"""
    try:
        await download_queue.cleanup_old_tasks(max_age_hours)
        return {
            "success": True,
            "message": f"Limpeza da fila concluída (tasks mais antigas que {max_age_hours}h)",
        }

    except Exception as e:
        logger.exception(f"Erro ao limpar fila: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao limpar fila: {str(e)}")


# ============================================================================
# ENDPOINTS DE PASTAS (FOLDERS)
# ============================================================================


@app.get("/albums", response_model=List[AlbumResponse])
async def list_albums(token_data: dict = Depends(verify_token)):
    """Lista álbuns (pastas kind=album) com contagem de faixas."""
    try:
        async with get_db_context() as session:
            folder_repo = FolderRepository(session)
            albums = await folder_repo.get_albums()
            result = []
            for album in albums:
                counts = await folder_repo.count_items(album.id)
                ready = await folder_repo.count_ready_audios(album.id)
                data = album.to_dict()
                data["track_count"] = counts["audios"]
                data["ready_count"] = ready
                result.append(AlbumResponse(**data))
            return result
    except Exception as e:
        logger.error(f"Erro ao listar álbuns: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao listar álbuns: {str(e)}")


@app.get("/albums/{folder_id}", response_model=AlbumDetailResponse)
async def get_album(folder_id: str, token_data: dict = Depends(verify_token)):
    """Detalhe do álbum com faixas ordenadas por track_number."""
    try:
        async with get_db_context() as session:
            folder_repo = FolderRepository(session)
            audio_repo = AudioRepository(session)

            folder = await folder_repo.get_by_id(folder_id)
            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Álbum não encontrado: {folder_id}"
                )
            if (folder.kind or "folder") != "album":
                raise HTTPException(
                    status_code=404, detail=f"Pasta não é um álbum: {folder_id}"
                )

            tracks = await audio_repo.get_by_folder(folder_id)
            counts = await folder_repo.count_items(folder_id)
            ready = await folder_repo.count_ready_audios(folder_id)
            data = folder.to_dict()
            data["track_count"] = counts["audios"]
            data["ready_count"] = ready
            data["tracks"] = [t.to_dict() for t in tracks]
            return AlbumDetailResponse(**data)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao obter álbum: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao obter álbum: {str(e)}")


@app.post("/albums/{folder_id}/refresh-artists")
async def refresh_album_artists(
    folder_id: str, token_data: dict = Depends(verify_token)
):
    """Fill missing track artists via yt-dlp, then recompute folder.artist."""
    try:
        async with get_db_context() as session:
            folder_repo = FolderRepository(session)
            audio_repo = AudioRepository(session)

            folder = await folder_repo.get_by_id(folder_id)
            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Álbum não encontrado: {folder_id}"
                )
            if (folder.kind or "folder") != "album":
                raise HTTPException(
                    status_code=404, detail=f"Pasta não é um álbum: {folder_id}"
                )

            tracks = await audio_repo.get_by_folder(folder_id)
            track_dicts = [t.to_dict() for t in tracks]

        def _has_artist(t: dict) -> bool:
            a = t.get("artist")
            return isinstance(a, str) and bool(a.strip())

        need_fetch = [
            t
            for t in track_dicts
            if t.get("download_status") == "ready" and not _has_artist(t)
        ]
        skipped = len(track_dicts) - len(need_fetch)
        updated = 0
        failed = 0
        sem = asyncio.Semaphore(2)

        async def _fetch_and_update(track: dict) -> None:
            nonlocal updated, failed
            url_or_id = (
                track.get("url")
                or track.get("youtube_id")
                or track.get("external_id")
                or track.get("id")
            )
            if not url_or_id:
                failed += 1
                return
            async with sem:
                artist = await audio_manager.fetch_track_artist(str(url_or_id))
            if not artist:
                failed += 1
                return
            try:
                async with get_db_context() as session:
                    repo = AudioRepository(session)
                    await repo.update(track["id"], artist=artist[:500])
                track["artist"] = artist[:500]
                updated += 1
            except Exception as exc:
                logger.warning(
                    "refresh-artists update failed for %s: %s",
                    track.get("id"),
                    str(exc)[:200],
                )
                failed += 1

        if need_fetch:
            await asyncio.gather(*[_fetch_and_update(t) for t in need_fetch])

        # Recompute folder artist from majority of track artists
        all_artists = [t.get("artist") for t in track_dicts]
        folder_artist = majority_artist_from_names(
            all_artists, total=len(track_dicts) if track_dicts else 0
        )
        async with get_db_context() as session:
            folder_repo = FolderRepository(session)
            await folder_repo.update(folder_id, artist=folder_artist)

        return {
            "updated": updated,
            "skipped": skipped,
            "failed": failed,
            "folder_artist": folder_artist,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao atualizar artistas do álbum: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao atualizar artistas: {str(e)}"
        )


@app.post("/folders", response_model=FolderResponse)
async def create_folder(
    folder_data: FolderCreate, token_data: dict = Depends(verify_token)
):
    """Cria uma nova pasta"""
    try:
        logger.info(f"Criando pasta: {folder_data.name}")

        async with get_db_context() as session:
            repo = FolderRepository(session)

            # Verifica se a pasta pai existe (se fornecida)
            if folder_data.parent_id:
                parent = await repo.get_by_id(folder_data.parent_id)
                if not parent:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Pasta pai não encontrada: {folder_data.parent_id}",
                    )

            # Cria a pasta
            folder = Folder(
                name=folder_data.name,
                parent_id=folder_data.parent_id,
                description=folder_data.description,
                color=folder_data.color,
                icon=folder_data.icon,
                kind=folder_data.kind,
            )
            created = await repo.create(folder)
            logger.success(f"Pasta criada: {created.id}")
            return FolderResponse(**created.to_dict())

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao criar pasta: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao criar pasta: {str(e)}")


@app.get("/folders/root", response_model=List[FolderResponse])
async def list_root_folders(token_data: dict = Depends(verify_token)):
    """Lista apenas pastas raiz (sem parent)"""
    try:
        async with get_db_context() as session:
            repo = FolderRepository(session)
            root_folders = await repo.get_root_folders()
            return [FolderResponse(**f.to_dict()) for f in root_folders]

    except Exception as e:
        logger.exception(f"Erro ao listar pastas raiz: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao listar pastas raiz: {str(e)}"
        )


# Rotas estáticas de /folders precisam vir antes de /folders/{folder_id}:
# o FastAPI casa na ordem de registro.
@app.get("/folders/root/items")
async def get_root_items(token_data: dict = Depends(verify_token)):
    """Lista itens sem pasta (raiz)"""
    try:
        async with get_db_context() as session:
            audio_repo = AudioRepository(session)
            video_repo = VideoRepository(session)

            audios = await audio_repo.get_by_folder(None)
            videos = await video_repo.get_by_folder(None)

            return {
                "audios": [a.to_dict() for a in audios],
                "videos": [v.to_dict() for v in videos],
                "item_count": len(audios) + len(videos),
            }

    except Exception as e:
        logger.exception(f"Erro ao listar itens raiz: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao listar itens raiz: {str(e)}"
        )


@app.put("/folders/bulk-move")
async def bulk_move_items(
    request: BulkMoveRequest, token_data: dict = Depends(verify_token)
):
    """Move múltiplos itens para uma pasta"""
    try:
        async with get_db_context() as session:
            audio_repo = AudioRepository(session)
            video_repo = VideoRepository(session)
            folder_repo = FolderRepository(session)

            # Verifica se a pasta destino existe
            if request.folder_id:
                folder = await folder_repo.get_by_id(request.folder_id)
                if not folder:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Pasta não encontrada: {request.folder_id}",
                    )

            moved_audios = 0
            moved_videos = 0

            # Move os áudios
            for audio_id in request.audio_ids:
                audio = await audio_repo.get_by_id(audio_id)
                if audio:
                    await audio_repo.update_folder(audio_id, request.folder_id)
                    moved_audios += 1

            # Move os vídeos
            for video_id in request.video_ids:
                video = await video_repo.get_by_id(video_id)
                if video:
                    await _move_video_keeping_collection_order(
                        video_repo, folder_repo, video, request.folder_id
                    )
                    moved_videos += 1

            logger.info(
                f"Movidos {moved_audios} áudios e {moved_videos} vídeos para pasta {request.folder_id}"
            )

            return {
                "message": "Itens movidos com sucesso",
                "moved_audios": moved_audios,
                "moved_videos": moved_videos,
                "folder_id": request.folder_id,
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao mover itens em lote: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao mover itens em lote: {str(e)}"
        )


@app.get("/folders/{folder_id}/children", response_model=List[FolderResponse])
async def list_folder_children(
    folder_id: str, token_data: dict = Depends(verify_token)
):
    """Lista subpastas de uma pasta"""
    try:
        async with get_db_context() as session:
            repo = FolderRepository(session)

            # Verifica se a pasta existe
            folder = await repo.get_by_id(folder_id)
            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Pasta não encontrada: {folder_id}"
                )

            children = await repo.get_children(folder_id)
            return [FolderResponse(**f.to_dict()) for f in children]

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao listar subpastas: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao listar subpastas: {str(e)}"
        )


@app.get("/folders/{folder_id}/items")
async def get_folder_items(folder_id: str, token_data: dict = Depends(verify_token)):
    """Lista itens (áudios e vídeos) de uma pasta"""
    try:
        async with get_db_context() as session:
            folder_repo = FolderRepository(session)
            audio_repo = AudioRepository(session)
            video_repo = VideoRepository(session)

            # Verifica se a pasta existe
            folder = await folder_repo.get_by_id(folder_id)
            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Pasta não encontrada: {folder_id}"
                )

            audios = await audio_repo.get_by_folder(folder_id)
            videos = await video_repo.get_by_folder(folder_id)

            return {
                "audios": [a.to_dict() for a in audios],
                "videos": [v.to_dict() for v in videos],
                "item_count": len(audios) + len(videos),
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao listar itens da pasta: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao listar itens da pasta: {str(e)}"
        )


@app.get("/folders", response_model=List[FolderTreeResponse])
async def list_folders(
    tree: bool = Query(True, description="Retornar como árvore hierárquica"),
    token_data: dict = Depends(verify_token),
):
    """Lista todas as pastas"""
    try:
        async with get_db_context() as session:
            repo = FolderRepository(session)

            if tree:
                # Retorna apenas pastas raiz com filhos
                root_folders = await repo.get_root_folders()
                result = []

                async def build_tree(folder: Folder) -> dict:
                    children = await repo.get_children(folder.id)
                    item_counts = await repo.count_items(folder.id)
                    folder_dict = folder.to_dict()
                    folder_dict["children"] = [
                        await build_tree(child) for child in children
                    ]
                    folder_dict["item_count"] = item_counts["total"]
                    return folder_dict

                for folder in root_folders:
                    result.append(await build_tree(folder))

                return result
            else:
                # Retorna lista plana
                folders = await repo.get_all()
                return [FolderResponse(**f.to_dict()) for f in folders]

    except Exception as e:
        logger.exception(f"Erro ao listar pastas: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao listar pastas: {str(e)}")


@app.get("/folders/{folder_id}", response_model=FolderWithItemsResponse)
async def get_folder(
    folder_id: str,
    include_items: bool = Query(
        True, description="Incluir itens (áudios/vídeos) da pasta"
    ),
    token_data: dict = Depends(verify_token),
):
    """Obtém detalhes de uma pasta"""
    try:
        async with get_db_context() as session:
            folder_repo = FolderRepository(session)
            folder = await folder_repo.get_by_id(folder_id)

            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Pasta não encontrada: {folder_id}"
                )

            result = folder.to_dict()

            if include_items:
                audio_repo = AudioRepository(session)
                video_repo = VideoRepository(session)

                audios = await audio_repo.get_by_folder(folder_id)
                videos = await video_repo.get_by_folder(folder_id)

                result["audios"] = [a.to_dict() for a in audios]
                result["videos"] = [v.to_dict() for v in videos]
                result["item_count"] = len(audios) + len(videos)
            else:
                result["audios"] = []
                result["videos"] = []
                result["item_count"] = 0

            return FolderWithItemsResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter pasta: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao obter pasta: {str(e)}")


@app.get("/folders/{folder_id}/path", response_model=FolderPathResponse)
async def get_folder_path(folder_id: str, token_data: dict = Depends(verify_token)):
    """Obtém o caminho completo de uma pasta (breadcrumb)"""
    try:
        async with get_db_context() as session:
            repo = FolderRepository(session)
            path = await repo.get_path(folder_id)

            if not path:
                raise HTTPException(
                    status_code=404, detail=f"Pasta não encontrada: {folder_id}"
                )

            return FolderPathResponse(
                path=[FolderResponse(**f.to_dict()) for f in path],
                full_path=" / ".join([f.name for f in path]),
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao obter caminho da pasta: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao obter caminho da pasta: {str(e)}"
        )


@app.put("/folders/{folder_id}", response_model=FolderResponse)
async def update_folder(
    folder_id: str, folder_data: FolderUpdate, token_data: dict = Depends(verify_token)
):
    """Atualiza uma pasta"""
    try:
        async with get_db_context() as session:
            repo = FolderRepository(session)
            folder = await repo.get_by_id(folder_id)

            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Pasta não encontrada: {folder_id}"
                )

            # Verifica se a nova pasta pai existe e não cria ciclo
            if folder_data.parent_id is not None:
                if folder_data.parent_id == folder_id:
                    raise HTTPException(
                        status_code=400, detail="Uma pasta não pode ser pai de si mesma"
                    )

                if folder_data.parent_id != "":
                    parent = await repo.get_by_id(folder_data.parent_id)
                    if not parent:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Pasta pai não encontrada: {folder_data.parent_id}",
                        )

                    # Verifica se não está tentando mover para um descendente
                    path = await repo.get_path(folder_data.parent_id)
                    if any(f.id == folder_id for f in path):
                        raise HTTPException(
                            status_code=400,
                            detail="Não é possível mover pasta para um descendente",
                        )

            # Prepara dados de atualização
            update_data = {}
            if folder_data.name is not None:
                update_data["name"] = folder_data.name
            if folder_data.parent_id is not None:
                update_data["parent_id"] = (
                    folder_data.parent_id if folder_data.parent_id != "" else None
                )
            if folder_data.description is not None:
                update_data["description"] = folder_data.description
            if folder_data.color is not None:
                update_data["color"] = folder_data.color
            if folder_data.icon is not None:
                update_data["icon"] = folder_data.icon

            if update_data:
                updated = await repo.update(folder_id, **update_data)
                logger.info(f"Pasta atualizada: {folder_id}")
                return FolderResponse(**updated.to_dict())

            return FolderResponse(**folder.to_dict())

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao atualizar pasta: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao atualizar pasta: {str(e)}"
        )


@app.delete("/folders/{folder_id}")
async def delete_folder(
    folder_id: str,
    force: bool = Query(False, description="Forçar exclusão mesmo com itens"),
    token_data: dict = Depends(verify_token),
):
    """Exclui uma pasta"""
    try:
        async with get_db_context() as session:
            repo = FolderRepository(session)
            folder = await repo.get_by_id(folder_id)

            if not folder:
                raise HTTPException(
                    status_code=404, detail=f"Pasta não encontrada: {folder_id}"
                )

            # Verifica se tem subpastas
            if await repo.has_children(folder_id):
                raise HTTPException(
                    status_code=400,
                    detail="Não é possível excluir pasta com subpastas. Exclua as subpastas primeiro.",
                )

            # Verifica se tem itens
            if not force and await repo.has_items(folder_id):
                raise HTTPException(
                    status_code=400,
                    detail="Não é possível excluir pasta com itens. Use force=true ou mova os itens.",
                )

            # Se force=true, move itens para a pasta pai (ou raiz)
            if force:
                audio_repo = AudioRepository(session)
                video_repo = VideoRepository(session)

                audios = await audio_repo.get_by_folder(folder_id)
                for audio in audios:
                    await audio_repo.update_folder(audio.id, folder.parent_id)

                videos = await video_repo.get_by_folder(folder_id)
                for video in videos:
                    if (folder.kind or "folder") == "playlist":
                        # Episódios de uma coleção excluída perdem a numeração.
                        await video_repo.update(
                            video.id, folder_id=folder.parent_id, track_number=None
                        )
                    else:
                        await video_repo.update_folder(video.id, folder.parent_id)

            await repo.delete(folder_id)
            logger.info(f"Pasta excluída: {folder_id}")

            return {"message": "Pasta excluída com sucesso", "folder_id": folder_id}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao excluir pasta: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao excluir pasta: {str(e)}")


@app.put("/audio/{audio_id}/folder")
async def move_audio_to_folder(
    audio_id: str, request: MoveItemRequest, token_data: dict = Depends(verify_token)
):
    """Move um áudio para uma pasta"""
    try:
        async with get_db_context() as session:
            audio_repo = AudioRepository(session)
            folder_repo = FolderRepository(session)

            # Verifica se o áudio existe
            audio = await audio_repo.get_by_id(audio_id)
            if not audio:
                raise HTTPException(
                    status_code=404, detail=f"Áudio não encontrado: {audio_id}"
                )

            # Verifica se a pasta destino existe
            if request.folder_id:
                folder = await folder_repo.get_by_id(request.folder_id)
                if not folder:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Pasta não encontrada: {request.folder_id}",
                    )

            # Move o áudio
            await audio_repo.update_folder(audio_id, request.folder_id)
            logger.info(f"Áudio {audio_id} movido para pasta {request.folder_id}")

            return {
                "message": "Áudio movido com sucesso",
                "audio_id": audio_id,
                "folder_id": request.folder_id,
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao mover áudio: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao mover áudio: {str(e)}")


async def _move_video_keeping_collection_order(
    video_repo: VideoRepository,
    folder_repo: FolderRepository,
    video: Video,
    target_folder_id: Optional[str],
) -> None:
    """Move a video; a collection (kind=playlist) keeps a 1..n episode order.

    Entering a collection appends the video as the last episode. Leaving one
    clears the video's track_number and renumbers the remaining episodes so
    the list stays without gaps.
    """
    source_folder_id = video.folder_id
    if source_folder_id == target_folder_id:
        return

    target = await folder_repo.get_by_id(target_folder_id) if target_folder_id else None
    if target is not None and (target.kind or "folder") == "playlist":
        episodes = await video_repo.get_by_folder(target_folder_id)
        last = max((e.track_number or 0 for e in episodes), default=0)
        await video_repo.update(
            video.id, folder_id=target_folder_id, track_number=last + 1
        )
    else:
        await video_repo.update(video.id, folder_id=target_folder_id, track_number=None)

    source = await folder_repo.get_by_id(source_folder_id) if source_folder_id else None
    if source is not None and (source.kind or "folder") == "playlist":
        remaining = await video_repo.get_by_folder(source_folder_id)
        for position, episode in enumerate(remaining, start=1):
            if episode.track_number != position:
                await video_repo.update(episode.id, track_number=position)


@app.put("/video/{video_id}/folder")
async def move_video_to_folder(
    video_id: str, request: MoveItemRequest, token_data: dict = Depends(verify_token)
):
    """Move um vídeo para uma pasta"""
    try:
        async with get_db_context() as session:
            video_repo = VideoRepository(session)
            folder_repo = FolderRepository(session)

            # Verifica se o vídeo existe
            video = await video_repo.get_by_id(video_id)
            if not video:
                raise HTTPException(
                    status_code=404, detail=f"Vídeo não encontrado: {video_id}"
                )

            # Verifica se a pasta destino existe
            if request.folder_id:
                folder = await folder_repo.get_by_id(request.folder_id)
                if not folder:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Pasta não encontrada: {request.folder_id}",
                    )

            # Move o vídeo (coleções mantêm a ordem dos episódios)
            await _move_video_keeping_collection_order(
                video_repo, folder_repo, video, request.folder_id
            )
            logger.info(f"Vídeo {video_id} movido para pasta {request.folder_id}")

            return {
                "message": "Vídeo movido com sucesso",
                "video_id": video_id,
                "folder_id": request.folder_id,
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao mover vídeo: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Erro ao mover vídeo: {str(e)}")


# Estatísticas de reprodução ("mais ouvidos/assistidos")


def _play_payload(item: Any) -> Dict[str, Any]:
    return {
        "id": item.id,
        "play_count": item.play_count or 0,
        "last_played_at": item.last_played_at.isoformat()
        if item.last_played_at
        else None,
    }


@app.post("/audio/{audio_id}/played")
async def register_audio_play(audio_id: str, token_data: dict = Depends(verify_token)):
    """Registra uma reprodução de áudio (incrementa play_count)."""
    try:
        async with get_db_context() as session:
            audio = await AudioRepository(session).register_play(audio_id)
            if not audio:
                raise HTTPException(
                    status_code=404, detail=f"Áudio não encontrado: {audio_id}"
                )
            logger.debug(
                f"Reprodução registrada: áudio {audio_id} ({audio.play_count})"
            )
            return _play_payload(audio)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao registrar reprodução de áudio: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Erro ao registrar reprodução de áudio: {str(e)}",
        )


@app.post("/video/{video_id}/played")
async def register_video_play(video_id: str, token_data: dict = Depends(verify_token)):
    """Registra uma reprodução de vídeo. Aceita ``id`` ou ``youtube_id``."""
    try:
        async with get_db_context() as session:
            video_repo = VideoRepository(session)
            target = await video_repo.get_by_id(video_id)
            if not target:
                target = await video_repo.get_by_youtube_id(video_id)
            if not target:
                raise HTTPException(
                    status_code=404, detail=f"Vídeo não encontrado: {video_id}"
                )
            video = await video_repo.register_play(target.id)
            if not video:
                raise HTTPException(
                    status_code=404, detail=f"Vídeo não encontrado: {video_id}"
                )
            logger.debug(
                f"Reprodução registrada: vídeo {video.id} ({video.play_count})"
            )
            return _play_payload(video)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao registrar reprodução de vídeo: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Erro ao registrar reprodução de vídeo: {str(e)}",
        )


@app.get("/stats/most-played")
async def get_most_played(
    limit: int = Query(20, ge=1, le=100),
    token_data: dict = Depends(verify_token),
):
    """Áudios (inclui faixas de álbuns) e vídeos mais reproduzidos."""
    try:
        async with get_db_context() as session:
            audios = await AudioRepository(session).get_most_played(limit)
            videos = await VideoRepository(session).get_most_played(limit)
            return {
                "audios": [a.to_dict() for a in audios],
                "videos": [v.to_dict() for v in videos],
            }
    except Exception as e:
        logger.exception(f"Erro ao obter mais reproduzidos: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Erro ao obter mais reproduzidos: {str(e)}"
        )


# Web Client - Arquivos estáticos
WEB_CLIENT_DIR = Path(__file__).parent.parent.parent / "web_client"

if WEB_CLIENT_DIR.exists():
    # Montar arquivos estáticos (CSS, JS)
    app.mount("/static", StaticFiles(directory=str(WEB_CLIENT_DIR)), name="static")

    @app.get("/")
    async def serve_index():
        """Serve a página principal do web client"""
        index_path = WEB_CLIENT_DIR / "index.html"
        if index_path.exists():
            return FileResponse(str(index_path), media_type="text/html")
        raise HTTPException(status_code=404, detail="Index não encontrado")
