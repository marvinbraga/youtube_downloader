"""Status poller and "Cancelar fila". The page clock is driven by the test."""

from tests.web.support import HOLD, Reply, WebClient, ended, expect, media, ref

POLL_MS = 4000
CANCEL = ("POST", "/transcription/queue/cancel")


def open_with_clock(web: WebClient) -> None:
    web.page.clock.install()
    web.open("transcription")


def poll(web: WebClient) -> None:
    """Advance to the next tick and wait for its answer to be applied."""
    with (
        web.page.expect_response("**/audio/list"),
        web.page.expect_response("**/video/list-downloads"),
    ):
        web.page.clock.run_for(POLL_MS)


def set_status(web: WebClient, media_id: str, status: str, **extra) -> None:
    item = web.api.media("audio", media_id)
    item |= {"transcription_status": status, **extra}


def status_of(web: WebClient, media_id: str):
    return web.row(media_id).locator(".js-tx-status")


def test_poller_follows_a_media_until_it_ends(web):
    web.api.audios = [media("a1", transcription_status="queued")]
    open_with_clock(web)
    expect(status_of(web, "a1")).to_have_text("Aguardando")

    set_status(web, "a1", "started")
    poll(web)
    expect(status_of(web, "a1")).to_have_text("Em andamento")

    set_status(web, "a1", "ended")
    poll(web)
    expect(status_of(web, "a1")).to_have_text("Transcrito")
    expect(web.toast).to_have_text("Transcrição concluída.")
    expect(web.page.locator("#transcribedCountYes")).to_have_text("(1)")

    # Nothing left in progress: no more requests.
    requests = len(web.api.sent("GET", "/audio/list"))
    web.page.clock.run_for(POLL_MS * 3)
    assert len(web.api.sent("GET", "/audio/list")) == requests


def test_poller_reports_a_failure_with_its_reason(web):
    web.api.audios = [media("a1", "Aula", transcription_status="started")]
    open_with_clock(web)
    set_status(web, "a1", "error", transcription_error="Áudio mudo")
    poll(web)
    expect(web.toast).to_have_text('Falha na transcrição de "Aula".')
    expect(web.row("a1").locator(".js-tx-error")).to_contain_text("Áudio mudo")


def test_poller_updates_a_media_that_is_not_drawn_yet(web):
    web.api.audios = [media(f"a{i}") for i in range(80)]
    set_status(web, "a70", "started")
    open_with_clock(web)
    expect(web.rows).to_have_count(50)
    expect(web.row("a70")).to_have_count(0)

    set_status(web, "a70", "ended")
    poll(web)
    expect(web.toast).to_have_text("Transcrição concluída.")
    expect(web.page.locator("#transcribedCountYes")).to_have_text("(1)")
    web.page.locator("#transcriptionMediaList").evaluate(
        "list => { list.scrollTop = list.scrollHeight; }"
    )
    expect(status_of(web, "a70")).to_have_text("Transcrito")


def test_poller_stops_outside_the_tab(web):
    web.api.audios = [media("a1", transcription_status="queued")]
    open_with_clock(web)
    expect(status_of(web, "a1")).to_have_text("Aguardando")
    web.go("albums")
    requests = len(web.api.sent("GET", "/audio/list"))
    web.page.clock.run_for(POLL_MS * 3)
    assert len(web.api.sent("GET", "/audio/list")) == requests


def send_batch(web: WebClient, *ids: str) -> None:
    """Send ``ids`` as a batch; the fake server puts them in the queue."""

    def batch(call):
        for item in call.body["items"]:
            set_status(web, item["file_id"], "queued")
        return {"submitted": call.body["items"], "skipped": [], "failed": []}

    web.api.on("POST", "/audio/transcribe/batch", batch)
    for media_id in ids:
        web.row(media_id).locator(".js-tx-select").check()
    web.page.locator("#transcribeSelectedBtn").click()
    web.modal("transcribeConfirmModal").locator("#transcribeConfirmBtn").click()
    expect(web.page.locator("#transcriptionBatchResult")).to_be_visible()


def test_batch_is_announced_once_when_all_of_it_ends(web):
    web.api.audios = [media("a1"), media("a2"), media("a3")]
    open_with_clock(web)
    send_batch(web, "a1", "a2", "a3")
    before = web.toast.text_content()

    set_status(web, "a1", "ended")
    set_status(web, "a2", "error")
    poll(web)
    expect(status_of(web, "a2")).to_have_text("Falhou")
    assert web.toast.text_content() == before

    set_status(web, "a3", "ended")
    poll(web)
    expect(web.toast).to_have_text("Lote encerrado: 2 concluídas, 1 com falha.")


def retranscribe(web: WebClient, media_id: str) -> None:
    def transcribe(call):
        set_status(web, call.body["file_id"], "queued")
        return {"status": "processing"}

    web.api.on("POST", "/audio/transcribe", transcribe)
    web.action("start", media_id).click()
    web.modal("transcribeConfirmModal").locator("#transcribeConfirmBtn").click()
    expect(status_of(web, media_id)).to_have_text("Aguardando")


