"""Schema + repository contract for play tracking (``play_count`` / ``last_played_at``).

Columns (both ``audios`` and ``videos``):
- ``play_count``: INTEGER NOT NULL DEFAULT 0
- ``last_played_at``: DATETIME, nullable
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.database import _apply_schema_migrations
from app.db.models import Audio, Base, Folder, Video
from app.db.repositories import AudioRepository, VideoRepository


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _apply_schema_migrations(conn)
    factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    try:
        yield factory
    finally:
        await engine.dispose()


async def _cols(conn, table: str) -> dict:
    result = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
    return {row[1]: row for row in result.fetchall()}


# --------------------------------------------------------------------------
# Migration
# --------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("table", ["audios", "videos"])
async def test_migration_adds_play_columns_to_legacy_table_and_is_idempotent(table):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # Simulate a pre-feature DB: drop the columns the ORM now maps.
            existing = await _cols(conn, table)
            for col in ("play_count", "last_played_at"):
                if col in existing:
                    await conn.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {col}")
            assert "play_count" not in await _cols(conn, table)

            # Pre-existing row (inserted before the migration runs). Fill every
            # NOT NULL column without a server default generically.
            values = {"id": "'legacy-1'", "storage_backend": "'local'"}
            for name, row in (await _cols(conn, table)).items():
                notnull, default = row[3], row[4]
                if name in values or not notnull or default is not None:
                    continue
                col_type = row[2].upper()
                if col_type.startswith(("INT", "FLOAT", "REAL")):
                    values[name] = "0"
                elif col_type == "DATETIME":
                    values[name] = "'2026-01-01 00:00:00'"
                else:
                    values[name] = "'x'"
            await conn.exec_driver_sql(
                f"INSERT INTO {table} ({', '.join(values)}) "
                f"VALUES ({', '.join(values.values())})"
            )

            await _apply_schema_migrations(conn)
            await _apply_schema_migrations(conn)  # idempotent: second run no-op

            cols = await _cols(conn, table)
            row = (
                await conn.exec_driver_sql(
                    f"SELECT play_count, last_played_at FROM {table} "
                    "WHERE id = 'legacy-1'"
                )
            ).fetchone()
    finally:
        await engine.dispose()

    assert "play_count" in cols
    assert cols["play_count"][2].upper().startswith("INT")
    assert cols["play_count"][3] == 1  # NOT NULL
    assert str(cols["play_count"][4]) == "0"  # DEFAULT 0
    assert "last_played_at" in cols
    assert cols["last_played_at"][2].upper() == "DATETIME"
    assert cols["last_played_at"][3] == 0  # nullable
    assert row == (0, None)


@pytest.mark.anyio
async def test_fresh_create_all_has_play_columns_with_server_default():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            audio_cols = await _cols(conn, "audios")
            video_cols = await _cols(conn, "videos")
    finally:
        await engine.dispose()
    for cols in (audio_cols, video_cols):
        assert cols["play_count"][3] == 1
        assert str(cols["play_count"][4]).strip("'") == "0"
        assert cols["last_played_at"][3] == 0


# --------------------------------------------------------------------------
# to_dict
# --------------------------------------------------------------------------


def test_to_dict_includes_play_fields_defaults():
    audio = Audio(id="a1", title="T", name="T")
    video = Video(id="v1", title="T", name="T")
    for data in (audio.to_dict(), video.to_dict()):
        assert data["play_count"] == 0
        assert data["last_played_at"] is None


def test_to_dict_serializes_last_played_at_iso():
    ts = datetime(2026, 12, 15, 10, 30, 0)
    audio = Audio(id="a1", title="T", name="T", play_count=3, last_played_at=ts)
    video = Video(id="v1", title="T", name="T", play_count=5, last_played_at=ts)
    assert audio.to_dict()["play_count"] == 3
    assert audio.to_dict()["last_played_at"] == ts.isoformat()
    assert video.to_dict()["play_count"] == 5
    assert video.to_dict()["last_played_at"] == ts.isoformat()


# --------------------------------------------------------------------------
# register_play
# --------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "model,repo_cls", [(Audio, AudioRepository), (Video, VideoRepository)]
)
async def test_register_play_increments_and_sets_last_played_at(
    session_factory, model, repo_cls
):
    modified = datetime(2026, 1, 1, 12, 0, 0)
    async with session_factory() as session:
        session.add(model(id="item-1", title="T", name="T", modified_date=modified))
        await session.commit()

    async with session_factory() as session:
        repo = repo_cls(session)
        # Load the row into the identity map first: the returned object must
        # still reflect the SQL-side increment (no stale read).
        loaded = await repo.get_by_id("item-1")
        assert loaded.play_count == 0

        before = datetime.now()
        first = await repo.register_play("item-1")
        assert first is not None
        assert first.play_count == 1
        assert first.last_played_at is not None
        assert first.last_played_at >= before - timedelta(seconds=1)

        second = await repo.register_play("item-1")
        assert second.play_count == 2
        await session.commit()

    async with session_factory() as session:
        persisted = await repo_cls(session).get_by_id("item-1")
        assert persisted.play_count == 2
        assert persisted.last_played_at is not None
        # Playing must not bump modified_date (lists are ordered by it).
        assert persisted.modified_date == modified


@pytest.mark.anyio
@pytest.mark.parametrize("repo_cls", [AudioRepository, VideoRepository])
async def test_register_play_unknown_id_returns_none(session_factory, repo_cls):
    async with session_factory() as session:
        assert await repo_cls(session).register_play("does-not-exist") is None


# --------------------------------------------------------------------------
# get_most_played
# --------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "model,repo_cls", [(Audio, AudioRepository), (Video, VideoRepository)]
)
async def test_get_most_played_orders_filters_and_limits(
    session_factory, model, repo_cls
):
    t0 = datetime(2026, 1, 1, 12, 0, 0)
    async with session_factory() as session:
        session.add_all(
            [
                model(id="never", title="T", name="T"),
                model(
                    id="five",
                    title="T",
                    name="T",
                    play_count=5,
                    last_played_at=t0,
                ),
                model(
                    id="three-old",
                    title="T",
                    name="T",
                    play_count=3,
                    last_played_at=t0,
                ),
                model(
                    id="three-new",
                    title="T",
                    name="T",
                    play_count=3,
                    last_played_at=t0 + timedelta(hours=1),
                ),
                model(
                    id="one",
                    title="T",
                    name="T",
                    play_count=1,
                    last_played_at=t0,
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        repo = repo_cls(session)
        all_played = await repo.get_most_played(limit=20)
        assert [i.id for i in all_played] == ["five", "three-new", "three-old", "one"]

        top2 = await repo.get_most_played(limit=2)
        assert [i.id for i in top2] == ["five", "three-new"]


@pytest.mark.anyio
async def test_get_most_played_audios_include_album_tracks(session_factory):
    async with session_factory() as session:
        session.add(Folder(id="alb", name="Album", kind="album"))
        session.add(
            Audio(id="track", title="T", name="T", folder_id="alb", play_count=2)
        )
        await session.commit()
    async with session_factory() as session:
        items = await AudioRepository(session).get_most_played(limit=10)
        assert [a.id for a in items] == ["track"]
        assert items[0].to_dict()["folder_id"] == "alb"


@pytest.mark.anyio
async def test_get_most_played_videos_eager_load_folder(session_factory):
    async with session_factory() as session:
        session.add(Folder(id="pl", name="Docs", kind="playlist"))
        session.add(Video(id="v", title="T", name="T", folder_id="pl", play_count=1))
        await session.commit()
    async with session_factory() as session:
        items = await VideoRepository(session).get_most_played(limit=10)
        data = items[0].to_dict()
        assert data["folder_name"] == "Docs"
        assert data["folder_kind"] == "playlist"
