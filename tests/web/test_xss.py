"""Data from the API must reach the screen as text, never as markup.

``library`` puts the payloads in every field of every list. Each test opens a
view and checks that the names appear literally; the ``web`` fixture checks, for
all of them, that nothing was injected and that ``window.__xss`` is undefined.
"""

import pytest

from tests.web.support import Reply, WebClient, ended, expect, media

DOUBLE = '"><img src=x onerror="window.__xss=1">'
SINGLE = "'><img src=x onerror='window.__xss=2'>"
PLAIN = 'Tom & Jerry "ao vivo" d\'água <3'  # must not show &amp; or &quot;
TEXTS = [DOUBLE, SINGLE, PLAIN]
ERROR = Reply({"detail": f"Falhou {DOUBLE} {SINGLE}"}, 400)

BAD_COVERS = [
    'https://i.ytimg.com/a"),url("https://evil.example/leak',
    "javascript:window.__xss=3",
    "https://i.ytimg.com/vi/ok/hqdefault.jpg",  # valid: must be used as is
]


def names(prefix: str) -> list[str]:
    return [f"{prefix}{i} {text}" for i, text in enumerate(TEXTS)]


def hostile_id(prefix: str, index: int) -> str:
    # The plain id keeps one item usable in selectors.
    return f"{prefix}{index}{TEXTS[index] if index < 2 else ''}"


def hostile_media(prefix: str, index: int, **extra) -> dict:
    text = TEXTS[index]
    fields = {
        "name": f"N{index} {text}",
        "artist": f"A{index} {text}",
        "path": f"pasta/{text}",
        "url": f"https://youtu.be/{text}",
        "keywords": [text],
        "youtube_id": f"y{index}{text}",
        "resolution": text,
        "track_number": text,
        "play_count": text,
        "last_played_at": "2026-12-01T10:00:00",
    }
    return media(hostile_id(prefix, index), f"T{index} {text}", **(fields | extra))


def hostile_folder(prefix: str, index: int, kind: str) -> dict:
    text = TEXTS[index]
    return {
        "id": hostile_id(prefix, index),
        "name": f"F{index} {text}",
        "description": f"D{index} {text}",
        "artist": f"A{index} {text}",
        "kind": kind,
        "icon": "book" if index == 2 else f"x{DOUBLE}",
        "color": "#0550ff" if index == 2 else f"red{DOUBLE}",
        "cover_url": BAD_COVERS[index],
        "track_count": text,
        "item_count": text,
    }


@pytest.fixture
def library(web: WebClient) -> WebClient:
    api = web.api
    statuses = [
        {"transcription_status": "ended"},
        {"transcription_status": "error", "transcription_error": f"Motivo {SINGLE}"},
        {},
    ]
    api.audios = [hostile_media("a", i, **statuses[i]) for i in range(3)]
    api.videos = [hostile_media("v", i) for i in range(3)]
    api.albums = [hostile_folder("b", i, "album") for i in range(3)]
    folders = [hostile_folder("r", i, "folder") for i in range(3)]
    collections = [hostile_folder("c", i, "playlist") for i in range(3)]
    api.folders = folders + collections
    api.videos += [
        hostile_media(
            "e",
            i,
            folder_id=collections[i]["id"],
            folder_kind="playlist",
            folder_name=collections[i]["name"],
            folder_cover_url=collections[i]["cover_url"],
        )
        for i in range(3)
    ]
    api.categories = [
        {
            "id": hostile_id("k", i),
            "name": f"C{i} {text}",
            "color": "#6C8EF5" if i == 2 else f"red;{DOUBLE}",
            "audio_count": text,
            "video_count": text,
        }
        for i, text in enumerate(TEXTS)
    ]
    summary = [{**c, "count": TEXTS[0]} for c in api.categories]
    api.assignments = {
        "audio": {a["id"]: [api.categories[i]["id"]] for i, a in enumerate(api.audios)},
        "video": {
            v["id"]: [api.categories[i % 3]["id"]] for i, v in enumerate(api.videos)
        },
    }
    api.on(
        "GET",
        "/categories/by-folder",
        {f["id"]: summary for f in api.folders + api.albums},
    )
    api.trails = [
        {
            "id": hostile_id("t", i),
            "name": f"TR{i} {text}",
            "description": f"D{i} {text}",
            "color": api.categories[i]["color"],
            "item_count": text,
            "completed_count": text,
            "contains": [],
            "categories": summary,
        }
        for i, text in enumerate(TEXTS)
    ]
    return web


