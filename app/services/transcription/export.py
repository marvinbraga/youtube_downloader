"""Exportação de transcrições em ZIP."""

import re
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import IO, Iterable, Optional, Tuple

from loguru import logger

# Até este tamanho o ZIP fica em memória; acima disso vai para arquivo temporário.
_SPOOL_MAX_BYTES = 16 * 1024 * 1024

_MEDIA_EXTENSION = re.compile(
    r"\.(m4a|mp3|mp4|webm|mkv|mov|opus|ogg|wav|aac|flac|md)\Z",
    re.IGNORECASE | re.ASCII,
)
_COMBINING_MARKS = re.compile("[\u0300-\u036f]")


def slugify_file_name(file_name: Optional[str]) -> str:
    """Porta de ``slugifyFileName`` (web_client/js/app.js); manter idênticas."""
    text = _MEDIA_EXTENSION.sub("", file_name or "")
    text = unicodedata.normalize("NFKD", text)
    text = _COMBINING_MARKS.sub("", text)
    text = unicodedata.normalize("NFC", text).lower()
    # Equivale a [^\p{L}\p{N}]+ -> "-", que o módulo ``re`` não suporta.
    text = "".join(c if unicodedata.category(c)[0] in "LN" else " " for c in text)
    return "-".join(part for part in text.split(" ") if part)


def transcription_slug(name: Optional[str], media_id: str) -> str:
    safe_id = re.sub(r"[^\w.-]", "_", media_id)
    return slugify_file_name(name) or f"transcription_{safe_id}"


def _unique_name(slug: str, used: set[str]) -> str:
    candidate = slug
    suffix = 2
    while candidate in used:
        candidate = f"{slug}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def build_transcriptions_zip(
    entries: Iterable[Tuple[str, Path]], root: Path
) -> Tuple[Optional[IO[bytes]], int]:
    """Monta o ZIP com ``(slug, caminho)``; bloqueante, rode fora do event loop.

    Só lê arquivos regulares que resolvem para dentro de ``root``. Retorna o
    arquivo posicionado no início e o tamanho, ou ``(None, 0)`` se nada entrou.
    """
    resolved_root = root.resolve()
    used: set[str] = set()
    output = tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_BYTES)
    try:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for slug, path in entries:
                try:
                    resolved = path.resolve()
                    if not resolved.is_relative_to(resolved_root):
                        logger.warning(f"Transcrição fora de downloads: {path}")
                        continue
                    if not resolved.is_file():
                        continue
                    content = resolved.read_bytes()
                except (OSError, ValueError, RuntimeError) as exc:
                    logger.warning(f"Falha ao ler transcrição {path}: {exc}")
                    continue
                archive.writestr(f"{_unique_name(slug, used)}.md", content)
        if not used:
            output.close()
            return None, 0
        size = output.tell()
        output.seek(0)
        return output, size
    except BaseException:
        output.close()
        raise
