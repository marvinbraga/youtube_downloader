"""Re-importing a playlist reuses its album/collection instead of creating one.

Runs against the isolated SQLite database (see ``tests/conftest.py``); only
yt-dlp extraction, registration side effects and the download workers are
patched.
"""

import asyncio
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

import app.db.database as database
from app.db.models import Audio, Folder, Video
from tests.api.library_helpers import seed

PLAYLIST_ID = "PLreuse0001"
PLAYLIST_URL = f"https://www.youtube.com/playlist?list={PLAYLIST_ID}"
IDS = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]


def _playlist_info(ids=IDS, playlist_id=PLAYLIST_ID):
    return {
        "title": "Catechism",
        "webpage_url": PLAYLIST_URL,
        "playlist_id": playlist_id,
        "thumbnail": "https://i.ytimg.com/vi/x/hqdefault.jpg",
        "entries": [
            {
                "id": vid,
                "title": f"Lesson {n}",
                "url": f"https://www.youtube.com/watch?v={vid}",
            }
            for n, vid in enumerate(ids, start=1)
        ],
    }


def _fetch(model, **where):
    async def _go():
        async with database.get_db_context() as session:
            query = select(model)
            for column, value in where.items():
                query = query.where(getattr(model, column) == value)
            return list((await session.scalars(query)).all())

    return asyncio.run(_go())


def _register_as(model):
    """Registration double that inserts a real row, like the managers do."""

    async def _register(url, **_kwargs):
        external_id = url.rsplit("=", 1)[-1]
        item_id = f"new-{external_id}"
        async with database.get_db_context() as session:
            session.add(
                model(
                    id=item_id,
                    title=external_id,
                    name=external_id,
                    external_id=external_id,
                    youtube_id=external_id,
                    download_status="downloading",
                )
            )
        return item_id

    return _register


def _post_audio_playlist(client, info):
    with (
        patch(
            "app.uwtv.main.audio_manager.extract_playlist_info",
            new=AsyncMock(return_value=info),
        ),
        patch(
            "app.uwtv.main.audio_manager.register_audio_for_download",
            new=AsyncMock(side_effect=_register_as(Audio)),
        ),
        patch(
            "app.uwtv.main.download_queue.add_download",
            new=AsyncMock(return_value="task-id"),
        ),
        patch("app.uwtv.main.wait_and_cleanup_album_errors", new=AsyncMock()),
    ):
        return client.post("/audio/playlist", json={"url": PLAYLIST_URL})


def _post_video_playlist(client, info):
    with (
        patch(
            "app.uwtv.main.video_manager.extract_playlist_info",
            new=AsyncMock(return_value=info),
        ),
        patch(
            "app.uwtv.main.video_manager.register_video_for_download",
            new=AsyncMock(side_effect=_register_as(Video)),
        ),
        patch(
            "app.uwtv.main.video_manager.download_video_with_status_async",
            new=AsyncMock(),
        ),
    ):
        return client.post("/video/playlist", json={"url": PLAYLIST_URL})


def _seed_ready_audios(folder_id, ids):
    seed(
        *[
            Audio(
                id=f"old-{vid}",
                title=vid,
                name=vid,
                external_id=vid,
                youtube_id=vid,
                download_status="ready",
                folder_id=folder_id,
            )
            for vid in ids
        ]
    )


def test_audio_reimport_reuses_hand_made_album_and_links_it(client):
    seed(Folder(id="manual-album", name="CATECISMO ROMANO", kind="album"))
    _seed_ready_audios("manual-album", IDS[:2])

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["folder_id"] == "manual-album"
    assert body["skipped_items"] == 2
    assert body["queued_items"] == 1
    assert len(_fetch(Folder)) == 1
    new_audio = _fetch(Audio, external_id=IDS[2])[0]
    assert new_audio.folder_id == "manual-album"
    assert new_audio.track_number == 3
    album = _fetch(Folder, id="manual-album")[0]
    assert album.name == "CATECISMO ROMANO"
    assert album.external_playlist_id == PLAYLIST_ID
    assert album.source_url == PLAYLIST_URL