def expect_literal(locator, texts: list[str]) -> None:
    for text in texts:
        expect(locator.filter(has_text=text).first).to_be_visible()


def test_audio_list(library):
    library.open("audio")
    titles = library.page.locator("#audioList .yd-media-title")
    expect(titles).to_have_count(3)
    expect_literal(titles, names("T"))
    expect_literal(library.page.locator("#audioList .yd-category-chip"), names("C"))


def test_video_list_and_collections(library):
    library.open("video")
    expect_literal(library.page.locator("#videoList .yd-media-title"), names("T"))
    expect_literal(library.page.locator("#videoCollectionGrid"), names("F"))


@pytest.mark.parametrize(
    "term, marked",
    [
        ("img", ["img", "img"]),
        ("<", ["<", "<", "<"]),
        ('"', ['"'] * 5),  # 3 in DOUBLE, 2 in PLAIN
        ("&", ["&"]),
        ("tom & jerry", ["Tom & Jerry"]),
    ],
)
def test_search_highlight(library, term, marked):
    library.open("audio")
    library.page.fill("#searchAudioInput", term)
    marks = library.page.locator("#audioList .yd-media-title mark")
    expect(marks).to_have_text(marked)


def test_search_does_not_match_html_entities(library):
    library.open("audio")
    library.page.fill("#searchAudioInput", "amp")
    expect(library.page.locator("#audioList")).to_contain_text("Nenhum")
    expect(library.page.locator("#audioList .yd-media-item")).to_have_count(0)


@pytest.mark.parametrize(
    "tab, field, results",
    [
        ("video", "#searchVideoInput", "#videoList .yd-media-title"),
        ("video", "#searchVideoInput", ".yd-collection-card__title"),
        ("albums", "#searchAlbumsInput", ".yd-album-card__title"),
        ("albums", "#searchAlbumsInput", ".yd-album-card__artist"),
        ("trails", "#searchTrailsInput", ".yd-trail-card"),
        ("transcription", "#searchTranscriptionInput", ".js-tx-play"),
    ],
)
def test_search_highlight_in_other_tabs(library, tab, field, results):
    library.open(tab)
    library.page.fill(field, "<img")
    found = library.page.locator(results)
    expect(found.locator("mark").first).to_have_text("<img")
    expect_literal(found, [DOUBLE, SINGLE])


def test_players(library):
    page = library.page
    library.open("audio")
    page.locator('.play-audio-btn[data-id="a2"]').click()
    expect(page.locator("#albumPlayerTitle")).to_have_text(names("T")[2])
    page.locator(".play-audio-btn").first.click()
    expect(page.locator("#albumPlayerTitle")).to_contain_text("<img src=x")
    library.go("video")
    page.locator('.play-video-btn[data-id="v2"]').click()
    expect(page.locator("#currentVideoTitle")).to_have_text(names("T")[2])


def test_delete_modal_and_error_toast(library):
    media_id = library.api.audios[0]["id"]
    library.api.on("DELETE", f"/audio/{media_id}", ERROR)
    library.open("audio")
    row = library.page.locator("#audioList .yd-media-item", has_text=names("T")[0])
    row.locator(".delete-audio-btn").click()
    expect(library.page.locator("#deleteItemTitle")).to_contain_text(names("T")[0])
    library.modal("deleteModal").locator("#confirmDeleteBtn").click()
    expect(library.toast).to_have_text(ERROR.body["detail"])


def test_library_modals(library):
    page, api = library.page, library.api
    api.on(
        "GET", "/stats/most-played", {"audios": api.audios, "videos": api.videos[3:]}
    )
    library.open("audio")

    page.locator("#audioList .js-media-categories").first.click()
    expect_literal(library.modal("mediaCategoriesModal"), names("C"))
    library.close_modal("mediaCategoriesModal")

    page.locator("#audioList .js-media-trail").first.click()
    expect_literal(library.modal("addToTrailModal"), names("TR"))
    library.close_modal("addToTrailModal")

    page.locator("#manageCategoriesAudioBtn").click()
    inputs = library.modal("categoriesModal").locator(".js-cat-name")
    expect(inputs).to_have_count(3)
    assert [i.input_value() for i in inputs.all()] == names("C")
    library.close_modal("categoriesModal")

    page.locator("#mostPlayedAudioBtn").click()
    modal = library.modal("mostPlayedModal")
    expect_literal(modal, names("T") + names("A"))
    page.locator("#mostPlayedVideosTab").click()
    expect_literal(page.locator("#mostPlayedVideosList"), names("T") + names("F"))
    library.close_modal("mostPlayedModal")

    library.go("video")
    page.locator("#videoList .js-media-collection").first.click()
    expect_literal(library.modal("addToCollectionModal"), names("F"))


