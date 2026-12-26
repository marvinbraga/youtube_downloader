"""Transcription API: error reason, overwrite, batch and ZIP download.

Workers never run on the real executor: ``submit`` is captured and each task is
run by the test, with a fake ``transcribe_audio`` (no provider is called).
"""

import asyncio
import io
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.db.database as database
import app.uwtv.main as main
from app.db.models import Audio, Video
from app.services.transcription.errors import INTERRUPTED_MESSAGE, NO_CONTENT_MESSAGE
from tests.api.library_helpers import seed, set_columns

MODELS = {"audio": Audio, "video": Video}
OLD = "transcrição antiga"
NEW = "transcrição nova"
KINDS = pytest.mark.parametrize("kind", ["audio", "video"])


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    (root / "audio").mkdir(parents=True)
    (root / "videos").mkdir()
    monkeypatch.setattr(main, "DOWNLOADS_DIR", root)
    monkeypatch.setattr(main, "AUDIO_DIR", root / "audio")
    return root


@pytest.fixture
def tasks(monkeypatch):
    captured = []
    monkeypatch.setattr(main._transcription_executor, "submit", captured.append)
    return captured


@pytest.fixture
def provider(monkeypatch):
    """Fake provider: set ``result`` (text, list, exception) and ``during``."""
    state = SimpleNamespace(result=NEW, during=None, strict=None)

    def transcribe(file_path, provider, language, strict=False):
        state.strict = strict
        if state.during:
            state.during()
        if isinstance(state.result, Exception):
            raise state.result
        if state.result is None:
            return []
        return [SimpleNamespace(page_content=state.result)]

    monkeypatch.setattr(main.TranscriptionService, "transcribe_audio", transcribe)
    return state


def rel(kind, media_id, suffix):
    folder = "audio" if kind == "audio" else "videos"
    return f"{folder}/{media_id}/media{suffix}"


def add(root, kind, media_id="m1", *, status="none", old=None, name=None, **extra):
    """Seed a row with its media file and, with ``old``, a registered ``.md``."""
    media = root / rel(kind, media_id, ".bin")
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(b"media")
    if old is not None:
        (root / rel(kind, media_id, ".md")).write_text(old, encoding="utf-8")
    values = dict(
        id=media_id,
        title=media_id,
        name=name if name is not None else media_id,
        path=rel(kind, media_id, ".bin"),
        transcription_status=status,
        transcription_path=rel(kind, media_id, ".md") if old is not None else "",
    )
    values.update(extra)
    seed(MODELS[kind](**values))


def row(kind, media_id="m1"):
    async def _go():
        async with database.get_db_context() as session:
            item = await session.get(MODELS[kind], media_id)
            return (
                item.transcription_status,
                item.transcription_path or "",
                item.transcription_error,
            )

    return asyncio.run(_go())


def files(root, kind, media_id="m1"):
    """Everything besides the media itself: also catches leftover temp files."""
    folder = (root / rel(kind, media_id, "")).parent
    return {
        p.name: p.read_text(encoding="utf-8")
        for p in folder.iterdir()
        if p.suffix != ".bin"
    }


