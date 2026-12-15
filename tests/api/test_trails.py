"""Contract for /trails (study trails / "trilhas") and their items.

Runs end to end against the per-test temp SQLite DB (``isolated_database``).
"""

import pytest

import app.uwtv.main as main
from app.db.models import Audio, Folder, StudyTrailItem, Video
from tests.api.library_helpers import (
    add_item,
    assign,
    create_category,
    create_trail,
    seed,
    count_links,
    set_columns,
)

TRAIL_KEYS = {
    "id",
    "name",
    "description",
    "color",
    "created_date",
    "modified_date",
    "item_count",
    "completed_count",
    "categories",
    "contains",
}
ITEM_KEYS = {
    "id",
    "trail_id",
    "media_type",
    "media_id",
    "mode",
    "position",
    "note",
    "completed",
    "completed_at",
    "created_date",
    "media",
    "available",
}


def _seed_media():
    seed(Folder(id="fold", name="Curso", kind="playlist"))
    seed(
        Audio(id="a1", title="Áudio 1", name="a1"),
        Audio(id="a2", title="Áudio 2", name="a2"),
        Video(id="v1", title="Vídeo 1", name="v1", folder_id="fold"),
    )


# --------------------------------------------------------------------------
# Trail CRUD
# --------------------------------------------------------------------------


