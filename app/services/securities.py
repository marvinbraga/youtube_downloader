import os
from datetime import timedelta, datetime
from typing import Dict, Optional

import jwt as PyJWT
from dotenv import load_dotenv, find_dotenv
from fastapi import Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from loguru import logger

from app.services.configs import security

load_dotenv(find_dotenv())

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
MIN_SECRET_KEY_BYTES = 32

# Obrigatória: sem fallback público. A aplicação não sobe sem ela
# (``validate_security_config`` é chamada no lifespan). Gere com:
#   openssl rand -hex 32
SECRET_KEY: str = os.environ.get("SECRET_KEY", "")

# Cliente usado pelo web client embutido ('your_client_id'/'your_client_secret').
# Só vale quando a variável AUTHORIZED_CLIENTS está AUSENTE do ambiente.
DEFAULT_AUTHORIZED_CLIENTS: Dict[str, Dict[str, str]] = {
    "your_client_id": {"secret": "your_client_secret", "name": "Your Application"}
}


def validate_secret_key(secret: Optional[str] = None) -> str:
    """Retorna a SECRET_KEY válida ou levanta ``ValueError`` se ausente/vazia.

    Sem argumento, valida o valor efetivamente em uso (``SECRET_KEY`` do módulo).
    Chaves com menos de 32 bytes são aceitas, mas geram warning.
    """
    value = SECRET_KEY if secret is None else secret
    if not value or not value.strip():
        raise ValueError(
            "SECRET_KEY não está definida (ou está vazia). Defina SECRET_KEY no "
            "ambiente/.env antes de iniciar a aplicação. Gere uma com: "
            "openssl rand -hex 32"
        )
    size = len(value.encode())
    if size < MIN_SECRET_KEY_BYTES:
        logger.warning(
            f"SECRET_KEY tem apenas {size} bytes. "
            f"Mínimo recomendado: {MIN_SECRET_KEY_BYTES} bytes. "
            "Gere com: openssl rand -hex 32"
        )
    return value


def parse_authorized_clients(raw: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Interpreta AUTHORIZED_CLIENTS (``id1:secret1,id2:secret2``).

    - ``None`` (variável ausente): cópia de ``DEFAULT_AUTHORIZED_CLIENTS``.
    - Definida mas vazia, ou com entrada malformada: ``ValueError`` (fail
      closed — nunca cai no cliente padrão por engano). A mensagem não inclui
      segredos.
    - O secret pode conter ``:`` (o split é no primeiro ``:``).
    """
    if raw is None:
        return {cid: dict(info) for cid, info in DEFAULT_AUTHORIZED_CLIENTS.items()}

    entries = [entry.strip() for entry in raw.split(",") if entry.strip()]
    if not entries:
        raise ValueError(
            "AUTHORIZED_CLIENTS está definida mas vazia. Use o formato "
            "client_id:client_secret[,client_id2:client_secret2] ou remova a "
            "variável para usar o cliente padrão."
        )

    clients: Dict[str, Dict[str, str]] = {}
    for position, entry in enumerate(entries, start=1):
        client_id, separator, secret = entry.partition(":")
        client_id, secret = client_id.strip(), secret.strip()
        if not separator or not client_id or not secret:
            raise ValueError(
                f"AUTHORIZED_CLIENTS: entrada #{position} malformada. "
                "Formato esperado: client_id:client_secret (separadas por vírgula)."
            )
        clients[client_id] = {"secret": secret, "name": client_id}
    return clients


def _load_authorized_clients() -> tuple[Dict[str, Dict[str, str]], Optional[str]]:
    try:
        return parse_authorized_clients(os.environ.get("AUTHORIZED_CLIENTS")), None
    except ValueError as exc:
        # Fail closed: nenhum cliente autorizado; o startup aborta em
        # validate_security_config com esta mensagem.
        return {}, str(exc)


AUTHORIZED_CLIENTS, _AUTHORIZED_CLIENTS_ERROR = _load_authorized_clients()


def validate_security_config() -> None:
    """Valida a configuração de segurança no startup. Levanta ``RuntimeError``."""
    try:
        validate_secret_key()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if _AUTHORIZED_CLIENTS_ERROR:
        raise RuntimeError(_AUTHORIZED_CLIENTS_ERROR)
    if not AUTHORIZED_CLIENTS:
        raise RuntimeError("AUTHORIZED_CLIENTS não contém nenhum cliente válido.")


def _secret_key() -> str:
    """SECRET_KEY em uso; recusa operar com chave vazia (evita JWT forjável)."""
    if not SECRET_KEY or not SECRET_KEY.strip():
        raise RuntimeError("SECRET_KEY não configurada; operação JWT recusada.")
    return SECRET_KEY


def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    """Cria um novo token JWT"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire})
    encoded_jwt = PyJWT.encode(to_encode, _secret_key(), algorithm=ALGORITHM)

    if isinstance(encoded_jwt, bytes):
        return encoded_jwt.decode("utf-8")
    return encoded_jwt


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """Verifica se o token é válido"""
    return verify_token_sync(credentials.credentials)


def verify_token_sync(token: str) -> dict:
    """
    Versão síncrona de verify_token para uso em contextos não-async
    """
    secret = _secret_key()
    try:
        payload = PyJWT.decode(token, secret, algorithms=[ALGORITHM])
        client_id: str = payload.get("sub")

        if client_id not in AUTHORIZED_CLIENTS:
            raise HTTPException(status_code=401, detail="Cliente não autorizado")

        return payload
    except PyJWT.ExpiredSignatureError:
        logger.error("Token expirado.")
        raise HTTPException(status_code=401, detail="Token expirado")
    except PyJWT.PyJWTError:
        logger.error("Token invalido.")
        raise HTTPException(status_code=401, detail="Token inválido")


_optional_bearer = HTTPBearer(auto_error=False)


def verify_stream_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
    token: Optional[str] = Query(
        None,
        description=(
            "JWT para players de mídia (<audio>/<video>) que não enviam header. "
            "Alternativa ao header Authorization: Bearer."
        ),
    ),
) -> dict:
    """Auth para rotas de streaming: header Bearer OU ``?token=``.

    - Precedência: se o header ``Authorization: Bearer`` estiver presente, ele
      é usado e o ``?token=`` é ignorado.
    - Nenhum dos dois: 401. Token inválido, expirado ou de cliente não
      autorizado: 403.
    """
    raw_token = credentials.credentials if credentials else token
    if not raw_token:
        raise HTTPException(
            status_code=401,
            detail="Token de autenticação ausente",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return verify_token_sync(raw_token)
    except HTTPException as exc:
        logger.warning(f"Token de streaming rejeitado: {exc.detail}")
        raise HTTPException(status_code=403, detail="Token inválido") from exc