def post(client, kind, media_id="m1", **body):
    resp = client.post(
        "/audio/transcribe",
        json={"file_id": media_id, "media_type": kind, **body},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def assert_old_kept(root, kind):
    assert row(kind) == ("ended", rel(kind, "m1", ".md"), None)
    assert files(root, kind) == {"media.md": OLD}


# ---------------------------------------------------------------------------
# Overwrite
# ---------------------------------------------------------------------------


@KINDS
def test_overwrite_replaces_only_on_success(client, downloads, tasks, provider, kind):
    add(downloads, kind, status="ended", old=OLD)

    assert post(client, kind)["status"] == "success"
    assert tasks == []

    assert post(client, kind, overwrite=True)["status"] == "processing"
    assert row(kind)[0] == "queued"
    seen = {}

    def during():
        seen["row"] = row(kind)
        seen["files"] = files(downloads, kind)
        # The old version stays readable and reading it does not end the job.
        seen["text"] = client.get("/audio/transcription/m1").text

    provider.during = during
    tasks.pop()()

    assert seen["row"][0] == "started"
    assert seen["files"] == {"media.md": OLD}
    assert seen["text"] == OLD
    assert provider.strict is True
    assert row(kind) == ("ended", rel(kind, "m1", ".md"), None)
    assert files(downloads, kind) == {"media.md": NEW}


@KINDS
@pytest.mark.parametrize("result", [RuntimeError("boom"), None, "  \n"])
def test_failed_overwrite_keeps_old(client, downloads, tasks, provider, kind, result):
    add(downloads, kind, status="ended", old=OLD)
    post(client, kind, overwrite=True)
    provider.result = result
    tasks.pop()()
    assert_old_kept(downloads, kind)


def test_failure_while_swapping_file_keeps_old(
    client, downloads, tasks, provider, monkeypatch
):
    add(downloads, "audio", status="ended", old=OLD)
    post(client, "audio", overwrite=True)

    def broken_save(_docs, path):
        open(path, "w").write("parcial")
        assert not path.endswith(".md")
        raise OSError("disco cheio")

    monkeypatch.setattr(main.TranscriptionService, "save_transcription", broken_save)
    tasks.pop()()
    assert_old_kept(downloads, "audio")


@KINDS
def test_cancel_queued_overwrite_keeps_old(client, downloads, tasks, provider, kind):
    add(downloads, kind, status="ended", old=OLD)
    post(client, kind, overwrite=True)
    resp = client.delete("/audio/transcription/m1", params={"media_type": kind})
    assert resp.status_code == 200
    assert resp.json()["previous_status"] == "queued"
    assert_old_kept(downloads, kind)

    provider.during = lambda: pytest.fail("cancelled job must not run")
    tasks.pop()()
    assert_old_kept(downloads, kind)


@KINDS
@pytest.mark.parametrize("result", [NEW, RuntimeError("boom")])
def test_cancel_running_overwrite_keeps_old(
    client, downloads, tasks, provider, kind, result
):
    add(downloads, kind, status="ended", old=OLD)
    post(client, kind, overwrite=True)
    provider.result = result
    provider.during = lambda: client.delete(
        "/audio/transcription/m1", params={"media_type": kind}
    )
    tasks.pop()()
    assert_old_kept(downloads, kind)


def test_cancelled_worker_does_not_touch_a_newer_job(
    client, downloads, tasks, provider
):
    add(downloads, "audio", status="ended", old=OLD)
    post(client, "audio", overwrite=True)
    old_task = tasks.pop()

    def cancel_and_resubmit():
        client.delete("/audio/transcription/m1")
        assert post(client, "audio", overwrite=True)["status"] == "processing"

    provider.result = "resultado do job cancelado"
    provider.during = cancel_and_resubmit
    old_task()
    assert row("audio")[0] == "queued"
    assert files(downloads, "audio") == {"media.md": OLD}

    provider.result, provider.during = NEW, None
    tasks.pop()()
    assert files(downloads, "audio") == {"media.md": NEW}


def test_cancel_arriving_after_completion_keeps_result(
    client, downloads, tasks, provider, monkeypatch
):
    add(downloads, "audio", status="ended", old=OLD)
    post(client, "audio", overwrite=True)
    task = tasks.pop()
    real_cancel = main._transcription_jobs.cancel

    async def finish_then_cancel(key):
        await asyncio.to_thread(task)
        return await real_cancel(key)

    monkeypatch.setattr(main._transcription_jobs, "cancel", finish_then_cancel)
    resp = client.delete("/audio/transcription/m1")
    assert resp.status_code == 200
    assert "concluída" in resp.json()["message"]
    assert row("audio")[0] == "ended"
    assert files(downloads, "audio") == {"media.md": NEW}


def test_overwrite_does_not_duplicate_job_in_progress(client, downloads, tasks):
    add(downloads, "audio", status="ended", old=OLD)
    post(client, "audio", overwrite=True)
    again = post(client, "audio", overwrite=True)
    assert again["status"] == "processing"
    assert len(tasks) == 1


def test_overwrite_registers_unreferenced_file(client, downloads, tasks, provider):
    add(downloads, "audio", old=OLD, transcription_path="")
    post(client, "audio", overwrite=True)
    provider.result = RuntimeError("boom")
    tasks.pop()()
    assert_old_kept(downloads, "audio")


def test_submit_failure_keeps_old(downloads, client, monkeypatch):
    add(downloads, "audio", status="ended", old=OLD)

    def refuse(_task):
        raise RuntimeError("cannot schedule new futures after shutdown")

    monkeypatch.setattr(main._transcription_executor, "submit", refuse)
    resp = client.post("/audio/transcribe", json={"file_id": "m1", "overwrite": True})
    assert resp.status_code == 500
    assert_old_kept(downloads, "audio")


@KINDS
@pytest.mark.parametrize("status", ["queued", "started"])
def test_restart_restores_old(client, downloads, tasks, kind, status):
    add(downloads, kind, status=status, old=OLD)
    assert asyncio.run(main.recover_pending_transcriptions()) == 0
    assert tasks == []
    assert_old_kept(downloads, kind)


@KINDS
def test_restart_without_old_file(client, downloads, tasks, kind):
    add(downloads, kind, "s1", status="started")
    add(downloads, kind, "q1", status="queued")
    assert asyncio.run(main.recover_pending_transcriptions()) == 1
    assert row(kind, "s1") == ("error", "", INTERRUPTED_MESSAGE)
    assert row(kind, "q1") == ("queued", "", None)


def test_restart_does_not_download_s3_media_at_startup(
    client, downloads, tasks, monkeypatch
):
    storage = AsyncMock()
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    add(downloads, "audio", status="queued", storage_backend="s3", s3_key="k")
    assert asyncio.run(main.recover_pending_transcriptions()) == 1
    assert len(tasks) == 1
    storage.download_to_temp.assert_not_awaited()


# ---------------------------------------------------------------------------
# First transcription, cancel/delete, error reason
# ---------------------------------------------------------------------------


@KINDS
def test_error_reason_is_listed_and_cleared_on_retry(
    client, downloads, tasks, provider, kind
):
    url, key = {
        "audio": ("/audio/list", "audio_files"),
        "video": ("/video/list-downloads", "videos"),
    }[kind]

    def listed():
        return client.get(url).json()[key][0]["transcription_error"]

    add(downloads, kind)
    assert listed() is None
    post(client, kind)
    provider.result = RuntimeError("Invalid API key: gsk_abcdef123456")
    tasks.pop()()
    assert row(kind)[0] == "error"
    assert "Invalid API key" in listed()
    assert "abcdef123456" not in listed()

    assert post(client, kind)["status"] == "processing"
    assert listed() is None
    provider.result = None
    tasks.pop()()
    assert listed() == NO_CONTENT_MESSAGE
    assert files(downloads, kind) == {}
    assert provider.strict is False


@KINDS
def test_cancel_first_transcription_leaves_nothing(
    client, downloads, tasks, provider, kind
):
    add(downloads, kind)
    post(client, kind)
    provider.during = lambda: client.delete("/audio/transcription/m1")
    tasks.pop()()
    assert row(kind) == ("none", "", None)
    assert files(downloads, kind) == {}


def test_delete_ended_still_removes_file(client, downloads):
    add(downloads, "audio", status="ended", old=OLD)
    assert client.delete("/audio/transcription/m1").status_code == 200
    assert row("audio") == ("none", "", None)
    assert files(downloads, "audio") == {}


def test_media_deleted_while_transcribing(client, downloads, tasks, provider):
    add(downloads, "audio")
    post(client, "audio")
    provider.during = lambda: _delete_row("audio")
    tasks.pop()()
    assert files(downloads, "audio") == {}


def _delete_row(kind):
    async def _go():
        async with database.get_db_context() as session:
            await session.delete(await session.get(MODELS[kind], "m1"))

    asyncio.run(_go())


def test_media_type_separates_colliding_ids(client, downloads, tasks, provider):
    add(downloads, "audio", status="ended", old=OLD)
    add(downloads, "video")
    assert post(client, "video")["status"] == "processing"
    tasks.pop()()
    assert files(downloads, "audio") == {"media.md": OLD}
    assert files(downloads, "video") == {"media.md": NEW}

    client.delete("/audio/transcription/m1", params={"media_type": "video"})
    assert row("audio")[0] == "ended"
    assert row("video")[0] == "none"


def test_explicit_media_type_never_searches_disk(client, downloads, monkeypatch):
    add(downloads, "audio")
    find = AsyncMock()
    monkeypatch.setattr(main.TranscriptionService, "find_audio_file", find)
    resp = client.post(
        "/audio/transcribe", json={"file_id": "m1", "media_type": "video"}
    )
    assert resp.status_code == 404
    find.assert_not_awaited()


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------


def item(media_id, kind="audio"):
    return {"file_id": media_id, "media_type": kind}


def test_batch_sorts_items_and_isolates_failures(client, downloads, tasks, monkeypatch):
    storage = AsyncMock()
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    find = AsyncMock()
    monkeypatch.setattr(main.TranscriptionService, "find_audio_file", find)
    s3 = {"storage_backend": "s3", "s3_key": "k"}

    add(downloads, "audio", "new")
    add(downloads, "video", "new")
    add(downloads, "audio", "done", status="ended", old=OLD, **s3)
    add(downloads, "video", "running", status="started", **s3)
    add(downloads, "audio", "ondisk", old=OLD, transcription_path="", **s3)
    add(downloads, "audio", "pending", path="")
    add(downloads, "audio", "boom")
    real_enqueue = main.enqueue_transcription

    async def flaky(file_id, **kwargs):
        if file_id == "boom":
            raise RuntimeError("falha gsk_abcdef123456")
        return await real_enqueue(file_id, **kwargs)

    monkeypatch.setattr(main, "enqueue_transcription", flaky)
    resp = client.post(
        "/audio/transcribe/batch",
        json={
            "items": [
                item("boom"),
                item("new"),
                item("new", "video"),
                item("new"),
                item("done"),
                item("running", "video"),
                item("ondisk"),
                item("pending"),
                item("missing"),
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["submitted"] == [item("new"), item("new", "video")]
    assert data["skipped"] == [
        item("new"),
        item("done"),
        item("running", "video"),
        item("ondisk"),
    ]
    assert [f["file_id"] for f in data["failed"]] == ["boom", "pending", "missing"]
    assert all(f["detail"] and f["media_type"] == "audio" for f in data["failed"])
    assert "abcdef" not in data["failed"][0]["detail"]
    assert len(tasks) == 2
    storage.download_to_temp.assert_not_awaited()
    find.assert_not_awaited()


def test_batch_downloads_s3_media_in_the_worker(
    client, downloads, tasks, provider, monkeypatch, tmp_path
):
    temp_media = tmp_path / "s3-media.bin"
    temp_media.write_bytes(b"x")
    storage = AsyncMock()
    storage.download_to_temp = AsyncMock(return_value=temp_media)
    monkeypatch.setattr(main, "get_storage", lambda: storage)
    add(downloads, "audio", storage_backend="s3", s3_key="k")

    resp = client.post("/audio/transcribe/batch", json={"items": [item("m1")]})
    assert resp.json()["submitted"] == [item("m1")]
    storage.download_to_temp.assert_not_awaited()
    tasks.pop()()
    storage.download_to_temp.assert_awaited_once_with("k")
    assert files(downloads, "audio") == {"media.md": NEW}
    assert not temp_media.exists()


@pytest.mark.parametrize("url", ["/audio/transcribe/batch", "/transcription/download"])
def test_item_list_limits(client, url):
    assert client.post(url, json={"items": []}).status_code == 422
    too_many = [item(str(i)) for i in range(2001)]
    assert client.post(url, json={"items": too_many}).status_code == 422
    assert client.post(url, json={"items": [item("x", "image")]}).status_code == 422


@pytest.mark.parametrize("url", ["/audio/transcribe/batch", "/transcription/download"])
def test_new_routes_require_auth(raw_client, url):
    resp = raw_client.post(url, json={"items": [item("x")]})
    assert resp.status_code in (401, 403)


# ---------------------------------------------------------------------------
# ZIP
# ---------------------------------------------------------------------------


def test_zip_download(client, downloads):
    add(downloads, "audio", "a", status="ended", old="A", name="Áudio: Um.m4a")
    add(downloads, "video", "a", status="ended", old="V", name="Audio um.mp4")
    add(downloads, "audio", "b", status="ended", old="B", name="???")
    add(downloads, "audio", "none")
    (downloads.parent / "secret.md").write_text("secret")
    add(
        downloads,
        "audio",
        "evil",
        status="ended",
        transcription_path="../secret.md",
    )
    resp = client.post(
        "/transcription/download",
        json={
            "items": [
                item("a"),
                item("a", "video"),
                item("a"),
                item("b"),
                item("none"),
                item("evil"),
                item("missing"),
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"
    assert 'filename="transcricoes.zip"' in resp.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        assert {n: zf.read(n).decode() for n in zf.namelist()} == {
            "audio-um.md": "A",
            "audio-um-2.md": "V",
            "transcription_b.md": "B",
        }


def test_zip_without_transcriptions_is_404(client, downloads):
    add(downloads, "audio", "none")
    set_columns(Audio, "none", transcription_status="ended")
    resp = client.post(
        "/transcription/download", json={"items": [item("none"), item("missing")]}
    )
    assert resp.status_code == 404


def test_get_with_media_type_does_not_mix_colliding_ids(client, downloads):
    add(downloads, "audio", status="ended", old="texto do áudio")
    add(downloads, "video", status="ended", old="texto do vídeo")
    url = "/audio/transcription/m1"

    assert client.get(url, params={"media_type": "audio"}).text == "texto do áudio"
    assert client.get(url, params={"media_type": "video"}).text == "texto do vídeo"
    assert client.get(url).text == "texto do áudio"


def test_get_with_media_type_does_not_fall_back_to_the_other(client, downloads):
    add(downloads, "audio", status="ended", old="texto do áudio")
    add(downloads, "video")

    resp = client.get("/audio/transcription/m1", params={"media_type": "video"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Cancel the whole queue
# ---------------------------------------------------------------------------


def test_cancel_queue_keeps_running_job_and_old_text(
    client, downloads, tasks, provider
):
    add(downloads, "audio", "running")
    add(downloads, "audio", "waiting")
    add(downloads, "video", "m1", status="ended", old=OLD)
    add(downloads, "audio", "done", status="ended", old="pronto")
    post(client, "audio", "running")
    post(client, "audio", "waiting")
    post(client, "video", overwrite=True)

    def during():
        provider.during = None
        resp = client.post("/transcription/queue/cancel")
        assert resp.json() == {"cancelled": 2}

    provider.during = during
    for task in tasks:
        task()

    assert row("audio", "running")[0] == "ended"
    assert files(downloads, "audio", "running") == {"media.md": NEW}
    assert row("audio", "waiting") == ("none", "", None)
    assert files(downloads, "audio", "waiting") == {}
    assert_old_kept(downloads, "video")
    assert row("audio", "done")[0] == "ended"


def test_cancelled_item_can_be_queued_again(client, downloads, tasks, provider):
    add(downloads, "audio")
    post(client, "audio")
    assert client.post("/transcription/queue/cancel").json() == {"cancelled": 1}
    assert client.post("/transcription/queue/cancel").json() == {"cancelled": 0}

    post(client, "audio")
    for task in tasks:
        task()
    assert row("audio")[0] == "ended"
    assert len(tasks) == 2


def test_cancel_queue_requires_auth(raw_client):
    assert raw_client.post("/transcription/queue/cancel").status_code in (401, 403)
