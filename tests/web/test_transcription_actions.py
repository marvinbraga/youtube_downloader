"""What each button of the Transcrições tab sends to the API."""

import pytest

from tests.web.support import Reply, WebClient, ended, expect, media, ref

QUEUED = {"status": "processing"}
OPTIONS = {"provider": "groq", "language": "pt"}


def queue_media(api):
    """POST /audio/transcribe that behaves like the server."""

    def handler(call):
        item = api.media(call.body["media_type"], call.body["file_id"])
        item |= {"transcription_status": "queued", "transcription_error": None}
        return QUEUED

    return handler


def queue_batch(api):
    def handler(call):
        for item in call.body["items"]:
            target = api.media(item["media_type"], item["file_id"])
            target["transcription_status"] = "queued"
        return {"submitted": call.body["items"], "skipped": [], "failed": []}

    return handler


def confirm(web: WebClient) -> None:
    web.modal("transcribeConfirmModal").locator("#transcribeConfirmBtn").click()


def test_transcribe_sends_the_chosen_options(web):
    web.api.videos = [media("v1")]
    web.api.on("POST", "/audio/transcribe", queue_media(web.api))
    web.open("transcription")
    web.page.select_option("#transcriptionProvider", "openai")
    web.page.select_option("#transcriptionLanguage", "en")
    web.action("start", "v1", "video").click()
    expect(web.row("v1", "video").locator(".js-tx-status")).to_have_text("Aguardando")
    expect(web.toast).to_have_text("Adicionado à fila de transcrição.")
    assert [c.body for c in web.api.sent("POST", "/audio/transcribe")] == [
        {**ref("v1", "video"), "provider": "openai", "language": "en"}
    ]


def test_retranscription_asks_first_and_sends_overwrite(web):
    web.api.audios = [ended("a1")]
    web.api.on("POST", "/audio/transcribe", queue_media(web.api))
    web.open("transcription")

    web.action("start", "a1").click()
    expect(web.modal("transcribeConfirmModal")).to_contain_text("será substituída")
    web.close_modal("transcribeConfirmModal")
    assert web.api.sent("POST", "/audio/transcribe") == []

    web.action("start", "a1").click()
    confirm(web)
    expect(web.row("a1").locator(".js-tx-status")).to_have_text("Aguardando")
    assert [c.body for c in web.api.sent("POST", "/audio/transcribe")] == [
        {**ref("a1", "audio"), **OPTIONS, "overwrite": True}
    ]


def test_failure_shows_the_reason_and_can_be_retried(web):
    web.api.audios = [
        media("a1", transcription_status="error", transcription_error="Áudio mudo"),
        media("a2", transcription_status="error"),
        media("a3"),
    ]
    web.api.on("POST", "/audio/transcribe", queue_media(web.api))
    web.open("transcription")
    reason = web.row("a1").locator(".js-tx-error")
    expect(reason).to_have_text("Motivo da falha: Áudio mudo")
    expect(web.row("a2").locator(".js-tx-error")).to_contain_text(
        "Motivo não registrado"
    )
    expect(web.row("a3").locator(".js-tx-error")).to_be_hidden()

    retry = web.action("start", "a1")
    expect(retry).to_have_text("Tentar novamente")
    retry.click()
    expect(reason).to_be_hidden()
    expect(web.row("a1").locator(".js-tx-status")).to_have_text("Aguardando")
    assert [c.body for c in web.api.sent("POST", "/audio/transcribe")] == [
        {**ref("a1", "audio"), **OPTIONS}
    ]


def test_refused_request_leaves_the_row_ready_to_retry(web):
    web.api.audios = [media("a1")]
    web.api.on("POST", "/audio/transcribe", Reply({"detail": "Sem espaço"}, 507))
    web.open("transcription")
    web.action("start", "a1").click()
    expect(web.toast).to_have_text("Sem espaço")
    expect(web.row("a1").locator(".js-tx-status")).to_have_text("Não transcrito")
    expect(web.action("start", "a1")).to_be_enabled()


@pytest.fixture
def mixed(web: WebClient) -> WebClient:
    """One media in each status."""
    web.api.audios = [
        media("new"),
        ended("done"),
        media("waiting", transcription_status="queued"),
    ]
    web.api.videos = [
        media("failed", transcription_status="error"),
        media("running", transcription_status="started"),
        ended("done2"),
    ]
    return web


def test_batch_sends_only_eligible_media(mixed):
    mixed.open("transcription")
    api, page = mixed.api, mixed.page
    api.on("POST", "/audio/transcribe/batch", queue_batch(api))
    page.locator("#transcriptionSelectAll").check()
    expect(page.locator("#transcriptionSelectionInfo")).to_have_text("6 selecionadas")
    button = page.locator("#transcribeSelectedBtn")
    expect(button).to_contain_text("(2)")

    button.click()
    modal = mixed.modal("transcribeConfirmModal")
    expect(modal).to_contain_text("2 mídias serão enviadas")
    expect(modal).to_contain_text("4 selecionadas ficam de fora")
    mixed.close_modal("transcribeConfirmModal")
    assert api.sent("POST", "/audio/transcribe/batch") == []

    button.click()
    confirm(mixed)
    expect(page.locator("#transcriptionBatchResult")).to_contain_text(
        "Enviadas: 2 · Puladas: 0 · Falhas: 0"
    )
    [call] = api.sent("POST", "/audio/transcribe/batch")
    items = call.body.pop("items")
    assert sorted(i["file_id"] for i in items) == ["failed", "new"]
    assert ref("failed", "video") in items and ref("new", "audio") in items
    assert call.body == OPTIONS


