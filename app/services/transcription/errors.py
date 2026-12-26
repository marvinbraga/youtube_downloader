"""Mensagens curtas e sem segredos para ``transcription_error``."""

import os
import re

MAX_ERROR_LENGTH = 300
INTERRUPTED_MESSAGE = "Transcrição interrompida pelo reinício do servidor"
NO_CONTENT_MESSAGE = "Nenhum conteúdo gerado na transcrição"

_REDACTED = "[oculto]"
_SECRET_ENV_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|CLIENTS", re.IGNORECASE)
_MIN_SECRET_LENGTH = 8

_SECRET_PATTERNS = (
    # Chaves com prefixo conhecido, inclusive parcialmente mascaradas (sk-ab***yz)
    (re.compile(r"\b(?:sk|gsk|pk|rk)[-_][\w*.\-]{4,}"), _REDACTED),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{8,}"), _REDACTED),
    (re.compile(r"\bBearer\s+[^\s'\",]+", re.IGNORECASE), f"Bearer {_REDACTED}"),
    (
        re.compile(
            r"((?:api|access|secret)[ _-]?(?:key|token)[^:=,]{0,20}[:=]\s*)[^\s,}]+",
            re.IGNORECASE,
        ),
        rf"\1{_REDACTED}",
    ),
    # Query string de URL (assinaturas presigned, tokens) e credenciais user:pass@
    (re.compile(r"(https?://[^\s?'\"]+)\?[^\s'\"]+"), r"\1"),
    (re.compile(r"(https?://)[^\s/@]+@"), r"\1"),
)


def describe_transcription_error(error: BaseException | str) -> str:
    """Resume a falha em até ``MAX_ERROR_LENGTH`` caracteres.

    Remove traceback, valores de variáveis de ambiente sensíveis e tokens com
    cara de credencial (provedores costumam ecoar a chave na mensagem).
    """
    text = str(error)
    text = text.split("Traceback (most recent call last)", 1)[0]

    secrets = {
        value
        for name, value in os.environ.items()
        if _SECRET_ENV_NAME.search(name) and len(value) >= _MIN_SECRET_LENGTH
    }
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, _REDACTED)
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)

    text = " ".join(text.split())
    if not text:
        text = (
            type(error).__name__
            if isinstance(error, BaseException)
            else "Erro desconhecido"
        )
    if len(text) > MAX_ERROR_LENGTH:
        text = text[: MAX_ERROR_LENGTH - 1].rstrip() + "…"
    return text
