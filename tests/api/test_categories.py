"""Contract for /categories (CRUD, assignments, by-folder aggregation).

Runs end to end against the per-test temp SQLite DB (``isolated_database``).
Association rows are asserted at table level where the API would hide orphans.
"""

import asyncio

import pytest

import app.services.managers as managers
import app.uwtv.main as main
from app.db.models import Audio, Folder, MediaCategory, Video
from app.services.album_cleanup import cleanup_album_error_tracks
from tests.api.library_helpers import (
    add_item,
    assign,
    count_links,
    create_category,
    create_trail,
    seed,
)


@pytest.fixture
def media_dirs(tmp_path, monkeypatch):
    """Keep manager deletes (rmtree of ``download_dir / id``) off real dirs."""
    monkeypatch.setattr(main.audio_manager, "download_dir", tmp_path / "audio")
    monkeypatch.setattr(main.video_manager, "download_dir", tmp_path / "video")
    monkeypatch.setattr(managers, "AUDIO_DIR", tmp_path / "audio")
    return tmp_path


# --------------------------------------------------------------------------
# CRUD
# --------------------------------------------------------------------------


def test_create_category_returns_contract(client):
    resp = client.post("/categories", json={"name": "  Música  ", "color": "#AABBCC"})
    assert resp.status_code == 201
    body = resp.json()
    assert set(body) == {
        "id",
        "name",
        "color",
        "created_date",
        "audio_count",
        "video_count",
    }
    assert body["name"] == "Música"
    assert body["color"] == "#AABBCC"
    assert body["audio_count"] == 0 and body["video_count"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 61},
        {"name": "ok", "color": "red"},
        {},
    ],
)
def test_create_category_validation_422(client, payload):
    assert client.post("/categories", json=payload).status_code == 422


def test_create_category_duplicate_name_case_insensitive_409(client):
    create_category(client, "Estudos")
    assert client.post("/categories", json={"name": " estudos "}).status_code == 409
    # Non-ASCII case folding (SQLite lower() is ASCII-only).
    create_category(client, "Ética")
    assert client.post("/categories", json={"name": "ÉTICA"}).status_code == 409


def test_list_categories_sorted_by_name_with_counts(client):
    seed(Audio(id="a1", title="A", name="A"), Video(id="v1", title="V", name="V"))
    zeta = create_category(client, "zeta")
    alpha = create_category(client, "Alpha")
    create_category(client, "beta")
    assign(client, "audio", "a1", [zeta["id"], alpha["id"]])
    assign(client, "video", "v1", [zeta["id"]])

    resp = client.get("/categories")
    assert resp.status_code == 200
    body = resp.json()
    assert [c["name"] for c in body] == ["Alpha", "beta", "zeta"]
    by_name = {c["name"]: c for c in body}
    assert (by_name["zeta"]["audio_count"], by_name["zeta"]["video_count"]) == (1, 1)
    assert (by_name["Alpha"]["audio_count"], by_name["Alpha"]["video_count"]) == (1, 0)


def test_counts_exclude_orphan_rows(client):
    cat = create_category(client, "Orfã")
    seed(MediaCategory(category_id=cat["id"], media_type="audio", media_id="ghost"))
    body = client.get("/categories").json()
    assert body[0]["audio_count"] == 0


