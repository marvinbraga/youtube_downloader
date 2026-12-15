"""Endpoint contract for play tracking and most-played stats.

Runs against the per-test temp SQLite DB from ``tests/conftest.py``
(``isolated_database``) — no repository mocks, so route resolution, the
id/youtube_id fallback and SQL increments are exercised end to end.

Contract:
- ``POST /audio/{audio_id}/played`` -> ``{"id", "play_count", "last_played_at"}``
- ``POST /video/{video_id}/played`` -> same; ``video_id`` may be ``id`` or
  ``youtube_id``; ``id`` in the response is always the DB row id.
- ``GET /stats/most-played?limit=20`` (1..100) ->
  ``{"audios": [audio.to_dict()], "videos": [video.to_dict()]}``
"""

import asyncio
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

import app.db.database as database
from app.db.models import Audio, Folder, Video
from app.uwtv.main import app


def _seed(*objs) -> None:
    async def _go():
        async with database.get_db_context() as session:
            session.add_all(list(objs))

    asyncio.run(_go())


def _get(model, item_id):
    async def _go():
        async with database.get_db_context() as session:
            return await session.get(model, item_id)

    return asyncio.run(_go())


# --------------------------------------------------------------------------
# POST /audio/{audio_id}/played
# --------------------------------------------------------------------------


def test_audio_played_increments_and_returns_contract(client):
    _seed(Audio(id="aud-1", title="Song", name="Song"))

    first = client.post("/audio/aud-1/played")
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"id", "play_count", "last_played_at"}
    assert body["id"] == "aud-1"
    assert body["play_count"] == 1
    assert isinstance(body["last_played_at"], str)
    datetime.fromisoformat(body["last_played_at"])

    second = client.post("/audio/aud-1/played")
    assert second.json()["play_count"] == 2
    assert _get(Audio, "aud-1").play_count == 2


def test_audio_played_unknown_returns_404(client):
    resp = client.post("/audio/missing/played")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Áudio não encontrado: missing"


# --------------------------------------------------------------------------
# POST /video/{video_id}/played
# --------------------------------------------------------------------------


def test_video_played_by_id(client):
    _seed(Video(id="vid-uuid-1", title="V", name="V", youtube_id="ytAAAAAAAAA"))

    resp = client.post("/video/vid-uuid-1/played")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"id", "play_count", "last_played_at"}
    assert body["id"] == "vid-uuid-1"
    assert body["play_count"] == 1
    assert body["last_played_at"] is not None


def test_video_played_falls_back_to_youtube_id_and_hits_resolved_row(client):
    _seed(Video(id="vid-uuid-2", title="V", name="V", youtube_id="ytBBBBBBBBB"))

    resp = client.post("/video/ytBBBBBBBBB/played")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == "vid-uuid-2"
    assert body["play_count"] == 1

    client.post("/video/vid-uuid-2/played")
    assert _get(Video, "vid-uuid-2").play_count == 2


def test_video_played_unknown_returns_404(client):
    resp = client.post("/video/nope/played")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Vídeo não encontrado: nope"


# --------------------------------------------------------------------------
# GET /stats/most-played
# --------------------------------------------------------------------------


def _seed_stats_fixture() -> None:
    t0 = datetime(2026, 1, 1, 12, 0, 0)
    _seed(
        Folder(id="alb-1", name="Album", kind="album"),
        Folder(id="pl-1", name="Docs", kind="playlist"),
        Audio(id="a-never", title="T", name="T"),
        Audio(id="a-top", title="T", name="T", play_count=9, last_played_at=t0),
        Audio(
            id="a-album-track",
            title="T",
            name="T",
            folder_id="alb-1",
            play_count=4,
            last_played_at=t0,
        ),
        Video(id="v-never", title="T", name="T"),
        Video(
            id="v-old",
            title="T",
            name="T",
            folder_id="pl-1",
            play_count=2,
            last_played_at=t0,
        ),
        Video(
            id="v-new",
            title="T",
            name="T",
            play_count=2,
            last_played_at=t0 + timedelta(hours=1),
        ),
    )


def test_most_played_returns_ordered_played_items_only(client):
    _seed_stats_fixture()

    resp = client.get("/stats/most-played")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"audios", "videos"}
    assert [a["id"] for a in body["audios"]] == ["a-top", "a-album-track"]
    assert [v["id"] for v in body["videos"]] == ["v-new", "v-old"]
    # Full to_dict() shape, including album tracks and eager-loaded folder.
    assert body["audios"][1]["folder_id"] == "alb-1"
    assert body["audios"][0]["play_count"] == 9
    assert body["videos"][1]["folder_name"] == "Docs"
    assert body["videos"][0]["last_played_at"] is not None


def test_most_played_respects_limit(client):
    _seed_stats_fixture()
    body = client.get("/stats/most-played", params={"limit": 1}).json()
    assert [a["id"] for a in body["audios"]] == ["a-top"]
    assert [v["id"] for v in body["videos"]] == ["v-new"]


def test_most_played_empty(client):
    body = client.get("/stats/most-played").json()
    assert body == {"audios": [], "videos": []}


def test_most_played_limit_validation(client):
    assert client.get("/stats/most-played", params={"limit": 0}).status_code == 422
    assert client.get("/stats/most-played", params={"limit": 101}).status_code == 422
    assert client.get("/stats/most-played", params={"limit": 100}).status_code == 200


# --------------------------------------------------------------------------
# Existing listings expose the new fields
# --------------------------------------------------------------------------


def test_listings_include_play_fields(client):
    _seed_stats_fixture()
    client.post("/audio/a-album-track/played")

    audios = client.get("/audio/list").json()["audio_files"]
    assert audios and all("play_count" in a and "last_played_at" in a for a in audios)
    by_id = {a["id"]: a for a in audios}
    assert by_id["a-never"]["play_count"] == 0
    assert by_id["a-never"]["last_played_at"] is None
    assert by_id["a-album-track"]["play_count"] == 5

    videos = client.get("/video/list-downloads").json()["videos"]
    assert videos and all("play_count" in v and "last_played_at" in v for v in videos)

    tracks = client.get("/albums/alb-1").json()["tracks"]
    assert [t["id"] for t in tracks] == ["a-album-track"]
    assert tracks[0]["play_count"] == 5
    assert tracks[0]["last_played_at"] is not None


def test_play_endpoints_require_authentication():
    with TestClient(app) as c:
        assert c.post("/audio/x/played").status_code in (401, 403)
        assert c.post("/video/x/played").status_code in (401, 403)
        assert c.get("/stats/most-played").status_code in (401, 403)
