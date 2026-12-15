"""GET /video/stream/{video_id}: auth (Bearer header OR ?token=), HTTP Range,
lookup by ``youtube_id || id``, S3 redirect, and the unloaded-folder regression."""

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.uwtv.main as main
from app.db.database import get_db_context
from app.db.models import Base, Folder, Video
from app.db.repositories import VideoRepository

YOUTUBE_ID = "GFvTSkCXEVg"
FOLDER_ID = "folder-docs-1"
REL_PATH = f"video/{YOUTUBE_ID}.mp4"
PAYLOAD = bytes(range(256)) * 4  # 1024 bytes


def _video(**overrides) -> Video:
    fields = dict(
        id="vid-row-1",
        title="Ep.3",
        name="Ep.3",
        youtube_id=YOUTUBE_ID,
        external_id=YOUTUBE_ID,
        download_status="ready",
        storage_backend="local",
        path=REL_PATH,
        created_date=datetime(2026, 1, 1),
        modified_date=datetime(2026, 1, 1),
    )
    fields.update(overrides)
    return Video(**fields)


def _seed(video: Video) -> None:
    async def _create() -> None:
        async with get_db_context() as session:
            await VideoRepository(session).create(video)

    asyncio.run(_create())


@pytest.fixture
def downloads_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DOWNLOADS_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def local_video(raw_client, downloads_dir):
    target = downloads_dir / REL_PATH
    target.parent.mkdir(parents=True)
    target.write_bytes(PAYLOAD)
    _seed(_video())
    return raw_client


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------


def test_missing_token_returns_401(local_video):
    resp = local_video.get(f"/video/stream/{YOUTUBE_ID}")
    assert resp.status_code == 401


def test_invalid_query_token_returns_403(local_video):
    resp = local_video.get(f"/video/stream/{YOUTUBE_ID}?token=garbage")
    assert resp.status_code == 403


def test_invalid_header_token_returns_403(local_video):
    resp = local_video.get(f"/video/stream/{YOUTUBE_ID}", headers=_bearer("garbage"))
    assert resp.status_code == 403


def test_header_token_takes_precedence_over_query(local_video, stream_token):
    resp = local_video.get(
        f"/video/stream/{YOUTUBE_ID}?token={stream_token}", headers=_bearer("bad")
    )
    assert resp.status_code == 403


def test_query_token_serves_full_file(local_video, stream_token):
    resp = local_video.get(f"/video/stream/{YOUTUBE_ID}?token={stream_token}")
    assert resp.status_code == 200
    assert resp.content == PAYLOAD
    assert resp.headers["content-type"] == "video/mp4"
    assert resp.headers["accept-ranges"] == "bytes"
    assert resp.headers["content-length"] == str(len(PAYLOAD))
    assert not resp.headers.get("content-disposition", "").startswith("attachment")


def test_header_token_serves_full_file(local_video, stream_token):
    resp = local_video.get(f"/video/stream/{YOUTUBE_ID}", headers=_bearer(stream_token))
    assert resp.status_code == 200
    assert resp.content == PAYLOAD


# --------------------------------------------------------------------------
# HTTP Range
# --------------------------------------------------------------------------


def test_range_request_returns_206_with_content_range(local_video, stream_token):
    resp = local_video.get(
        f"/video/stream/{YOUTUBE_ID}?token={stream_token}",
        headers={"Range": "bytes=100-199"},
    )
    assert resp.status_code == 206
    assert resp.headers["content-range"] == f"bytes 100-199/{len(PAYLOAD)}"
    assert resp.headers["content-length"] == "100"
    assert resp.content == PAYLOAD[100:200]


def test_open_ended_range_with_header_token(local_video, stream_token):
    resp = local_video.get(
        f"/video/stream/{YOUTUBE_ID}",
        headers={**_bearer(stream_token), "Range": "bytes=1000-"},
    )
    assert resp.status_code == 206
    assert resp.headers["content-range"] == f"bytes 1000-1023/{len(PAYLOAD)}"
    assert resp.content == PAYLOAD[1000:]


def test_unsatisfiable_range_returns_416(local_video, stream_token):
    resp = local_video.get(
        f"/video/stream/{YOUTUBE_ID}?token={stream_token}",
        headers={"Range": "bytes=5000-6000"},
    )
    assert resp.status_code == 416


# --------------------------------------------------------------------------
# Lookup, media type, S3, readiness
# --------------------------------------------------------------------------


def test_lookup_falls_back_to_row_id(raw_client, downloads_dir, stream_token):
    rel = "video/other/clip.webm"
    target = downloads_dir / rel
    target.parent.mkdir(parents=True)
    target.write_bytes(b"webm-bytes")
    _seed(_video(id="row-only-id", youtube_id="yt-x", external_id="yt-x", path=rel))

    resp = raw_client.get(f"/video/stream/row-only-id?token={stream_token}")

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "video/webm"
    assert resp.content == b"webm-bytes"


def test_s3_backend_redirects_to_presigned_url(
    raw_client, downloads_dir, stream_token, monkeypatch
):
    _seed(_video(storage_backend="s3", s3_key="prefix/video/x.mp4", path=""))
    storage = MagicMock()
    storage.get_url = AsyncMock(return_value="https://bucket.example/x.mp4?sig=1")
    monkeypatch.setattr(main, "get_storage", lambda: storage)

    resp = raw_client.get(
        f"/video/stream/{YOUTUBE_ID}?token={stream_token}", follow_redirects=False
    )

    assert resp.status_code == 302
    assert resp.headers["location"] == "https://bucket.example/x.mp4?sig=1"


def test_not_ready_video_returns_400(raw_client, downloads_dir, stream_token):
    _seed(_video(download_status="downloading"))
    resp = raw_client.get(f"/video/stream/{YOUTUBE_ID}?token={stream_token}")
    assert resp.status_code == 400


# --------------------------------------------------------------------------
# Regression: Video.folder not eager-loaded must not 500
# --------------------------------------------------------------------------


def test_stream_downloaded_video_does_not_500_when_folder_unloaded(
    raw_client, tmp_path, stream_token
):
    """Reproduce stream_downloaded_video → get_by_external_id → to_dict()."""

    video_file = tmp_path / REL_PATH
    video_file.parent.mkdir(parents=True)
    video_file.write_bytes(b"fake-mp4")

    async def get_video_by_youtube_id(external_id: str):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        session_factory = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with session_factory() as session:
                session.add(
                    Folder(
                        id=FOLDER_ID,
                        name="Documentários Importantes",
                        kind="playlist",
                        cover_url="https://i.ytimg.com/vi/GFvTSkCXEVg/hqdefault.jpg",
                    )
                )
                session.add(_video(id="vid-ep3", folder_id=FOLDER_ID))
                await session.commit()
            async with session_factory() as session:
                video = await VideoRepository(session).get_by_external_id(external_id)
                assert video is not None
                return video.to_dict()
        finally:
            await engine.dispose()

    with (
        patch(
            "app.uwtv.main.video_manager.get_video_by_youtube_id",
            new=get_video_by_youtube_id,
        ),
        patch("app.uwtv.main.DOWNLOADS_DIR", tmp_path),
    ):
        resp = raw_client.get(f"/video/stream/{YOUTUBE_ID}?token={stream_token}")

    assert resp.status_code != 500, resp.text
    assert "MissingGreenlet" not in (resp.text or "")
    assert resp.status_code == 200
    assert resp.content == b"fake-mp4"