def test_update_category(client):
    cat = create_category(client, "Old", "#000000")
    create_category(client, "Other")

    resp = client.put(f"/categories/{cat['id']}", json={"name": "New"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "New"
    assert resp.json()["color"] == "#000000"

    # Renaming to itself with another case is not a conflict.
    assert (
        client.put(f"/categories/{cat['id']}", json={"name": "NEW"}).status_code == 200
    )
    # Clashing with another category is.
    assert (
        client.put(f"/categories/{cat['id']}", json={"name": "other"}).status_code
        == 409
    )
    # Explicit null clears the color.
    resp = client.put(f"/categories/{cat['id']}", json={"color": None})
    assert resp.json()["color"] is None
    assert client.put("/categories/missing", json={"name": "x"}).status_code == 404


def test_delete_category_removes_assignments(client):
    seed(Audio(id="a1", title="A", name="A"))
    cat = create_category(client, "Del")
    assign(client, "audio", "a1", [cat["id"]])

    resp = client.delete(f"/categories/{cat['id']}")
    assert resp.status_code == 200
    assert resp.json()["id"] == cat["id"]
    assert "message" in resp.json()
    assert count_links("audio", "a1") == (0, 0)
    assert client.get("/categories").json() == []
    assert client.delete(f"/categories/{cat['id']}").status_code == 404


# --------------------------------------------------------------------------
# Assignments
# --------------------------------------------------------------------------


def test_assign_replaces_and_dedupes(client):
    seed(Audio(id="a1", title="A", name="A"))
    c1 = create_category(client, "One")
    c2 = create_category(client, "Two")

    resp = assign(client, "audio", "a1", [c1["id"], c2["id"], c1["id"]])
    assert resp.status_code == 200
    assert resp.json() == {
        "media_type": "audio",
        "media_id": "a1",
        "category_ids": [c1["id"], c2["id"]],
    }
    assert count_links("audio", "a1")[0] == 2

    resp = assign(client, "audio", "a1", [c2["id"]])
    assert resp.json()["category_ids"] == [c2["id"]]
    assert client.get("/categories/assignments").json() == {
        "audio": {"a1": [c2["id"]]},
        "video": {},
    }

    assert assign(client, "audio", "a1", []).status_code == 200
    assert count_links("audio", "a1")[0] == 0


def test_assign_errors(client):
    seed(Audio(id="a1", title="A", name="A"))
    cat = create_category(client, "Cat")

    assert assign(client, "podcast", "a1", [cat["id"]]).status_code == 400
    assert assign(client, "audio", "missing", [cat["id"]]).status_code == 404
    # Video with the audio's id does not exist: keyed by (media_type, id).
    assert assign(client, "video", "a1", [cat["id"]]).status_code == 404

    resp = assign(client, "audio", "a1", [cat["id"], "nope-1", "nope-2"])
    assert resp.status_code == 400
    assert "nope-1" in resp.json()["detail"] and "nope-2" in resp.json()["detail"]
    assert count_links("audio", "a1")[0] == 0


def test_assignments_keyed_by_media_type_and_exclude_orphans(client):
    # Same id for an audio and a video must not collide.
    seed(Audio(id="same", title="A", name="A"), Video(id="same", title="V", name="V"))
    c1 = create_category(client, "C1")
    c2 = create_category(client, "C2")
    assign(client, "audio", "same", [c1["id"]])
    assign(client, "video", "same", [c2["id"]])
    seed(
        MediaCategory(category_id=c1["id"], media_type="audio", media_id="ghost"),
        MediaCategory(category_id=c1["id"], media_type="video", media_id="ghost"),
    )

    body = client.get("/categories/assignments").json()
    assert body == {"audio": {"same": [c1["id"]]}, "video": {"same": [c2["id"]]}}


# --------------------------------------------------------------------------
# By folder
# --------------------------------------------------------------------------


def test_categories_by_folder_aggregates(client):
    seed(
        Folder(id="f-folder", name="Pasta", kind="folder"),
        Folder(id="f-album", name="Álbum", kind="album"),
        Folder(id="f-empty", name="Sem categorias", kind="playlist"),
    )
    seed(
        Audio(id="a1", title="A1", name="A1", folder_id="f-folder"),
        Audio(id="a2", title="A2", name="A2", folder_id="f-folder"),
        Video(id="v1", title="V1", name="V1", folder_id="f-folder"),
        Audio(id="a3", title="A3", name="A3", folder_id="f-album"),
        Audio(id="a4", title="A4", name="A4", folder_id="f-empty"),
        Audio(id="a5", title="A5", name="A5"),  # root: no folder
    )
    music = create_category(client, "Música", "#111111")
    study = create_category(client, "Estudo")
    assign(client, "audio", "a1", [music["id"], study["id"]])
    assign(client, "audio", "a2", [music["id"]])
    assign(client, "video", "v1", [study["id"], music["id"]])
    assign(client, "audio", "a3", [study["id"]])
    assign(client, "audio", "a5", [music["id"]])

    resp = client.get("/categories/by-folder")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"f-folder", "f-album"}
    assert body["f-folder"] == [
        {"id": music["id"], "name": "Música", "color": "#111111", "count": 3},
        {"id": study["id"], "name": "Estudo", "color": None, "count": 2},
    ]
    assert body["f-album"] == [
        {"id": study["id"], "name": "Estudo", "color": None, "count": 1}
    ]


def test_categories_by_folder_ties_sorted_by_name(client):
    seed(Folder(id="f", name="F"))
    seed(Audio(id="a1", title="A", name="A", folder_id="f"))
    b = create_category(client, "beta")
    a = create_category(client, "Alpha")
    assign(client, "audio", "a1", [b["id"], a["id"]])
    assert [e["name"] for e in client.get("/categories/by-folder").json()["f"]] == [
        "Alpha",
        "beta",
    ]


# --------------------------------------------------------------------------
# Media deletion cleans up association rows
# --------------------------------------------------------------------------


def _tag_and_trail(client, media_type: str, media_id: str) -> str:
    cat = create_category(client, f"cat-{media_type}-{media_id}")
    assert assign(client, media_type, media_id, [cat["id"]]).status_code == 200
    trail = create_trail(client, f"trail-{media_type}-{media_id}")
    assert add_item(client, trail["id"], media_type, media_id).status_code == 201
    resp = add_item(client, trail["id"], media_type, media_id, mode="transcription")
    assert resp.status_code == 201
    assert count_links(media_type, media_id) == (1, 2)
    return trail["id"]


def test_delete_audio_endpoint_removes_links(client, media_dirs):
    seed(
        Audio(id="del-a", title="A", name="A"),
        Audio(id="keep-a", title="K", name="K"),
    )
    trail_id = _tag_and_trail(client, "audio", "del-a")
    assert add_item(client, trail_id, "audio", "keep-a").status_code == 201

    assert client.delete("/audio/del-a").status_code == 200

    assert count_links("audio", "del-a") == (0, 0)
    trail = client.get(f"/trails/{trail_id}").json()
    assert [(i["media_id"], i["position"]) for i in trail["items"]] == [("keep-a", 0)]


def test_delete_video_endpoint_removes_links(client, media_dirs):
    seed(Video(id="del-v", title="V", name="V"))
    _tag_and_trail(client, "video", "del-v")

    assert client.delete("/video/del-v").status_code == 200

    assert count_links("video", "del-v") == (0, 0)


def test_delete_audio_keeps_video_with_same_id_links(client, media_dirs):
    seed(Audio(id="dup", title="A", name="A"), Video(id="dup", title="V", name="V"))
    _tag_and_trail(client, "audio", "dup")
    _tag_and_trail(client, "video", "dup")

    assert client.delete("/audio/dup").status_code == 200

    assert count_links("audio", "dup") == (0, 0)
    assert count_links("video", "dup") == (1, 2)


def test_album_error_cleanup_removes_links(client, media_dirs):
    seed(Folder(id="album-1", name="Álbum", kind="album"))
    seed(
        Audio(
            id="err-track",
            title="E",
            name="E",
            folder_id="album-1",
            download_status="error",
        ),
        Audio(
            id="ok-track",
            title="O",
            name="O",
            folder_id="album-1",
            download_status="ready",
        ),
    )
    _tag_and_trail(client, "audio", "err-track")

    deleted = asyncio.run(cleanup_album_error_tracks("album-1"))

    assert deleted == 1
    assert count_links("audio", "err-track") == (0, 0)
    assert client.get("/categories/assignments").json() == {"audio": {}, "video": {}}


def test_transcription_delete_keeps_trail_items(client):
    seed(
        Audio(
            id="tr-a",
            title="A",
            name="A",
            transcription_status="ended",
            transcription_path="",
        )
    )
    _tag_and_trail(client, "audio", "tr-a")

    assert client.delete("/audio/transcription/tr-a").status_code == 200

    assert count_links("audio", "tr-a") == (1, 2)


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/categories"),
        ("post", "/categories"),
        ("get", "/categories/assignments"),
        ("get", "/categories/by-folder"),
        ("put", "/categories/assign/audio/x"),
        ("put", "/categories/x"),
        ("delete", "/categories/x"),
    ],
)
def test_categories_require_auth(raw_client, method, path):
    resp = getattr(raw_client, method)(path)
    assert resp.status_code in (401, 403)
