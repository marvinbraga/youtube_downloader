import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import app.db.database as database
from app.services.securities import verify_token
from app.uwtv.main import app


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


@pytest.fixture
def client():
    app.dependency_overrides[verify_token] = lambda: {"sub": "test_client"}
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