def test_audio_reimport_reuses_album_linked_by_playlist_id(client):
    seed(
        Folder(
            id="linked-album",
            name="Old title",
            kind="album",
            external_playlist_id=PLAYLIST_ID,
        )
    )

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    assert resp.json()["folder_id"] == "linked-album"
    assert len(_fetch(Folder)) == 1
    assert {a.folder_id for a in _fetch(Audio)} == {"linked-album"}


def test_audio_import_twice_creates_a_single_album(client):
    first = _post_audio_playlist(client, _playlist_info(ids=IDS[:2]))
    second = _post_audio_playlist(client, _playlist_info())

    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["folder_id"] == first.json()["folder_id"]
    assert second.json()["skipped_items"] == 2
    assert len(_fetch(Folder)) == 1


def test_audio_import_ignores_non_album_folder_of_existing_items(client):
    seed(Folder(id="plain-folder", name="Misc", kind="folder"))
    _seed_ready_audios("plain-folder", IDS[:2])

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    folder_id = resp.json()["folder_id"]
    assert folder_id != "plain-folder"
    assert _fetch(Folder, id=folder_id)[0].kind == "album"
    # Already-filed tracks stay where they are.
    assert {a.folder_id for a in _fetch(Audio, folder_id="plain-folder")} == {
        "plain-folder"
    }
    assert len(_fetch(Audio, folder_id="plain-folder")) == 2


def test_audio_import_does_not_reuse_album_of_another_playlist_id(client):
    seed(
        Folder(
            id="other-album",
            name="Other",
            kind="album",
            external_playlist_id="PLother",
        )
    )

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    assert resp.json()["folder_id"] != "other-album"
    other = _fetch(Folder, id="other-album")[0]
    assert other.external_playlist_id == "PLother"


def test_audio_import_skips_album_of_existing_items_linked_to_other_playlist(
    client,
):
    seed(
        Folder(
            id="mixed-album",
            name="Mixed",
            kind="album",
            external_playlist_id="PLother",
        )
    )
    _seed_ready_audios("mixed-album", IDS[:1])

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    assert resp.json()["folder_id"] != "mixed-album"
    assert _fetch(Folder, id="mixed-album")[0].external_playlist_id == "PLother"
    assert _fetch(Audio, external_id=IDS[0])[0].folder_id == "mixed-album"


def test_video_reimport_reuses_collection(client):
    first = _post_video_playlist(client, _playlist_info(ids=IDS[:2]))
    second = _post_video_playlist(client, _playlist_info())

    assert first.status_code == 200 and second.status_code == 200, second.text
    folder_id = first.json()["folder_id"]
    assert second.json()["folder_id"] == folder_id
    assert second.json()["skipped_items"] == 2
    folders = _fetch(Folder)
    assert len(folders) == 1 and folders[0].kind == "playlist"
    assert _fetch(Video, external_id=IDS[2])[0].folder_id == folder_id


def test_video_import_does_not_reuse_audio_album(client):
    seed(
        Folder(
            id="audio-album",
            name="Album",
            kind="album",
            external_playlist_id=PLAYLIST_ID,
        )
    )

    resp = _post_video_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    assert resp.json()["folder_id"] != "audio-album"


def test_audio_import_does_not_take_over_large_album_sharing_few_tracks(client):
    seed(Folder(id="favorites", name="Favoritas", kind="album"))
    _seed_ready_audios("favorites", IDS[:1])
    seed(
        *[
            Audio(
                id=f"fav-{n}",
                title=f"Fav {n}",
                name=f"Fav {n}",
                external_id=f"fav{n:08d}",
                download_status="ready",
                folder_id="favorites",
            )
            for n in range(5)
        ]
    )

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    assert resp.json()["folder_id"] != "favorites"
    favorites = _fetch(Folder, id="favorites")[0]
    assert favorites.external_playlist_id is None


def test_audio_import_needs_majority_of_known_tracks_in_album(client):
    seed(
        Folder(id="album-a", name="A", kind="album"),
        Folder(id="album-b", name="B", kind="album"),
    )
    _seed_ready_audios("album-a", IDS[:1])
    _seed_ready_audios("album-b", IDS[1:2])

    resp = _post_audio_playlist(client, _playlist_info())

    assert resp.status_code == 200, resp.text
    assert resp.json()["folder_id"] not in ("album-a", "album-b")
