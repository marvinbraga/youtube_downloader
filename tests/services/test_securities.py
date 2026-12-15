"""Security configuration: required SECRET_KEY and AUTHORIZED_CLIENTS parsing."""

import jwt as PyJWT
import pytest
from fastapi.testclient import TestClient
from loguru import logger

import app.services.securities as securities
from app.services.securities import (
    DEFAULT_AUTHORIZED_CLIENTS,
    parse_authorized_clients,
    validate_secret_key,
    validate_security_config,
)
from app.uwtv.main import app


# --------------------------------------------------------------------------
# SECRET_KEY
# --------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "   "])
def test_validate_secret_key_rejects_missing_or_blank(value):
    with pytest.raises(ValueError, match="SECRET_KEY"):
        validate_secret_key(value)


def test_validate_secret_key_warns_when_short_but_accepts():
    messages: list[str] = []
    sink_id = logger.add(lambda m: messages.append(str(m)), level="WARNING")
    try:
        assert validate_secret_key("short-key") == "short-key"
    finally:
        logger.remove(sink_id)
    assert any("32 bytes" in m for m in messages)


def test_validate_secret_key_accepts_strong_key_without_warning():
    messages: list[str] = []
    sink_id = logger.add(lambda m: messages.append(str(m)), level="WARNING")
    try:
        validate_secret_key("x" * 64)
    finally:
        logger.remove(sink_id)
    assert messages == []


def test_app_startup_fails_without_secret_key(monkeypatch):
    monkeypatch.setattr(securities, "SECRET_KEY", "")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        with TestClient(app):
            pass


def test_token_operations_refuse_empty_secret_key(monkeypatch):
    monkeypatch.setattr(securities, "SECRET_KEY", "")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        securities.create_access_token({"sub": "x"})
    forged = PyJWT.encode({"sub": "x"}, "", algorithm="HS256")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        securities.verify_token_sync(forged)


# --------------------------------------------------------------------------
# AUTHORIZED_CLIENTS
# --------------------------------------------------------------------------


def test_authorized_clients_absent_falls_back_to_default_client():
    clients = parse_authorized_clients(None)
    assert clients == DEFAULT_AUTHORIZED_CLIENTS
    assert clients["your_client_id"]["secret"] == "your_client_secret"
    # A copy: mutating the result must not change the default.
    clients["other"] = {"secret": "s", "name": "other"}
    assert "other" not in DEFAULT_AUTHORIZED_CLIENTS


def test_authorized_clients_parses_documented_format():
    clients = parse_authorized_clients(" web : s3cr3t , cli:abc:def ,")
    assert clients == {
        "web": {"secret": "s3cr3t", "name": "web"},
        "cli": {"secret": "abc:def", "name": "cli"},
    }


@pytest.mark.parametrize(
    "raw", ["", "   ", ",", "no-separator", ":secret-only", "client-only:"]
)
def test_authorized_clients_rejects_empty_or_malformed(raw):
    with pytest.raises(ValueError, match="AUTHORIZED_CLIENTS"):
        parse_authorized_clients(raw)


def test_malformed_authorized_clients_error_does_not_leak_secret():
    with pytest.raises(ValueError) as exc_info:
        parse_authorized_clients("good:secret-value-1,broken-entry-secret")
    assert "secret-value-1" not in str(exc_info.value)
    assert "broken-entry-secret" not in str(exc_info.value)


def test_app_startup_fails_with_malformed_authorized_clients(monkeypatch):
    monkeypatch.setattr(
        securities, "_AUTHORIZED_CLIENTS_ERROR", "AUTHORIZED_CLIENTS inválida"
    )
    with pytest.raises(RuntimeError, match="AUTHORIZED_CLIENTS"):
        validate_security_config()
    with pytest.raises(RuntimeError, match="AUTHORIZED_CLIENTS"):
        with TestClient(app):
            pass
