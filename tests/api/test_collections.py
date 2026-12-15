"""Manual video collections (folders with kind=playlist).

Runs end to end against the per-test temp SQLite DB (``isolated_database``).
A collection keeps its episodes numbered 1..n by ``track_number``.
"""

import asyncio

import app.db.database as database
from app.db.models import Folder, Video
from tests.api.library_helpers import seed


def _video_state(video_id: str) -> tuple:
    async def _go():
        async with database.get_db_context() as session:
            video = await session.get(Video, video_id)
            return video.folder_id, video.track_number

    return asyncio.run(_go())


def _episodes(client, folder_id: str) -> list:
    resp = client.get(f"/folders/{folder_id}")
    assert resp.status_code == 200, resp.text
    return [(v["id"], v["track_number"]) for v in resp.json()["videos"]]


def _seed_collection_with_two_episodes():
    seed(
        Folder(id="col", name="Coleção", kind="playlist"),
        Folder(id="pasta", name="Pasta comum", kind="folder"),
        Video(id="e1", title="Ep 1", name="e1", folder_id="col", track_number=1),
        Video(id="e2", title="Ep 2", name="e2", folder_id="col", track_number=2),
        Video(id="solto", title="Avulso", name="solto"),
    )


def _move(client, video_id: str, folder_id):
    return client.put(f"/video/{video_id}/folder", json={"folder_id": folder_id})


# --------------------------------------------------------------------------
# Creating a collection
# --------------------------------------------------------------------------


def test_create_empty_collection(client):
    resp = client.post(
        "/folders", json={"name": "Minha série", "kind": "playlist", "description": "d"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "playlist"
    assert body["name"] == "Minha série"
    assert body["source_url"] is None

    flat = client.get("/folders", params={"tree": "false"}).json()
    assert [(f["name"], f["kind"]) for f in flat] == [("Minha série", "playlist")]
    assert client.get(f"/folders/{body['id']}").json()["videos"] == []


def test_create_folder_defaults_to_plain_folder(client):
    resp = client.post("/folders", json={"name": "Pasta"})
    assert resp.status_code == 200
    assert resp.json()["kind"] == "folder"


def test_create_folder_rejects_album_kind(client):
    resp = client.post("/folders", json={"name": "X", "kind": "album"})
    assert resp.status_code == 422


# --------------------------------------------------------------------------
# Episode order when moving videos
# --------------------------------------------------------------------------


def test_adding_video_to_collection_appends_last_episode(client):
    _seed_collection_with_two_episodes()
    assert _move(client, "solto", "col").status_code == 200
    assert _episodes(client, "col") == [("e1", 1), ("e2", 2), ("solto", 3)]


def test_adding_video_to_empty_collection_is_episode_one(client):
    seed(
        Folder(id="vazia", name="Vazia", kind="playlist"),
        Video(id="solto", title="Avulso", name="solto"),
    )
    assert _move(client, "solto", "vazia").status_code == 200
    assert _episodes(client, "vazia") == [("solto", 1)]


def test_removing_episode_renumbers_the_rest(client):
    _seed_collection_with_two_episodes()
    seed(Video(id="e3", title="Ep 3", name="e3", folder_id="col", track_number=3))

    assert _move(client, "e1", None).status_code == 200

    assert _episodes(client, "col") == [("e2", 1), ("e3", 2)]
    assert _video_state("e1") == (None, None)


def test_moving_between_collections_keeps_both_ordered(client):
    _seed_collection_with_two_episodes()
    seed(
        Folder(id="col2", name="Outra", kind="playlist"),
        Video(id="x1", title="X1", name="x1", folder_id="col2", track_number=1),
    )

    assert _move(client, "e1", "col2").status_code == 200

    assert _episodes(client, "col") == [("e2", 1)]
    assert _episodes(client, "col2") == [("x1", 1), ("e1", 2)]


def test_moving_to_plain_folder_clears_track_number(client):
    _seed_collection_with_two_episodes()
    assert _move(client, "e2", "pasta").status_code == 200
    assert _video_state("e2") == ("pasta", None)
    assert _episodes(client, "col") == [("e1", 1)]


def test_moving_to_same_collection_is_a_no_op(client):
    _seed_collection_with_two_episodes()
    assert _move(client, "e1", "col").status_code == 200
    assert _episodes(client, "col") == [("e1", 1), ("e2", 2)]


def test_moving_to_missing_folder_returns_404(client):
    _seed_collection_with_two_episodes()
    assert _move(client, "solto", "nao-existe").status_code == 404
    assert _video_state("solto") == (None, None)


# --------------------------------------------------------------------------
# Rename / delete
# --------------------------------------------------------------------------


def test_rename_collection_keeps_kind(client):
    seed(Folder(id="col", name="Antigo", kind="playlist"))
    resp = client.put("/folders/col", json={"name": "Novo"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "Novo"
    assert resp.json()["kind"] == "playlist"


def test_force_delete_collection_keeps_videos_unnumbered(client):
    _seed_collection_with_two_episodes()
    resp = client.delete("/folders/col", params={"force": "true"})
    assert resp.status_code == 200, resp.text
    assert _video_state("e1") == (None, None)
    assert _video_state("e2") == (None, None)
    assert client.get("/folders/col").status_code == 404


# --------------------------------------------------------------------------
# Static /folders routes are reachable (registered before /folders/{id})
# --------------------------------------------------------------------------


def test_bulk_move_route_is_reachable_and_orders_episodes(client):
    _seed_collection_with_two_episodes()
    seed(Video(id="solto2", title="Avulso 2", name="solto2"))
    resp = client.put(
        "/folders/bulk-move",
        json={"video_ids": ["solto", "solto2"], "folder_id": "col"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["moved_videos"] == 2
    assert _episodes(client, "col") == [
        ("e1", 1),
        ("e2", 2),
        ("solto", 3),
        ("solto2", 4),
    ]


def test_root_items_route_is_reachable(client):
    _seed_collection_with_two_episodes()
    resp = client.get("/folders/root/items")
    assert resp.status_code == 200, resp.text
    assert [v["id"] for v in resp.json()["videos"]] == ["solto"]
