"""Schema + repository contract for ``transcription_error``."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.database import _apply_schema_migrations
from app.db.models import Audio, Base, Video
from app.db.repositories import AudioRepository, VideoRepository

BOTH = pytest.mark.parametrize(
    "model,repository", [(Audio, AudioRepository), (Video, VideoRepository)]
)


@pytest.mark.anyio
@BOTH
async def test_migration_adds_nullable_column_once(model, repository):
    table = model.__tablename__
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.exec_driver_sql(
                f"ALTER TABLE {table} DROP COLUMN transcription_error"
            )
            await _apply_schema_migrations(conn)
            await _apply_schema_migrations(conn)
            info = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
            columns = {row[1]: row for row in info.fetchall()}
    finally:
        await engine.dispose()
    assert columns["transcription_error"][3] == 0  # nullable


@pytest.mark.anyio
@BOTH
@pytest.mark.parametrize("status", ["none", "queued", "started", "ended"])
async def test_error_is_cleared_by_any_other_status(model, repository, status):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            session.add(model(id="x", title="T", name="T"))
            await session.flush()
            repo = repository(session)
            failed = await repo.update_transcription_status(
                "x", "error", error="motivo"
            )
            assert failed.to_dict()["transcription_error"] == "motivo"
            other = await repo.update_transcription_status("x", status, error="motivo")
            assert other.to_dict()["transcription_error"] is None
    finally:
        await engine.dispose()