def test_retranscription_is_announced_without_claiming_success(web):
    """The server goes back to "ended" even if the new version fails."""
    web.api.audios = [ended("a1")]
    open_with_clock(web)
    retranscribe(web, "a1")
    set_status(web, "a1", "ended")
    poll(web)
    expect(web.toast).to_have_text("Retranscrição finalizada.")


# --- Cancelar fila ---


def cancel_queue(web: WebClient, keep: str = ""):
    """The endpoint as the server does it; ``keep`` had just started."""

    def handler(_):
        cancelled = 0
        for item in web.api.audios:
            if item["transcription_status"] != "queued":
                continue
            if item["id"] == keep:
                item["transcription_status"] = "started"
                continue
            has_text = item["transcription_path"]
            item["transcription_status"] = "ended" if has_text else "none"
            cancelled += 1
        return {"cancelled": cancelled}

    return handler


def button(web: WebClient):
    return web.page.locator("#cancelTranscriptionQueueBtn")


def confirm_cancel(web: WebClient) -> None:
    button(web).click()
    web.modal("cancelQueueModal").locator("#confirmCancelQueueBtn").click()


def test_cancel_button_counts_the_whole_queue(web):
    web.api.audios = [media("a1"), media("a2", transcription_status="started")]
    open_with_clock(web)
    expect(status_of(web, "a2")).to_have_text("Em andamento")
    expect(button(web)).to_be_hidden()  # nothing waiting

    set_status(web, "a1", "queued")
    web.api.audios.append(media("a3", transcription_status="queued"))
    web.page.locator("#refreshTranscriptionListBtn").click()
    expect(button(web)).to_have_text("Cancelar fila (2)")
    web.page.locator("label[for=transcribedFilterYes]").click()
    expect(web.rows).to_have_count(0)
    expect(button(web)).to_have_text("Cancelar fila (2)")


def test_cancel_queue_asks_first_and_shows_the_result(web):
    web.api.audios = [
        media("a1", transcription_status="queued"),
        media("a2", transcription_status="queued"),
        media("a3", transcription_status="started"),
    ]
    web.api.on(*CANCEL, cancel_queue(web))
    open_with_clock(web)
    button(web).click()
    modal = web.modal("cancelQueueModal")
    expect(modal).to_contain_text("2 itens que aguardam na fila serão cancelados")
    expect(modal).to_contain_text("A transcrição em andamento continua")
    expect(modal).to_contain_text("Os textos já existentes são mantidos")
    web.close_modal("cancelQueueModal")
    assert web.api.sent(*CANCEL) == []

    confirm_cancel(web)
    expect(web.toast).to_have_text("2 itens cancelados da fila.")
    expect(status_of(web, "a1")).to_have_text("Não transcrito")
    expect(status_of(web, "a3")).to_have_text("Em andamento")
    expect(button(web)).to_be_hidden()
    assert [c.body for c in web.api.sent(*CANCEL)] == [None]


def test_cancel_queue_is_sent_once(web):
    web.api.audios = [media("a1", transcription_status="queued")]
    web.api.on(*CANCEL, lambda _: HOLD)
    open_with_clock(web)
    button(web).click()
    web.modal("cancelQueueModal").locator("#confirmCancelQueueBtn").dblclick(
        no_wait_after=True, force=True
    )
    expect(button(web)).to_be_visible()
    expect(button(web)).to_be_disabled()
    web.api.on(*CANCEL, cancel_queue(web))
    web.api.release()
    expect(web.toast).to_have_text("1 item cancelado da fila.")
    assert len(web.api.sent(*CANCEL)) == 1


def test_cancel_queue_error_keeps_the_queue(web):
    web.api.audios = [media("a1", transcription_status="queued")]
    web.api.on(*CANCEL, Reply({"detail": "Fila indisponível"}, 500))
    open_with_clock(web)
    confirm_cancel(web)
    expect(web.toast).to_have_text("Fila indisponível")
    expect(button(web)).to_have_text("Cancelar fila (1)")
    expect(button(web)).to_be_enabled()


def test_cancelled_items_do_not_count_as_finished(web):
    """A cancelled retranscription returns to "ended", but did not finish."""
    web.api.audios = [ended("old"), media("a1"), media("a2")]
    web.api.on(*CANCEL, cancel_queue(web, keep="a2"))
    open_with_clock(web)
    retranscribe(web, "old")
    send_batch(web, "a1", "a2")
    confirm_cancel(web)
    expect(web.toast).to_have_text("2 itens cancelados da fila.")
    expect(status_of(web, "old")).to_have_text("Transcrito")

    # a2 had started in the meantime and still belongs to the batch.
    set_status(web, "a2", "ended")
    poll(web)
    expect(web.toast).to_have_text("Lote encerrado: 1 concluída, 0 com falha.")
    [call] = web.api.sent("POST", "/audio/transcribe/batch")
    assert call.body["items"] == [ref("a1", "audio"), ref("a2", "audio")]
