"""Filters, counters, search and block rendering of the Transcrições tab."""

import pytest

from tests.web.support import HOLD, WebClient, ended, expect, media, ref


@pytest.fixture
def tab(web: WebClient) -> WebClient:
    """3 audios (1 transcribed) and 3 videos (2 transcribed), all in view."""
    web.api.audios = [
        ended("a1", "Tom & Jerry"),
        media("a2", "Aula de lógica"),
        media("a3", "Aula falhou", transcription_status="error"),
    ]
    web.api.videos = [
        ended("v1", "Aula de história"),
        ended("v2", "Entrevista"),
        media("v3", "Aula na fila", transcription_status="started"),
        media("v4", "Ainda baixando", download_status="downloading"),
    ]
    web.api.categories = [
        {"id": "c1", "name": "Filosofia", "color": "#6C8EF5"},
        {"id": "c2", "name": "Vazia", "color": "#6C8EF5"},
    ]
    web.api.assignments = {
        "audio": {"a1": ["c1"], "a2": ["c1"]},
        "video": {"v1": ["c1"]},
    }
    return web


def expect_view(web: WebClient, ids: set[str], counts: tuple[int, int, int]) -> None:
    """Rows on screen and the Todos / Sim / Não counters."""
    expect(web.rows).to_have_count(len(ids))
    assert {r.get_attribute("data-id") for r in web.rows.all()} == ids
    for name, count in zip(("All", "Yes", "No"), counts, strict=True):
        expect(web.page.locator(f"#transcribedCount{name}")).to_have_text(f"({count})")
    expect(web.page.locator("#transcriptionSelectAllCount")).to_have_text(
        f"({len(ids)})"
    )


def choose(web: WebClient, option: str) -> None:
    web.page.locator(f"label[for={option}]").click()


@pytest.mark.parametrize(
    "option, ids",
    [
        ("transcribedFilterAll", {"a1", "a2", "a3", "v1", "v2", "v3"}),
        ("transcribedFilterYes", {"a1", "v1", "v2"}),
        # "Não" includes the ones that failed and the ones in progress.
        ("transcribedFilterNo", {"a2", "a3", "v3"}),
    ],
)
def test_transcribed_filter(tab, option, ids):
    tab.open("transcription")
    choose(tab, option)
    expect_view(tab, ids, (6, 3, 3))


@pytest.mark.parametrize(
    "option, ids, counts",
    [
        ("transcriptionTypeAudio", {"a1", "a2", "a3"}, (3, 1, 2)),
        ("transcriptionTypeVideo", {"v1", "v2", "v3"}, (3, 2, 1)),
    ],
)
def test_type_filter(tab, option, ids, counts):
    tab.open("transcription")
    choose(tab, option)
    expect_view(tab, ids, counts)
    choose(tab, "transcriptionTypeAll")
    expect_view(tab, {"a1", "a2", "a3", "v1", "v2", "v3"}, (6, 3, 3))


def test_category_filter(tab):
    tab.open("transcription")
    tab.page.select_option("#transcriptionCategoryFilter", "c1")
    expect_view(tab, {"a1", "a2", "v1"}, (3, 2, 1))


def test_title_search(tab):
    tab.open("transcription")
    tab.page.fill("#searchTranscriptionInput", "aula")
    expect_view(tab, {"a2", "a3", "v1", "v3"}, (4, 1, 3))
    expect(tab.row("a2").locator("mark")).to_have_text("Aula")
    tab.page.fill("#searchTranscriptionInput", "tom & j")
    expect_view(tab, {"a1"}, (1, 1, 0))


def test_filters_combine_and_can_be_cleared(tab):
    tab.open("transcription")
    tab.page.fill("#searchTranscriptionInput", "aula")
    tab.page.select_option("#transcriptionCategoryFilter", "c1")
    choose(tab, "transcribedFilterYes")
    expect_view(tab, {"v1"}, (2, 1, 1))

    choose(tab, "transcriptionTypeAudio")
    expect_view(tab, set(), (1, 0, 1))
    tab.page.get_by_role("button", name="Limpar filtros").click()
    expect_view(tab, {"a2", "a3", "v1", "v3"}, (4, 1, 3))


def test_content_search(tab):
    """Most occurrences first, matched by id and type, still under the filters."""
    tab.open("transcription")
    api = tab.api
    results = [
        {**ref("a1", "audio"), "match_count": 1, "snippet": "um <mark>gato</mark>"},
        {**ref("v2", "video"), "match_count": 5, "snippet": "o <mark>gato</mark>"},
        {**ref("a2", "video"), "match_count": 9, "snippet": "id de outro tipo"},
    ]
    api.on("GET", "/transcription/search", {"results": results})
    choose(tab, "searchTranscriptionModeContent")
    tab.page.fill("#searchTranscriptionInput", "gato")
    expect(tab.page.locator(".yd-search-snippet")).to_have_text(["o gato", "um gato"])
    expect_view(tab, {"v2", "a1"}, (2, 2, 0))
    assert [c.query for c in api.sent("GET", "/transcription/search")] == [
        {"q": "gato"}
    ]

    choose(tab, "transcriptionTypeAudio")
    expect_view(tab, {"a1"}, (1, 1, 0))


def test_late_content_search_does_not_replace_the_newer_one(tab):
    tab.open("transcription")

    def search(call):
        media_id, media_type = {"nova": ("a1", "audio")}.get(
            call.query["q"], ("v2", "video")
        )
        hit = {**ref(media_id, media_type), "match_count": 1, "snippet": "…"}
        return {"results": [hit]}

    api = tab.api
    api.on(
        "GET",
        "/transcription/search",
        lambda call: HOLD if call.query["q"] == "velha" else search(call),
    )
    choose(tab, "searchTranscriptionModeContent")
    with tab.page.expect_request("**/transcription/search?q=velha"):
        tab.page.fill("#searchTranscriptionInput", "velha")
    expect(tab.page.locator("#transcribedCountAll")).to_have_text("(…)")
    tab.page.fill("#searchTranscriptionInput", "nova")
    expect_view(tab, {"a1"}, (1, 1, 0))
    api.on("GET", "/transcription/search", search)
    api.release()
    # One more round trip, so a late answer would have been applied by now.
    tab.page.evaluate("fetch('/categories').then(r => r.text())")
    expect_view(tab, {"a1"}, (1, 1, 0))


def test_rows_are_drawn_in_blocks_of_50(web):
    web.api.audios = [media(f"a{i}") for i in range(120)]
    web.open("transcription")
    shown = web.page.locator("#transcriptionShownInfo")
    for count in (50, 100, 120):
        expect(shown).to_have_text(f"{count} de 120 na tela")
        expect(web.rows).to_have_count(count)
        web.page.locator("#transcriptionMediaList").evaluate(
            "list => { list.scrollTop = list.scrollHeight; }"
        )
    expect(web.page.locator(".yd-list-sentinel")).to_have_count(0)
    # Counters and selection cover the whole list, not only the drawn rows.
    expect(web.page.locator("#transcribedCountAll")).to_have_text("(120)")