def test_batch_reports_skipped_and_failed_items(web):
    web.api.audios = [media("a1", "Um"), media("a2", "Dois"), media("a3", "Três")]
    answer = {
        "submitted": [ref("a1", "audio")],
        "skipped": [ref("a2", "audio")],
        "failed": [{**ref("a3", "audio"), "detail": "Arquivo ausente"}],
    }

    def batch(_):
        web.api.media("audio", "a1")["transcription_status"] = "queued"
        web.api.media("audio", "a2")["transcription_status"] = "ended"
        return answer

    web.api.on("POST", "/audio/transcribe/batch", batch)
    web.open("transcription")
    web.page.locator("#transcriptionSelectAll").check()
    web.page.locator("#transcribeSelectedBtn").click()
    confirm(web)
    result = web.page.locator("#transcriptionBatchResult")
    expect(result).to_contain_text("Enviadas: 1 · Puladas: 1 · Falhas: 1")
    result.locator("summary").click()
    expect(result.locator("li")).to_have_text("Três: Arquivo ausente")
    # The skipped one is reloaded; only the failed one stays selected.
    expect(web.row("a2").locator(".js-tx-status")).to_have_text("Transcrito")
    expect(web.page.locator("#transcriptionSelectionInfo")).to_have_text(
        "1 selecionada"
    )
    expect(web.row("a3").locator(".js-tx-select")).to_be_checked()


@pytest.mark.parametrize(
    "selected, expected",
    [
        ([], [ref("done", "audio"), ref("done2", "video")]),
        ([("done2", "video"), ("new", "audio")], [ref("done2", "video")]),
    ],
    ids=["all filtered", "selection"],
)
def test_zip_has_only_transcribed_media(mixed, selected, expected):
    mixed.open("transcription")
    zip_file = Reply("conteúdo do zip", content_type="application/zip")
    mixed.api.on("POST", "/transcription/download", zip_file)
    for media_id, media_type in selected:
        mixed.row(media_id, media_type).locator(".js-tx-select").check()
    button = mixed.page.locator("#downloadTranscriptionsZipBtn")
    expect(button).to_contain_text(f"({len(expected)})")
    button.click()
    assert mixed.downloads(1) == [
        {"name": "transcricoes.zip", "text": "conteúdo do zip"}
    ]
    [call] = mixed.api.sent("POST", "/transcription/download")
    assert sorted(call.body["items"], key=lambda i: i["file_id"]) == expected


def test_zip_without_files_shows_an_error(mixed):
    mixed.open("transcription")
    mixed.api.on("POST", "/transcription/download", Reply({"detail": "nada"}, 404))
    mixed.page.locator("#downloadTranscriptionsZipBtn").click()
    expect(mixed.toast).to_contain_text("Nenhum arquivo de transcrição")
    expect(mixed.page.locator("#downloadTranscriptionsZipBtn")).to_be_enabled()


@pytest.fixture
def twins(web: WebClient) -> WebClient:
    """An audio and a video with the same id."""
    web.api.audios = [ended("same", "O áudio")]
    web.api.videos = [ended("same", "O vídeo")]
    web.api.texts = {
        ("audio", "same"): "texto do áudio",
        ("video", "same"): "texto do vídeo",
    }
    return web


@pytest.mark.parametrize(
    "media_type, text", [("audio", "texto do áudio"), ("video", "texto do vídeo")]
)
def test_same_id_opens_and_downloads_the_right_text(twins, media_type, text):
    twins.open("transcription")
    twins.action("download", "same", media_type).click()
    [file] = twins.downloads(1)
    assert file["text"] == text
    twins.action("view", "same", media_type).click()
    expect(twins.modal("transcriptionModal")).to_contain_text(text)


def test_same_id_changes_only_the_right_media(twins):
    twins.open("transcription")
    api = twins.api
    api.on("POST", "/audio/transcribe", queue_media(api))
    twins.action("start", "same", "video").click()
    confirm(twins)
    status = {t: twins.row("same", t).locator(".js-tx-status") for t in api.assignments}
    expect(status["video"]).to_have_text("Aguardando")
    expect(status["audio"]).to_have_text("Transcrito")

    def delete(call):
        item = api.media(call.query["media_type"], "same")
        item |= {"transcription_status": "none", "transcription_path": None}
        return {"status": "success"}

    api.on("DELETE", "/audio/transcription/same", delete)
    twins.action("delete", "same", "audio").click()
    twins.modal("deleteModal").locator("#confirmDeleteBtn").click()
    expect(status["audio"]).to_have_text("Não transcrito")
    expect(status["video"]).to_have_text("Aguardando")
    [call] = api.sent("DELETE", "/audio/transcription/same")
    assert call.query == {"media_type": "audio"}


def test_same_id_is_selected_separately(twins):
    twins.open("transcription")
    twins.row("same", "video").locator(".js-tx-select").check()
    expect(twins.row("same", "audio").locator(".js-tx-select")).not_to_be_checked()
    expect(twins.page.locator("#transcriptionSelectionInfo")).to_have_text(
        "1 selecionada"
    )