def test_create_trail_contract(client):
    resp = client.post(
        "/trails",
        json={"name": "  Python  ", "description": "Básico", "color": "#123456"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert set(body) == TRAIL_KEYS | {"items"}
    assert body["name"] == "Python"
    assert body["description"] == "Básico"
    assert body["color"] == "#123456"
    assert body["items"] == []
    assert body["item_count"] == 0 and body["completed_count"] == 0
    assert body["categories"] == [] and body["contains"] == []


@pytest.mark.parametrize(
    "payload",
    [
        {"name": ""},
        {"name": "  "},
        {"name": "x" * 121},
        {"name": "ok", "description": "d" * 2001},
        {"name": "ok", "color": "#12345"},
    ],
)
def test_create_trail_validation_422(client, payload):
    assert client.post("/trails", json=payload).status_code == 422


def test_get_update_delete_trail(client):
    _seed_media()
    trail = create_trail(client, "T", description="desc", color="#000000")
    add_item(client, trail["id"], "audio", "a1")

    got = client.get(f"/trails/{trail['id']}")
    assert got.status_code == 200
    assert set(got.json()) == TRAIL_KEYS | {"items"}
    before = got.json()["modified_date"]

    resp = client.put(f"/trails/{trail['id']}", json={"name": "T2", "color": None})
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "T2"
    assert body["color"] is None
    assert body["description"] == "desc"
    assert len(body["items"]) == 1
    assert body["modified_date"] >= before

    resp = client.delete(f"/trails/{trail['id']}")
    assert resp.status_code == 200
    assert resp.json()["id"] == trail["id"] and "message" in resp.json()
    assert client.get(f"/trails/{trail['id']}").status_code == 404
    assert client.get("/trails").json() == []
    assert count_links("audio", "a1") == (0, 0)


def test_trail_404s(client):
    assert client.get("/trails/missing").status_code == 404
    assert client.put("/trails/missing", json={"name": "x"}).status_code == 404
    assert client.delete("/trails/missing").status_code == 404
    assert add_item(client, "missing", "audio", "a1").status_code == 404
    assert client.put("/trails/missing/order", json={"item_ids": []}).status_code == 404


def test_list_trails_ordered_by_modified_desc_with_counts(client):
    _seed_media()
    old = create_trail(client, "Old")
    new = create_trail(client, "New")
    item = add_item(client, old["id"], "audio", "a1").json()  # bumps "Old"
    add_item(client, old["id"], "audio", "a2")
    client.put(f"/trails/{old['id']}/items/{item['id']}", json={"completed": True})

    body = client.get("/trails").json()
    assert [t["id"] for t in body] == [old["id"], new["id"]]
    assert set(body[0]) == TRAIL_KEYS
    assert (body[0]["item_count"], body[0]["completed_count"]) == (2, 1)
    assert (body[1]["item_count"], body[1]["completed_count"]) == (0, 0)


# --------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------


def test_add_item_contract_and_positions(client):
    _seed_media()
    trail = create_trail(client)

    resp = add_item(client, trail["id"], "video", "v1", note="  ver isso  ")
    assert resp.status_code == 201
    item = resp.json()
    assert set(item) == ITEM_KEYS
    assert item["mode"] == "media"
    assert item["position"] == 0
    assert item["note"] == "ver isso"
    assert item["completed"] is False and item["completed_at"] is None
    assert item["available"] is True
    assert item["media"]["id"] == "v1"
    assert item["media"]["folder_name"] == "Curso"
    assert item["media"]["folder_kind"] == "playlist"

    second = add_item(client, trail["id"], "audio", "a1").json()
    assert second["position"] == 1
    assert second["media"]["title"] == "Áudio 1"


def test_add_item_errors(client):
    _seed_media()
    trail = create_trail(client)

    assert add_item(client, trail["id"], "audio", "a1").status_code == 201
    assert add_item(client, trail["id"], "audio", "a1").status_code == 409
    # Same media in the other mode is a different item.
    assert (
        add_item(client, trail["id"], "audio", "a1", mode="transcription").status_code
        == 201
    )
    assert (
        add_item(client, trail["id"], "audio", "a1", mode="transcription").status_code
        == 409
    )
    assert add_item(client, trail["id"], "audio", "missing").status_code == 404
    assert add_item(client, trail["id"], "video", "a1").status_code == 404
    assert add_item(client, trail["id"], "podcast", "a1").status_code == 422
    assert add_item(client, trail["id"], "audio", "a1", mode="x").status_code == 422


def test_transcription_item_availability(client):
    seed(Audio(id="ta", title="T", name="T", transcription_status="none"))
    trail = create_trail(client)

    resp = add_item(client, trail["id"], "audio", "ta", mode="transcription")
    assert resp.status_code == 201
    assert resp.json()["available"] is False

    set_columns(Audio, "ta", transcription_status="started")
    assert client.get(f"/trails/{trail['id']}").json()["items"][0]["available"] is False

    set_columns(Audio, "ta", transcription_status="ended", transcription_path="")
    assert client.get(f"/trails/{trail['id']}").json()["items"][0]["available"] is True

    # Deleting the transcription keeps the item, now unavailable.
    assert client.delete("/audio/transcription/ta").status_code == 200
    items = client.get(f"/trails/{trail['id']}").json()["items"]
    assert len(items) == 1
    assert items[0]["available"] is False
    assert items[0]["media"] is not None
    assert items[0]["media"]["transcription_status"] == "none"


def test_video_transcription_item_availability(client):
    seed(Video(id="tv", title="T", name="T", transcription_status="ended"))
    trail = create_trail(client)
    item = add_item(client, trail["id"], "video", "tv", mode="transcription").json()
    assert item["available"] is True


def test_update_item_note_and_completed(client):
    _seed_media()
    trail = create_trail(client)
    item = add_item(client, trail["id"], "audio", "a1", note="n").json()
    url = f"/trails/{trail['id']}/items/{item['id']}"

    done = client.put(url, json={"completed": True})
    assert done.status_code == 200
    assert done.json()["completed"] is True
    first_ts = done.json()["completed_at"]
    assert first_ts is not None
    assert done.json()["note"] == "n"

    again = client.put(url, json={"completed": True}).json()
    assert again["completed_at"] == first_ts

    note_only = client.put(url, json={"note": "nova"}).json()
    assert note_only["note"] == "nova"
    assert note_only["completed"] is True

    cleared = client.put(url, json={"note": None, "completed": False}).json()
    assert cleared["note"] is None
    assert cleared["completed"] is False and cleared["completed_at"] is None

    other = create_trail(client, "Other")
    assert (
        client.put(
            f"/trails/{other['id']}/items/{item['id']}", json={"completed": True}
        ).status_code
        == 404
    )
    assert (
        client.put(f"/trails/{trail['id']}/items/missing", json={}).status_code == 404
    )


def test_delete_item_renumbers(client):
    _seed_media()
    trail = create_trail(client)
    ids = [
        add_item(client, trail["id"], "audio", "a1").json()["id"],
        add_item(client, trail["id"], "audio", "a2").json()["id"],
        add_item(client, trail["id"], "video", "v1").json()["id"],
    ]

    resp = client.delete(f"/trails/{trail['id']}/items/{ids[0]}")
    assert resp.status_code == 200
    assert resp.json()["id"] == ids[0] and "message" in resp.json()

    items = client.get(f"/trails/{trail['id']}").json()["items"]
    assert [(i["id"], i["position"]) for i in items] == [(ids[1], 0), (ids[2], 1)]
    assert client.delete(f"/trails/{trail['id']}/items/{ids[0]}").status_code == 404

    # New items still go to the end.
    new = add_item(client, trail["id"], "audio", "a1").json()
    assert new["position"] == 2


def test_reorder_items(client):
    _seed_media()
    trail = create_trail(client)
    a = add_item(client, trail["id"], "audio", "a1").json()["id"]
    b = add_item(client, trail["id"], "audio", "a2").json()["id"]
    c = add_item(client, trail["id"], "video", "v1").json()["id"]
    url = f"/trails/{trail['id']}/order"

    resp = client.put(url, json={"item_ids": [c, a, b]})
    assert resp.status_code == 200
    assert set(resp.json()) == TRAIL_KEYS | {"items"}
    assert [(i["id"], i["position"]) for i in resp.json()["items"]] == [
        (c, 0),
        (a, 1),
        (b, 2),
    ]
    persisted = client.get(f"/trails/{trail['id']}").json()["items"]
    assert [i["id"] for i in persisted] == [c, a, b]

    for bad in ([c, a], [c, a, b, "extra"], [c, a, a], [c, a, b, b], []):
        assert client.put(url, json={"item_ids": bad}).status_code == 400
    assert [i["id"] for i in client.get(f"/trails/{trail['id']}").json()["items"]] == [
        c,
        a,
        b,
    ]


def test_item_of_missing_media_is_listed_unavailable(client):
    _seed_media()
    music = create_category(client, "Música")
    trail = create_trail(client)
    add_item(client, trail["id"], "audio", "a1")
    # Orphan row (e.g. left by an older build): media no longer exists.
    seed(
        StudyTrailItem(
            trail_id=trail["id"],
            media_type="audio",
            media_id="ghost",
            mode="media",
            position=1,
        )
    )
    seed_assign = assign(client, "audio", "a1", [music["id"]])
    assert seed_assign.status_code == 200

    resp = client.get(f"/trails/{trail['id']}")
    assert resp.status_code == 200
    ghost = resp.json()["items"][1]
    assert ghost["media_id"] == "ghost"
    assert ghost["media"] is None
    assert ghost["available"] is False
    assert resp.json()["categories"] == [
        {"id": music["id"], "name": "Música", "color": None, "count": 1}
    ]


def test_contains_query_empty_params_mean_absent(client):
    create_trail(client)
    resp = client.get("/trails", params={"media_type": "", "media_id": ""})
    assert resp.status_code == 200
    assert resp.json()[0]["contains"] == []


# --------------------------------------------------------------------------
# contains / categories aggregation
# --------------------------------------------------------------------------


def test_contains_query(client):
    _seed_media()
    seed(Video(id="a1", title="Vídeo com id de áudio", name="x"))
    t1 = create_trail(client, "T1")
    t2 = create_trail(client, "T2")
    t3 = create_trail(client, "T3")
    add_item(client, t1["id"], "audio", "a1", mode="transcription")
    add_item(client, t1["id"], "audio", "a1")
    add_item(client, t2["id"], "audio", "a1", mode="transcription")
    add_item(client, t3["id"], "video", "a1")  # same id, other media type

    body = client.get("/trails", params={"media_type": "audio", "media_id": "a1"})
    assert body.status_code == 200
    contains = {t["id"]: t["contains"] for t in body.json()}
    assert contains == {
        t1["id"]: ["media", "transcription"],
        t2["id"]: ["transcription"],
        t3["id"]: [],
    }

    plain = client.get("/trails").json()
    assert all(t["contains"] == [] for t in plain)


@pytest.mark.parametrize(
    "params",
    [
        {"media_type": "audio"},
        {"media_id": "a1"},
        {"media_type": "podcast", "media_id": "a1"},
    ],
)
def test_contains_query_400(client, params):
    assert client.get("/trails", params=params).status_code == 400


def test_trail_categories_count_distinct_media(client):
    _seed_media()
    music = create_category(client, "Música")
    study = create_category(client, "Estudo")
    assign(client, "video", "v1", [study["id"], music["id"]])
    assign(client, "audio", "a1", [study["id"]])
    trail = create_trail(client)
    add_item(client, trail["id"], "video", "v1")
    add_item(client, trail["id"], "video", "v1", mode="transcription")
    add_item(client, trail["id"], "audio", "a1")
    add_item(client, trail["id"], "audio", "a2")  # no categories

    expected = [
        {"id": study["id"], "name": "Estudo", "color": None, "count": 2},
        {"id": music["id"], "name": "Música", "color": None, "count": 1},
    ]
    assert client.get(f"/trails/{trail['id']}").json()["categories"] == expected
    assert client.get("/trails").json()[0]["categories"] == expected


def test_deleted_media_item_is_removed_and_trail_renumbered(
    client, tmp_path, monkeypatch
):
    monkeypatch.setattr(main.audio_manager, "download_dir", tmp_path)
    _seed_media()
    trail = create_trail(client)
    add_item(client, trail["id"], "audio", "a1")
    keep = add_item(client, trail["id"], "audio", "a2").json()["id"]
    assert client.delete("/audio/a1").status_code == 200

    body = client.get(f"/trails/{trail['id']}").json()
    assert [(i["id"], i["position"]) for i in body["items"]] == [(keep, 0)]
    assert body["item_count"] == 1


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/trails"),
        ("post", "/trails"),
        ("get", "/trails/x"),
        ("put", "/trails/x"),
        ("delete", "/trails/x"),
        ("post", "/trails/x/items"),
        ("put", "/trails/x/items/y"),
        ("delete", "/trails/x/items/y"),
        ("put", "/trails/x/order"),
    ],
)
def test_trails_require_auth(raw_client, method, path):
    resp = getattr(raw_client, method)(path)
    assert resp.status_code in (401, 403)