def test_open_collection(library):
    page, api = library.page, library.api
    collection = api.folders[3]
    detail = {**collection, "videos": api.videos[3:]}
    api.on("GET", f"/folders/{collection['id']}", detail)
    library.open("video")
    page.locator(".yd-collection-card").first.click()
    chrome = page.locator("#videosCollectionChrome")
    expect_literal(chrome, [collection["name"], collection["description"]])
    expect_literal(chrome, names("T"))
    page.locator(".js-collection-edit").click()
    form = library.modal("collectionModal")
    values = form.locator("input[type=text], textarea").evaluate_all(
        "fields => fields.map(f => f.value)"
    )
    assert collection["name"] in values


def test_download_progress(library):
    api, page = library.api, library.page
    download_id, title = hostile_id("dl", 0), names("T")[0]
    status = {"download_status": "downloading", "download_progress": SINGLE}
    api.on("GET", f"/audio/download-status/{download_id}", lambda _: status)
    api.on(
        "POST",
        "/audio/download",
        {"status": "processando", "audio_id": download_id, "title": title},
    )
    page.clock.install()
    library.open("download")
    page.fill("#audioUrl", "https://www.youtube.com/watch?v=abc")
    page.locator("#downloadAudioBtn").click()
    item = page.locator("#progressContainer .yd-download-item")
    expect(item.locator(".yd-media-title")).to_have_text(title)
    status |= {"download_status": "ready", "download_progress": 100}
    page.clock.run_for(2000)
    expect(library.toast).to_have_text(f"Download concluído: {title}")


@pytest.fixture
def folders(library: WebClient) -> WebClient:
    """``library`` with the content of the folders."""
    api = library.api
    for folder in api.folders:
        api.on("GET", f"/folders/{folder['id']}/children", [])
        api.on(
            "GET",
            f"/folders/{folder['id']}/items",
            {"audios": api.audios, "videos": api.videos[:3], "item_count": DOUBLE},
        )
    return library


def test_folders(folders):
    page = folders.page
    folders.open("folders")
    items = page.locator("#folderList .yd-folder-item")
    expect(items).to_have_count(3)
    expect_literal(items, names("F") + names("D"))
    expect_literal(page.locator(".unorganized-item .yd-media-title"), names("T"))
    # Valid color and icon are kept, the others fall back to the default.
    icons = items.locator(".yd-folder-icon")
    expect(icons.nth(0)).to_have_class("bi bi-folder2 yd-folder-icon")
    expect(icons.nth(2)).to_have_class("bi bi-book yd-folder-icon")
    expect(icons.nth(2)).to_have_css("color", "rgb(5, 80, 255)")

    items.first.click()
    expect(page.locator("#folderBreadcrumb")).to_contain_text(names("F")[0])
    expect_literal(page.locator("#folderItemList .yd-media-title"), names("T"))


def test_move_modal(folders):
    page, api = folders.page, folders.api
    api.on("PUT", f"/audio/{api.audios[0]['id']}/folder", ERROR)
    folders.open("folders")
    row = page.locator(".unorganized-item", has_text=names("T")[0]).first
    row.locator(".move-to-folder-btn").click()
    modal = folders.modal("moveItemModal")
    expect(modal.locator("#moveItemDescription")).to_contain_text(names("T")[0])
    options = modal.locator(".move-folder-option")
    expect_literal(options, names("F"))
    options.nth(1).click()
    expect(folders.toast).to_have_text(ERROR.body["detail"])


def test_delete_folder_modal(folders):
    folders.open("folders")
    folders.page.locator(".delete-folder-btn").first.click()
    expect(folders.modal("deleteModal")).to_contain_text(names("F")[0])


def test_albums(library):
    page, api = library.page, library.api
    album = {**api.albums[0], "tracks": api.audios}
    api.on("GET", f"/albums/{album['id']}", album)
    library.open("albums")
    cards = page.locator(".yd-album-card")
    expect(cards).to_have_count(3)
    expect_literal(cards, names("F") + names("A"))

    cards.first.click()
    tracks = page.locator("#albumTrackList")
    expect_literal(tracks, names("T") + names("A"))
    page.fill("#searchAlbumTracksInput", "<img")
    expect(tracks.locator("mark").first).to_have_text("<img")
    tracks.locator(".album-track-play").first.click()
    expect(page.locator("#albumPlayerTitle")).to_have_text(names("T")[0])


