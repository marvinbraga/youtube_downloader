"""GET /audio/stream/{audio_id}: required token (query or Bearer) + HTTP Range."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.uwtv.main as main
from app.db.database import get_db_context
from app.db.models import Audio
from app.db.repositories import AudioRepository
from app.services.securities import create_access_token
from tests.conftest import STREAM_TEST_CLIENT_ID

AUDIO_ID = "aud-stream-1"
PAYLOAD = b"0123456789abcdefghij"  # 20 bytes


def _seed_audio(**overrides) -> None:
    fields = dict(
        id=AUDIO_ID,
        title="Track",
        name="Track.m4a",
        source="youtube",
        external_id=AUDIO_ID,
        youtube_id=AUDIO_ID,
        path=f"audio/{AUDIO_ID}/Track.m4a",
        download_status="ready",
        storage_backend="local",
    )
    fields.update(overrides)

    async def _create() -> None:
        async with get_db_context() as session:
            await AudioRepository(session).create(Audio(**fields))

    asyncio.run(_create())


@pytest.fixture
def local_audio(raw_client, tmp_path, monkeypatch):
    audio_dir = tmp_path / "audio"
    target = audio_dir / AUDIO_ID / "Track.m4a"
    target.parent.mkdir(parents=True)
    target.write_bytes(PAYLOAD)
    monkeypatch.setattr(main, "AUDIO_DIR", audio_dir)
    _seed_audio()
    return raw_client


def test_missing_token_returns_401(local_audio):
    resp = local_audio.get(f"/audio/stream/{AUDIO_ID}")
    assert resp.status_code == 401


def test_invalid_token_returns_403(local_audio):
    resp = local_audio.get(f"/audio/stream/{AUDIO_ID}?token=not-a-jwt")
    assert resp.status_code == 403


def test_token_for_unknown_client_returns_403(local_audio):
    token = create_access_token({"sub": "client-that-does-not-exist"})
    resp = local_audio.get(f"/audio/stream/{AUDIO_ID}?token={token}")
    assert resp.status_code == 403


def test_expired_token_returns_403(local_audio, stream_token):
    # stream_token registers STREAM_TEST_CLIENT_ID, so only expiry is wrong.
    expired = create_access_token(
        {"sub": STREAM_TEST_CLIENT_ID}, expires_delta=timedelta(seconds=-60)
    )
    resp = local_audio.get(f"/audio/stream/{AUDIO_ID}?token={expired}")
    assert resp.status_code == 403


def test_valid_query_token_serves_full_file(local_audio, stream_token):
    resp = local_audio.get(f"/audio/stream/{AUDIO_ID}?token={stream_token}")
    assert resp.status_code == 200
    assert resp.content == PAYLOAD
    assert resp.headers["content-type"] == "audio/mp4"
    assert resp.headers["accept-ranges"] == "bytes"


def test_valid_query_token_with_range_returns_206(local_audio, stream_token):
    resp = local_audio.get(
        f"/audio/stream/{AUDIO_ID}?token={stream_token}",
        headers={"Range": "bytes=0-3"},
    )
    assert resp.status_code == 206
    assert resp.headers["content-range"] == f"bytes 0-3/{len(PAYLOAD)}"
    assert resp.content == PAYLOAD[:4]


def test_bearer_header_token_also_accepted(local_audio, stream_token):
    resp = local_audio.get(
        f"/audio/stream/{AUDIO_ID}",
        headers={"Authorization": f"Bearer {stream_token}", "Range": "bytes=10-"},
    )
    assert resp.status_code == 206
    assert resp.content == PAYLOAD[10:]


def test_s3_backend_still_redirects(raw_client, stream_token, monkeypatch):
    _seed_audio(storage_backend="s3", s3_key="prefix/audio/x.m4a", path="")
    storage = MagicMock()
    storage.get_url = AsyncMock(return_value="https://bucket.example/x.m4a?sig=1")
    monkeypatch.setattr(main, "get_storage", lambda: storage)

    resp = raw_client.get(
        f"/audio/stream/{AUDIO_ID}?token={stream_token}", follow_redirects=False
    )

    assert resp.status_code == 302
    assert resp.headers["location"] == "https://bucket.example/x.m4a?sig=1"
