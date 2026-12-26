# app/db/repositories.py
from collections.abc import Iterable
from datetime import datetime
from typing import Optional, List, Union

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import (
    Audio,
    Category,
    Folder,
    MediaCategory,
    StudyTrail,
    StudyTrailItem,
    Video,
)

MediaRef = tuple[str, str]  # (media_type, media_id)
MediaRow = Union[Audio, Video]


def media_exists_clause(media_type_col, media_id_col) -> ColumnElement[bool]:
    """SQL predicate: the ``(media_type, media_id)`` pair points at a live row."""
    return or_(
        and_(
            media_type_col == "audio",
            exists().where(Audio.id == media_id_col),
        ),
        and_(
            media_type_col == "video",
            exists().where(Video.id == media_id_col),
        ),
    )


async def renumber_trail_items(
    session: AsyncSession, trail_id: str
) -> List[StudyTrailItem]:
    """Rewrite positions of a trail's items as 0..n-1 keeping their order."""
    await session.flush()
    result = await session.execute(
        select(StudyTrailItem)
        .where(StudyTrailItem.trail_id == trail_id)
        .order_by(StudyTrailItem.position.asc(), StudyTrailItem.created_date.asc())
    )
    items = list(result.scalars().all())
    for index, item in enumerate(items):
        if item.position != index:
            item.position = index
    await session.flush()
    return items


async def delete_media_links(
    session: AsyncSession, media_type: str, media_id: str
) -> None:
    """Remove category assignments and study-trail items of one media.

    SQLite runs without ``PRAGMA foreign_keys`` and the association rows are
    keyed by ``(media_type, media_id)`` without a real FK, so every code path
    that deletes an Audio/Video row must call this in the same session.
    """
    await session.execute(
        delete(MediaCategory).where(
            MediaCategory.media_type == media_type,
            MediaCategory.media_id == media_id,
        )
    )
    item_filter = (
        StudyTrailItem.media_type == media_type,
        StudyTrailItem.media_id == media_id,
    )
    trail_ids = (
        (
            await session.execute(
                select(StudyTrailItem.trail_id).where(*item_filter).distinct()
            )
        )
        .scalars()
        .all()
    )
    if not trail_ids:
        return
    await session.execute(delete(StudyTrailItem).where(*item_filter))
    now = datetime.now()
    for trail_id in trail_ids:
        await renumber_trail_items(session, trail_id)
        trail = await session.get(StudyTrail, trail_id)
        if trail is not None:
            trail.modified_date = now
    await session.flush()


async def media_exists(session: AsyncSession, media_type: str, media_id: str) -> bool:
    """True when the media row exists (lookup by primary key only)."""
    model = Audio if media_type == "audio" else Video
    result = await session.execute(select(model.id).where(model.id == media_id))
    return result.scalar_one_or_none() is not None


async def load_media(
    session: AsyncSession, refs: Iterable[MediaRef]
) -> dict[MediaRef, MediaRow]:
    """Bulk-load audios/videos by primary key (videos with their folder)."""
    refs = list(refs)
    audio_ids = {media_id for media_type, media_id in refs if media_type == "audio"}
    video_ids = {media_id for media_type, media_id in refs if media_type == "video"}
    loaded: dict[MediaRef, MediaRow] = {}
    if audio_ids:
        result = await session.execute(select(Audio).where(Audio.id.in_(audio_ids)))
        for audio in result.scalars().all():
            loaded[("audio", audio.id)] = audio
    if video_ids:
        result = await session.execute(
            select(Video)
            .options(selectinload(Video.folder))
            .where(Video.id.in_(video_ids))
        )
        for video in result.scalars().all():
            loaded[("video", video.id)] = video
    return loaded