def test_covers_only_load_http_images(library):
    """A crafted cover_url cannot close url("...") to load another address."""
    library.open("albums")
    covers = library.page.locator(".yd-album-card .yd-album-cover")
    expect(covers).to_have_count(3)
    images = covers.evaluate_all(
        "all => all.map(el => getComputedStyle(el).backgroundImage)"
    )
    assert images[0].startswith('url("https://i.ytimg.com/')
    assert images[0].count("url(") == 1
    assert "javascript" not in images[1]
    assert images[2] == f'url("{BAD_COVERS[2]}")'


def test_trails(library):
    page, api = library.page, library.api
    trail = api.trails[0]
    items = [
        {
            "id": hostile_id("i", i),
            "position": i,
            "mode": "transcription" if i == 1 else "media",
            "media_type": "video",
            "media_id": api.videos[i]["id"],
            "available": True,
            "completed": i == 0,
            "completed_at": "2026-12-01T10:00:00",
            "note": f"Nota {text}",
            "media": {**api.videos[i], "folder_name": f"F{i} {text}"},
        }
        for i, text in enumerate(TEXTS)
    ]
    api.on("GET", f"/trails/{trail['id']}", {**trail, "items": items})
    library.open("trails")
    cards = page.locator(".yd-trail-card")
    expect(cards).to_have_count(3)
    expect_literal(cards, names("TR") + names("D"))

    cards.first.click()
    detail = page.locator("#trailDetail")
    expect_literal(detail, [trail["name"], *names("T")])
    expect_literal(detail, [f"Nota {text}" for text in TEXTS])


def test_transcription_rows(library):
    library.open("transcription")
    expect(library.rows).to_have_count(9)
    expect_literal(library.rows, names("T"))
    failed = library.rows.filter(has_text="Motivo da falha")
    expect(failed).to_contain_text(f"Motivo {SINGLE}")


def test_transcription_content_search_snippet(library):
    """The server escapes the snippet; the page must not depend on it."""
    result = {
        "file_id": library.api.audios[0]["id"],
        "media_type": "audio",
        "match_count": DOUBLE,
        "snippet": f"Tom &amp; <mark>Jerry</mark> {DOUBLE}",
    }
    library.api.on("GET", "/transcription/search", {"results": [result]})
    library.open("transcription")
    library.page.locator("label[for=searchTranscriptionModeContent]").click()
    library.page.fill("#searchTranscriptionInput", "jerry")
    snippet = library.page.locator(".yd-search-snippet")
    expect(snippet).to_have_text(f"Tom & Jerry {DOUBLE}")
    expect(snippet.locator("mark")).to_have_text("Jerry")


def test_transcription_viewer_and_modals(library):
    page, api = library.page, library.api
    api.audios = [ended("a1", names("T")[0]), media("a2", names("T")[1])]
    api.videos = []
    api.texts["audio", "a1"] = f"texto {DOUBLE} {PLAIN}"
    library.open("transcription")

    library.action("view", "a1").click()
    viewer = library.modal("transcriptionModal")
    expect(viewer).to_contain_text(names("T")[0])
    expect(viewer).to_contain_text(f"texto {DOUBLE} {PLAIN}")
    library.close_modal("transcriptionModal")

    library.action("start", "a1").click()
    confirm = library.modal("transcribeConfirmModal")
    expect(confirm).to_contain_text(names("T")[0])
    library.close_modal("transcribeConfirmModal")

    library.action("delete", "a1").click()
    expect(library.modal("deleteModal")).to_contain_text(names("T")[0])
    library.page.locator("#dismissDeleteLabel").click()

    api.on(
        "POST",
        "/audio/transcribe/batch",
        lambda call: {
            "submitted": [],
            "skipped": [],
            "failed": [{**i, "detail": f"Erro {SINGLE}"} for i in call.body["items"]],
        },
    )
    library.row("a2").locator(".js-tx-select").check()
    page.locator("#transcribeSelectedBtn").click()
    library.modal("transcribeConfirmModal").locator("#transcribeConfirmBtn").click()
    failures = page.locator("#transcriptionBatchResult li")
    page.locator("#transcriptionBatchResult summary").click()
    expect(failures).to_have_text(f"{names('T')[1]}: Erro {SINGLE}")
