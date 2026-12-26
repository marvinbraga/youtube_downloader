import os

# Must run BEFORE importing the app: ``app.services.securities`` reads these at
# import time (after ``load_dotenv``, which never overrides existing vars), so
# the suite never depends on ``.env``. ``test_client`` matches the sub returned
# by the ``client`` fixture's ``verify_token`` override.
os.environ.setdefault("SECRET_KEY", "test-secret-key-" + "0" * 48)
os.environ.setdefault("AUTHORIZED_CLIENTS", "test_client:test_client_secret")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool  # noqa: E402

import app.db.database as database  # noqa: E402
import app.services.securities as securities  # noqa: E402
from app.services.securities import create_access_token, verify_token  # noqa: E402
from app.uwtv.main import _transcription_jobs, app  # noqa: E402

STREAM_TEST_CLIENT_ID = "stream-test-client"


@pytest.fixture(autouse=True)
def clear_cookie_env(monkeypatch):
    """Drop cookie settings loaded from ``.env``.

    ``.env`` points ``YT_COOKIES_FILE`` at a container-only path
    (``/app/cookies/youtube.txt``), so on the host the app startup check
    aborts every test that starts the app. Tests that need cookies set
    them explicitly with ``monkeypatch.setenv``.
    """
    for name in list(os.environ):
        if name.endswith(("_COOKIES_FILE", "_COOKIES_FROM_BROWSER")):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    """Point the app's engine/session factory at a throwaway SQLite file.

    ``TestClient(app)`` runs the lifespan, which calls ``init_db()`` (create_all
    + schema migrations) and other startup writes. Without this fixture those
    would hit the real ``data/youtube_downloader.db``. ``init_db`` and
    ``get_db_context`` read the module globals at call time, so patching them
    is enough. NullPool avoids sharing pooled aiosqlite connections across the
    per-TestClient event loops.
    """
    db_path = tmp_path / "test_youtube_downloader.db"
    test_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    test_session_factory = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "AsyncSessionLocal", test_session_factory)
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)
    yield test_engine


@pytest.fixture(autouse=True)
def clear_transcription_jobs():
    """Jobs whose ``submit`` was mocked never run, so they never leave the registry."""
    _transcription_jobs.clear()
    yield
    _transcription_jobs.clear()


@pytest.fixture
def client():
    app.dependency_overrides[verify_token] = lambda: {"sub": "test_client"}
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def raw_client():
    """TestClient with the real auth dependencies (no overrides)."""
    app.dependency_overrides.clear()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def stream_token(monkeypatch) -> str:
    """A valid JWT for a client registered only for the current test."""
    monkeypatch.setitem(
        securities.AUTHORIZED_CLIENTS,
        STREAM_TEST_CLIENT_ID,
        {"secret": "unused", "name": "Stream tests"},
    )
    return create_access_token({"sub": STREAM_TEST_CLIENT_ID})