def _transcription_status_values(
    status: str,
    transcription_path: Optional[str],
    error: Optional[str],
    provider: Optional[str],
    language: Optional[str],
) -> dict[str, object]:
    """Colunas de uma mudança de status, gravadas em um único UPDATE.

    ``error`` só vale com "error"; qualquer outro status o limpa. Provedor,
    idioma e momento do envio são gravados junto com "queued" e ficam intactos
    nos demais status.
    """
    values: dict[str, object] = {
        "transcription_status": status,
        "transcription_error": error if status == "error" else None,
    }
    if transcription_path is not None:
        values["transcription_path"] = transcription_path
    if status == "queued":
        values["transcription_provider"] = provider
        values["transcription_language"] = language
        values["transcription_queued_at"] = datetime.now()
    return values


class AudioRepository:
    """Repositório para operações de áudio no banco de dados"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, audio_id: str) -> Optional[Audio]:
        """Busca áudio pelo ID"""
        result = await self.session.execute(select(Audio).where(Audio.id == audio_id))
        return result.scalar_one_or_none()

    async def get_by_youtube_id(self, youtube_id: str) -> Optional[Audio]:
        """Busca áudio pelo ID do YouTube"""
        result = await self.session.execute(
            select(Audio).where(Audio.youtube_id == youtube_id)
        )
        return result.scalar_one_or_none()

    async def get_by_external_id(
        self, external_id: str, source: Optional[str] = None
    ) -> Optional[Audio]:
        """Busca áudio pelo external_id (opcionalmente filtrando por source)."""
        query = select(Audio).where(Audio.external_id == external_id)
        if source is not None:
            query = query.where(Audio.source == source)
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def get_all(self, order_by_date: bool = True) -> List[Audio]:
        """Lista todos os áudios"""
        query = select(Audio)
        if order_by_date:
            query = query.order_by(Audio.modified_date.desc())
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def get_by_status(self, status: str) -> List[Audio]:
        """Lista áudios por status de download"""
        result = await self.session.execute(
            select(Audio).where(Audio.download_status == status)
        )
        return list(result.scalars().all())

    async def get_by_transcription_status(self, statuses: List[str]) -> List[Audio]:
        """Lista áudios cujo transcription_status está em ``statuses``.

        Usado pela recuperação de fila no startup para encontrar transcrições
        órfãs (``queued``/``started``) deixadas para trás por um restart do
        servidor.
        """
        if not statuses:
            return []
        result = await self.session.execute(
            select(Audio).where(Audio.transcription_status.in_(statuses))
        )
        return list(result.scalars().all())

    async def create(self, audio: Audio) -> Audio:
        """Cria um novo áudio"""
        self.session.add(audio)
        await self.session.flush()
        await self.session.refresh(audio)
        return audio

    async def update(self, audio_id: str, **kwargs) -> Optional[Audio]:
        """Atualiza um áudio"""
        kwargs["modified_date"] = datetime.now()

        await self.session.execute(
            update(Audio).where(Audio.id == audio_id).values(**kwargs)
        )
        await self.session.flush()
        return await self.get_by_id(audio_id)

    async def delete(self, audio_id: str) -> bool:
        """Remove um áudio (e suas categorias e itens de trilha)"""
        await delete_media_links(self.session, "audio", audio_id)
        result = await self.session.execute(delete(Audio).where(Audio.id == audio_id))
        return result.rowcount > 0

    async def update_download_status(
        self, audio_id: str, status: str, progress: int = None, error: str = None
    ) -> Optional[Audio]:
        """Atualiza o status de download de um áudio"""
        update_data = {"download_status": status, "modified_date": datetime.now()}
        if progress is not None:
            update_data["download_progress"] = progress
        if error is not None:
            update_data["download_error"] = error

        return await self.update(audio_id, **update_data)

    async def update_transcription_status(
        self,
        audio_id: str,
        status: str,
        transcription_path: Optional[str] = None,
        error: Optional[str] = None,
        *,
        provider: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Optional[Audio]:
        """Atualiza o status de transcrição de um áudio"""
        return await self.update(
            audio_id,
            **_transcription_status_values(
                status, transcription_path, error, provider, language
            ),
        )

    async def complete_download(
        self, audio_id: str, path: str, directory: str, filesize: int
    ) -> Optional[Audio]:
        """Marca o download como concluído com os dados do arquivo"""
        return await self.update(
            audio_id,
            path=path,
            directory=directory,
            filesize=filesize,
            download_status="ready",
            download_progress=100,
        )

    async def search_by_keyword(self, keyword: str) -> List[Audio]:
        """Busca áudios por palavra-chave no título ou keywords"""
        keyword_lower = keyword.lower()
        result = await self.session.execute(
            select(Audio).where(
                (Audio.title.ilike(f"%{keyword_lower}%"))
                | (Audio.keywords.ilike(f"%{keyword_lower}%"))
            )
        )
        return list(result.scalars().all())

    async def update_folder(
        self, audio_id: str, folder_id: Optional[str]
    ) -> Optional[Audio]:
        """Atualiza a pasta de um áudio"""
        return await self.update(audio_id, folder_id=folder_id)

    async def get_by_folder(self, folder_id: Optional[str]) -> List[Audio]:
        """Lista áudios por pasta (track_number ASC nulls last, then created_date)."""
        order = (
            Audio.track_number.asc().nulls_last(),
            Audio.created_date.asc(),
        )
        if folder_id is None:
            result = await self.session.execute(
                select(Audio).where(Audio.folder_id.is_(None)).order_by(*order)
            )
        else:
            result = await self.session.execute(
                select(Audio).where(Audio.folder_id == folder_id).order_by(*order)
            )
        return list(result.scalars().all())

    async def register_play(self, audio_id: str) -> Optional[Audio]:
        """Registra uma reprodução: incrementa ``play_count`` atomicamente no SQL.

        Não altera ``modified_date`` — as listagens ordenam por ele e uma
        reprodução não deve reordená-las. Retorna a linha recarregada do banco
        (``populate_existing`` evita leitura obsoleta do identity map) ou
        ``None`` se o ID não existir.
        """
        await self.session.flush()
        result = await self.session.execute(
            update(Audio)
            .where(Audio.id == audio_id)
            .values(
                play_count=func.coalesce(Audio.play_count, 0) + 1,
                last_played_at=datetime.now(),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            return None
        await self.session.flush()
        refreshed = await self.session.execute(
            select(Audio)
            .where(Audio.id == audio_id)
            .execution_options(populate_existing=True)
        )
        return refreshed.scalar_one_or_none()

    async def get_most_played(self, limit: int) -> List[Audio]:
        """Itens mais reproduzidos (play_count > 0), play_count DESC, last_played_at DESC."""
        query = (
            select(Audio)
            .where(Audio.play_count > 0)
            .order_by(Audio.play_count.desc(), Audio.last_played_at.desc().nulls_last())
            .limit(limit)
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())


class VideoRepository:
    """Repositório para operações de vídeo no banco de dados"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, video_id: str) -> Optional[Video]:
        """Busca vídeo pelo ID"""
        result = await self.session.execute(select(Video).where(Video.id == video_id))
        return result.scalar_one_or_none()

    async def get_by_youtube_id(self, youtube_id: str) -> Optional[Video]:
        """Busca vídeo pelo ID do YouTube"""
        result = await self.session.execute(
            select(Video).where(Video.youtube_id == youtube_id)
        )
        return result.scalar_one_or_none()

    async def get_by_external_id(
        self, external_id: str, source: Optional[str] = None
    ) -> Optional[Video]:
        """Busca vídeo pelo external_id (opcionalmente filtrando por source)."""
        query = select(Video).where(Video.external_id == external_id)
        if source is not None:
            query = query.where(Video.source == source)
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def get_all(self, order_by_date: bool = True) -> List[Video]:
        """Lista todos os vídeos"""
        query = select(Video).options(joinedload(Video.folder))
        if order_by_date:
            query = query.order_by(Video.modified_date.desc())
        result = await self.session.execute(query)
        return list(result.unique().scalars().all())

    async def get_by_status(self, status: str) -> List[Video]:
        """Lista vídeos por status de download"""
        result = await self.session.execute(
            select(Video).where(Video.download_status == status)
        )
        return list(result.scalars().all())

    async def get_by_transcription_status(self, statuses: List[str]) -> List[Video]:
        """Lista vídeos cujo transcription_status está em ``statuses``.

        Usado pela recuperação de fila no startup para encontrar transcrições
        órfãs (``queued``/``started``) deixadas para trás por um restart do
        servidor.
        """
        if not statuses:
            return []
        result = await self.session.execute(
            select(Video).where(Video.transcription_status.in_(statuses))
        )
        return list(result.scalars().all())

    async def create(self, video: Video) -> Video:
        """Cria um novo vídeo"""
        self.session.add(video)
        await self.session.flush()
        await self.session.refresh(video)
        return video

    async def update(self, video_id: str, **kwargs) -> Optional[Video]:
        """Atualiza um vídeo"""
        kwargs["modified_date"] = datetime.now()

        await self.session.execute(
            update(Video).where(Video.id == video_id).values(**kwargs)
        )
        await self.session.flush()
        return await self.get_by_id(video_id)

    async def delete(self, video_id: str) -> bool:
        """Remove um vídeo (e suas categorias e itens de trilha)"""
        await delete_media_links(self.session, "video", video_id)
        result = await self.session.execute(delete(Video).where(Video.id == video_id))
        return result.rowcount > 0

    async def update_download_status(
        self, video_id: str, status: str, progress: int = None, error: str = None
    ) -> Optional[Video]:
        """Atualiza o status de download de um vídeo"""
        update_data = {"download_status": status, "modified_date": datetime.now()}
        if progress is not None:
            update_data["download_progress"] = progress
        if error is not None:
            update_data["download_error"] = error

        return await self.update(video_id, **update_data)

    async def complete_download(
        self,
        video_id: str,
        path: str,
        directory: str,
        filesize: int,
        duration: float = None,
        resolution: str = None,
    ) -> Optional[Video]:
        """Marca o download como concluído com os dados do arquivo"""
        update_data = {
            "path": path,
            "directory": directory,
            "filesize": filesize,
            "download_status": "ready",
            "download_progress": 100,
        }
        if duration is not None:
            update_data["duration"] = duration
        if resolution is not None:
            update_data["resolution"] = resolution

        return await self.update(video_id, **update_data)

    async def update_transcription_status(
        self,
        video_id: str,
        status: str,
        transcription_path: Optional[str] = None,
        error: Optional[str] = None,
        *,
        provider: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Optional[Video]:
        """Atualiza o status de transcrição de um vídeo"""
        return await self.update(
            video_id,
            **_transcription_status_values(
                status, transcription_path, error, provider, language
            ),
        )

    async def update_folder(
        self, video_id: str, folder_id: Optional[str]
    ) -> Optional[Video]:
        """Atualiza a pasta de um vídeo"""
        return await self.update(video_id, folder_id=folder_id)

    async def get_by_folder(self, folder_id: Optional[str]) -> List[Video]:
        """Lista vídeos por pasta (track_number ASC nulls last, then created_date)."""
        order = (
            Video.track_number.asc().nulls_last(),
            Video.created_date.asc(),
        )
        query = select(Video).options(joinedload(Video.folder)).order_by(*order)
        if folder_id is None:
            query = query.where(Video.folder_id.is_(None))
        else:
            query = query.where(Video.folder_id == folder_id)
        result = await self.session.execute(query)
        return list(result.unique().scalars().all())

    async def register_play(self, video_id: str) -> Optional[Video]:
        """Registra uma reprodução: incrementa ``play_count`` atomicamente no SQL.

        Não altera ``modified_date`` — as listagens ordenam por ele e uma
        reprodução não deve reordená-las. Retorna a linha recarregada do banco
        (``populate_existing`` evita leitura obsoleta do identity map) ou
        ``None`` se o ID não existir.
        """
        await self.session.flush()
        result = await self.session.execute(
            update(Video)
            .where(Video.id == video_id)
            .values(
                play_count=func.coalesce(Video.play_count, 0) + 1,
                last_played_at=datetime.now(),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 0:
            return None
        await self.session.flush()
        refreshed = await self.session.execute(
            select(Video)
            .where(Video.id == video_id)
            .execution_options(populate_existing=True)
        )
        return refreshed.scalar_one_or_none()

    async def get_most_played(self, limit: int) -> List[Video]:
        """Itens mais reproduzidos (play_count > 0), play_count DESC, last_played_at DESC."""
        query = (
            select(Video)
            .options(selectinload(Video.folder))
            .where(Video.play_count > 0)
            .order_by(Video.play_count.desc(), Video.last_played_at.desc().nulls_last())
            .limit(limit)
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())


class FolderRepository:
    """Repositório para operações de pasta no banco de dados"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, folder_id: str) -> Optional[Folder]:
        """Busca pasta pelo ID"""
        result = await self.session.execute(
            select(Folder).where(Folder.id == folder_id)
        )
        return result.scalar_one_or_none()

    async def get_all(self, order_by_name: bool = True) -> List[Folder]:
        """Lista todas as pastas"""
        query = select(Folder)
        if order_by_name:
            query = query.order_by(Folder.name)
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def get_root_folders(self) -> List[Folder]:
        """Lista pastas raiz (sem parent)"""
        result = await self.session.execute(
            select(Folder).where(Folder.parent_id.is_(None)).order_by(Folder.name)
        )
        return list(result.scalars().all())

    async def get_children(self, folder_id: str) -> List[Folder]:
        """Lista subpastas de uma pasta"""
        result = await self.session.execute(
            select(Folder).where(Folder.parent_id == folder_id).order_by(Folder.name)
        )
        return list(result.scalars().all())

    async def create(self, folder: Folder) -> Folder:
        """Cria uma nova pasta"""
        self.session.add(folder)
        await self.session.flush()
        await self.session.refresh(folder)
        return folder

    async def update(self, folder_id: str, **kwargs) -> Optional[Folder]:
        """Atualiza uma pasta"""
        kwargs["modified_date"] = datetime.now()

        await self.session.execute(
            update(Folder).where(Folder.id == folder_id).values(**kwargs)
        )
        await self.session.flush()
        return await self.get_by_id(folder_id)

    async def delete(self, folder_id: str) -> bool:
        """Remove uma pasta"""
        result = await self.session.execute(
            delete(Folder).where(Folder.id == folder_id)
        )
        return result.rowcount > 0

    async def get_path(self, folder_id: str) -> List[Folder]:
        """Retorna o caminho completo da pasta (da raiz até a pasta)"""
        path = []
        current = await self.get_by_id(folder_id)

        while current:
            path.insert(0, current)
            if current.parent_id:
                current = await self.get_by_id(current.parent_id)
            else:
                current = None

        return path

    async def has_children(self, folder_id: str) -> bool:
        """Verifica se a pasta tem subpastas"""
        result = await self.session.execute(
            select(Folder.id).where(Folder.parent_id == folder_id).limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def has_items(self, folder_id: str) -> bool:
        """Verifica se a pasta tem itens (áudios ou vídeos)"""
        audio_result = await self.session.execute(
            select(Audio.id).where(Audio.folder_id == folder_id).limit(1)
        )
        if audio_result.scalar_one_or_none():
            return True

        video_result = await self.session.execute(
            select(Video.id).where(Video.folder_id == folder_id).limit(1)
        )
        return video_result.scalar_one_or_none() is not None

    async def count_items(self, folder_id: str) -> dict:
        """Conta itens em uma pasta"""
        from sqlalchemy import func

        audio_result = await self.session.execute(
            select(func.count(Audio.id)).where(Audio.folder_id == folder_id)
        )
        video_result = await self.session.execute(
            select(func.count(Video.id)).where(Video.folder_id == folder_id)
        )

        audio_count = audio_result.scalar() or 0
        video_count = video_result.scalar() or 0

        return {
            "audios": audio_count,
            "videos": video_count,
            "total": audio_count + video_count,
        }

    async def get_by_external_playlist_id(
        self, external_playlist_id: str, kind: str
    ) -> Optional[Folder]:
        """Pasta mais antiga de um tipo já ligada a uma playlist externa."""
        result = await self.session.execute(
            select(Folder)
            .where(
                Folder.external_playlist_id == external_playlist_id,
                Folder.kind == kind,
            )
            .order_by(Folder.created_date.asc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_albums(self) -> List[Folder]:
        """Lista pastas do tipo álbum (playlists de áudio)."""
        result = await self.session.execute(
            select(Folder).where(Folder.kind == "album").order_by(Folder.name.asc())
        )
        return list(result.scalars().all())

    async def count_ready_audios(self, folder_id: str) -> int:
        """Conta faixas prontas (download_status=ready) em uma pasta."""
        from sqlalchemy import func

        result = await self.session.execute(
            select(func.count(Audio.id)).where(
                Audio.folder_id == folder_id,
                Audio.download_status == "ready",
            )
        )
        return result.scalar() or 0


class CategoryRepository:
    """Categories and their (media_type, media_id) assignments."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, category_id: str) -> Optional[Category]:
        return await self.session.get(Category, category_id)

    async def get_all(self) -> List[Category]:
        """All categories ordered by name (case-insensitive, Unicode-aware)."""
        result = await self.session.execute(select(Category))
        return sorted(result.scalars().all(), key=lambda c: (c.name.casefold(), c.id))

    async def find_by_name(
        self, name: str, exclude_id: Optional[str] = None
    ) -> Optional[Category]:
        """Case-insensitive lookup done in Python (SQLite lower() is ASCII-only)."""
        wanted = name.strip().casefold()
        for category in await self.get_all():
            if category.id != exclude_id and category.name.strip().casefold() == wanted:
                return category
        return None

    async def create(self, name: str, color: Optional[str]) -> Category:
        category = Category(name=name, color=color)
        self.session.add(category)
        await self.session.flush()
        return category

    async def delete(self, category_id: str) -> bool:
        await self.session.execute(
            delete(MediaCategory).where(MediaCategory.category_id == category_id)
        )
        result = await self.session.execute(
            delete(Category).where(Category.id == category_id)
        )
        await self.session.flush()
        return result.rowcount > 0

    async def existing_ids(self, category_ids: Iterable[str]) -> set[str]:
        ids = set(category_ids)
        if not ids:
            return set()
        result = await self.session.execute(
            select(Category.id).where(Category.id.in_(ids))
        )
        return set(result.scalars().all())

    async def media_counts(self) -> dict[str, dict[str, int]]:
        """``{category_id: {"audio": n, "video": n}}`` over live media only."""
        result = await self.session.execute(
            select(
                MediaCategory.category_id,
                MediaCategory.media_type,
                func.count(),
            )
            .where(
                media_exists_clause(MediaCategory.media_type, MediaCategory.media_id)
            )
            .group_by(MediaCategory.category_id, MediaCategory.media_type)
        )
        counts: dict[str, dict[str, int]] = {}
        for category_id, media_type, count in result.all():
            counts.setdefault(category_id, {"audio": 0, "video": 0})[media_type] = count
        return counts

    async def assignments(self) -> List[tuple[str, str, str]]:
        """``(media_type, media_id, category_id)`` rows of live media."""
        result = await self.session.execute(
            select(
                MediaCategory.media_type,
                MediaCategory.media_id,
                MediaCategory.category_id,
            )
            .join(Category, Category.id == MediaCategory.category_id)
            .where(
                media_exists_clause(MediaCategory.media_type, MediaCategory.media_id)
            )
            .order_by(MediaCategory.created_date.asc(), Category.name.asc())
        )
        return [tuple(row) for row in result.all()]

    async def get_media_category_ids(self, media_type: str, media_id: str) -> List[str]:
        result = await self.session.execute(
            select(MediaCategory.category_id)
            .where(
                MediaCategory.media_type == media_type,
                MediaCategory.media_id == media_id,
            )
            .order_by(MediaCategory.created_date.asc())
        )
        return list(result.scalars().all())

    async def replace_media_categories(
        self, media_type: str, media_id: str, category_ids: List[str]
    ) -> None:
        """Replace the full category set of one media (keeps unchanged rows)."""
        current = set(await self.get_media_category_ids(media_type, media_id))
        wanted = set(category_ids)
        removed = current - wanted
        if removed:
            await self.session.execute(
                delete(MediaCategory).where(
                    MediaCategory.media_type == media_type,
                    MediaCategory.media_id == media_id,
                    MediaCategory.category_id.in_(removed),
                )
            )
        now = datetime.now()
        for category_id in category_ids:
            if category_id not in current:
                self.session.add(
                    MediaCategory(
                        category_id=category_id,
                        media_type=media_type,
                        media_id=media_id,
                        created_date=now,
                    )
                )
        await self.session.flush()

    async def folder_counts(self) -> List[tuple[str, str, int]]:
        """``(folder_id, category_id, count)`` over media directly in each folder."""
        rows: List[tuple[str, str, int]] = []
        for media_type, model in (("audio", Audio), ("video", Video)):
            result = await self.session.execute(
                select(model.folder_id, MediaCategory.category_id, func.count())
                .join(
                    MediaCategory,
                    and_(
                        MediaCategory.media_type == media_type,
                        MediaCategory.media_id == model.id,
                    ),
                )
                .join(Folder, Folder.id == model.folder_id)
                .group_by(model.folder_id, MediaCategory.category_id)
            )
            rows.extend(tuple(row) for row in result.all())
        return rows


class StudyTrailRepository:
    """Study trails ("trilhas") and their ordered items."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, trail_id: str) -> Optional[StudyTrail]:
        return await self.session.get(StudyTrail, trail_id)

    async def get_all(self) -> List[StudyTrail]:
        result = await self.session.execute(
            select(StudyTrail).order_by(
                StudyTrail.modified_date.desc(), StudyTrail.created_date.desc()
            )
        )
        return list(result.scalars().all())

    async def create(
        self, name: str, description: Optional[str], color: Optional[str]
    ) -> StudyTrail:
        now = datetime.now()
        trail = StudyTrail(
            name=name,
            description=description,
            color=color,
            created_date=now,
            modified_date=now,
        )
        self.session.add(trail)
        await self.session.flush()
        return trail

    async def delete(self, trail_id: str) -> bool:
        await self.session.execute(
            delete(StudyTrailItem).where(StudyTrailItem.trail_id == trail_id)
        )
        result = await self.session.execute(
            delete(StudyTrail).where(StudyTrail.id == trail_id)
        )
        await self.session.flush()
        return result.rowcount > 0

    async def get_items(self, trail_id: str) -> List[StudyTrailItem]:
        result = await self.session.execute(
            select(StudyTrailItem)
            .where(StudyTrailItem.trail_id == trail_id)
            .order_by(StudyTrailItem.position.asc(), StudyTrailItem.created_date.asc())
        )
        return list(result.scalars().all())

    async def get_item(self, trail_id: str, item_id: str) -> Optional[StudyTrailItem]:
        result = await self.session.execute(
            select(StudyTrailItem).where(
                StudyTrailItem.id == item_id, StudyTrailItem.trail_id == trail_id
            )
        )
        return result.scalar_one_or_none()

    async def find_item(
        self, trail_id: str, media_type: str, media_id: str, mode: str
    ) -> Optional[StudyTrailItem]:
        result = await self.session.execute(
            select(StudyTrailItem).where(
                StudyTrailItem.trail_id == trail_id,
                StudyTrailItem.media_type == media_type,
                StudyTrailItem.media_id == media_id,
                StudyTrailItem.mode == mode,
            )
        )
        return result.scalar_one_or_none()

    async def add_item(
        self,
        trail_id: str,
        media_type: str,
        media_id: str,
        mode: str,
        note: Optional[str],
    ) -> StudyTrailItem:
        """Append an item at the end of the trail (position = max + 1)."""
        await self.session.flush()
        max_position = (
            await self.session.execute(
                select(func.max(StudyTrailItem.position)).where(
                    StudyTrailItem.trail_id == trail_id
                )
            )
        ).scalar()
        item = StudyTrailItem(
            trail_id=trail_id,
            media_type=media_type,
            media_id=media_id,
            mode=mode,
            note=note,
            position=0 if max_position is None else max_position + 1,
            created_date=datetime.now(),
        )
        self.session.add(item)
        await self.session.flush()
        return item

    async def delete_item(self, item: StudyTrailItem) -> None:
        trail_id = item.trail_id
        await self.session.delete(item)
        await self.session.flush()
        await renumber_trail_items(self.session, trail_id)

    async def item_stats(self, trail_ids: List[str]) -> dict[str, tuple[int, int]]:
        """``{trail_id: (item_count, completed_count)}``."""
        if not trail_ids:
            return {}
        result = await self.session.execute(
            select(
                StudyTrailItem.trail_id,
                func.count(),
                func.count(StudyTrailItem.completed_at),
            )
            .where(StudyTrailItem.trail_id.in_(trail_ids))
            .group_by(StudyTrailItem.trail_id)
        )
        return {trail_id: (total, done) for trail_id, total, done in result.all()}

    async def category_counts(self, trail_ids: List[str]) -> List[tuple[str, str, int]]:
        """``(trail_id, category_id, count)`` over each trail's DISTINCT live media."""
        if not trail_ids:
            return []
        distinct_media = (
            select(
                StudyTrailItem.trail_id,
                StudyTrailItem.media_type,
                StudyTrailItem.media_id,
            )
            .where(StudyTrailItem.trail_id.in_(trail_ids))
            .distinct()
            .subquery()
        )
        result = await self.session.execute(
            select(
                distinct_media.c.trail_id,
                MediaCategory.category_id,
                func.count(),
            )
            .select_from(distinct_media)
            .join(
                MediaCategory,
                and_(
                    MediaCategory.media_type == distinct_media.c.media_type,
                    MediaCategory.media_id == distinct_media.c.media_id,
                ),
            )
            .where(
                media_exists_clause(
                    distinct_media.c.media_type, distinct_media.c.media_id
                )
            )
            .group_by(distinct_media.c.trail_id, MediaCategory.category_id)
        )
        return [tuple(row) for row in result.all()]

    async def modes_for_media(self, media_type: str, media_id: str) -> dict[str, set]:
        """``{trail_id: {mode, ...}}`` for trails that already contain the media."""
        result = await self.session.execute(
            select(StudyTrailItem.trail_id, StudyTrailItem.mode).where(
                StudyTrailItem.media_type == media_type,
                StudyTrailItem.media_id == media_id,
            )
        )
        modes: dict[str, set] = {}
        for trail_id, mode in result.all():
            modes.setdefault(trail_id, set()).add(mode)
        return modes
