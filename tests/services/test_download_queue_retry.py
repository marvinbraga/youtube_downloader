"""End-to-end retry behaviour of the real DownloadQueue + AudioDownloadManager.

Only the yt-dlp boundary (``_execute_ydl_download``) and the storage upload
hook are faked. The queue, the manager's DB writes and the album cleanup run
for real against the per-test SQLite database from ``conftest.py``.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from yt_dlp.utils import DownloadError

import app.services.managers as managers
from app.db.database import get_db_context, init_db
from app.db.models import Audio, Folder
from app.db.repositories import AudioRepository
from app.services.album_cleanup import cleanup_album_error_tracks
from app.services.download_queue import DownloadQueue, DownloadStatus, DownloadTask
from app.services.managers import AudioDownloadManager

AUDIO_ID = "dQw4w9WgXcQ"
URL = f"https://www.youtube.com/watch?v={AUDIO_ID}"
FOLDER_ID = "album-retry-1"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def audio_dir(tmp_path, monkeypatch) -> Path:
    """Keep the manager away from the real ``downloads/audio`` tree."""
    target = tmp_path / "downloads" / "audio"
    target.mkdir(parents=True)
    monkeypatch.setattr(managers, "AUDIO_DIR", target)

    async def _no_upload(self, audio_id, local_filename, relative_path):
        return None

    monkeypatch.setattr(
        AudioDownloadManager, "_upload_to_storage_if_needed", _no_upload
    )
    return target


class FakeYtDlp:
    """Scripted replacement for ``AudioDownloadManager._execute_ydl_download``.

    ``outcomes`` is consumed in order: an Exception instance is raised, the
    string ``"ok"`` writes a fake .m4a and returns yt-dlp-like info.
    """

    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self, manager, url, ydl_opts, progress_data, audio_id, sse_manager):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(outcome, BaseException):
            raise outcome
        target = manager.download_dir / audio_id / "Song.webm"
        target.with_suffix(".m4a").write_bytes(b"fake-m4a")
        return {"info": {"title": "Song"}, "filename": str(target)}


def _install_fake(monkeypatch, fake: FakeYtDlp) -> None:
    def _patched(self, url, ydl_opts, progress_data, audio_id, sse_manager):
        return fake(self, url, ydl_opts, progress_data, audio_id, sse_manager)

    monkeypatch.setattr(AudioDownloadManager, "_execute_ydl_download", _patched)


async def _seed_audio(folder_id: str | None = FOLDER_ID) -> None:
    await init_db()
    async with get_db_context() as session:
        if folder_id:
            session.add(Folder(id=folder_id, name="Retry Album", kind="album"))
            await session.flush()
        await AudioRepository(session).create(
            Audio(
                id=AUDIO_ID,
                title="Song",
                name="Song.m4a",
                source="youtube",
                external_id=AUDIO_ID,
                youtube_id=AUDIO_ID,
                url=URL,
                download_status="downloading",
                download_progress=0,
                download_error="",
                folder_id=folder_id,
            )
        )


async def _db_status(audio_id: str = AUDIO_ID) -> str | None:
    async with get_db_context() as session:
        audio = await AudioRepository(session).get_by_id(audio_id)
        return None if audio is None else audio.download_status


async def _run_next(queue: DownloadQueue) -> None:
    """Start the next queued task and wait until its attempt finishes."""
    await queue._process_next_downloads()
    running = list(queue.active_downloads.values())
    assert running, "expected a download to be started"
    await asyncio.gather(*running)


def _new_queue(failures: list[tuple[DownloadTask, str]]) -> DownloadQueue:
    queue = DownloadQueue(max_concurrent_downloads=1)

    async def _failed(task: DownloadTask, error: str) -> None:
        failures.append((task, error))

    queue.on_download_failed = _failed
    return queue


async def _add_task(queue: DownloadQueue) -> DownloadTask:
    task_id = await queue.add_download(audio_id=AUDIO_ID, url=URL)
    task = queue.tasks[task_id]
    task.retry_delay = 0  # no real waiting in tests
    return task


# --------------------------------------------------------------------------
# DownloadTask retry bookkeeping
# --------------------------------------------------------------------------


def test_schedule_retry_uses_exponential_backoff():
    task = DownloadTask(id="t", audio_id="a", url=URL, retry_delay=5)
    delays = []
    for _ in range(3):
        before = datetime.now()
        task.schedule_retry()
        delays.append(round((task.next_retry_at - before).total_seconds()))
    assert delays == [5, 10, 20]
    assert task.status == DownloadStatus.RETRYING
    assert task.retry_count == 3


def test_should_retry_now_waits_for_backoff_and_allows_last_retry():
    task = DownloadTask(id="t", audio_id="a", url=URL, max_retries=1)
    task.schedule_retry()  # retry_count == max_retries: the last retry
    task.next_retry_at = datetime.now() + timedelta(seconds=60)
    assert task.should_retry_now() is False
    task.next_retry_at = datetime.now() - timedelta(seconds=1)
    assert task.should_retry_now() is True


def test_can_retry_depends_on_remaining_attempts_not_status():
    task = DownloadTask(id="t", audio_id="a", url=URL, max_retries=2)
    task.status = DownloadStatus.DOWNLOADING
    assert task.can_retry() is True
    task.retry_count = 2
    assert task.can_retry() is False


# --------------------------------------------------------------------------
# Queue + manager + DB
# --------------------------------------------------------------------------


@pytest.mark.anyio
async def test_failure_schedules_retry_and_db_is_not_error(audio_dir, monkeypatch):
    await _seed_audio()
    _install_fake(monkeypatch, FakeYtDlp([DownloadError("HTTP Error 403")]))
    failures: list = []
    queue = _new_queue(failures)
    task = await _add_task(queue)

    await _run_next(queue)

    assert task.status == DownloadStatus.RETRYING
    assert task.retry_count == 1
    assert task.next_retry_at is not None
    assert await _db_status() == "downloading"
    assert failures == []  # a pending retry is not a failure
    # The album cleanup must treat the track as still in progress.
    assert await cleanup_album_error_tracks(FOLDER_ID) == 0
    assert await _db_status() == "downloading"


@pytest.mark.anyio
async def test_retry_succeeds_after_transient_failure(audio_dir, monkeypatch):
    await _seed_audio()
    fake = FakeYtDlp([DownloadError("temporary"), "ok"])
    _install_fake(monkeypatch, fake)
    failures: list = []
    queue = _new_queue(failures)
    task = await _add_task(queue)

    await _run_next(queue)
    assert task.status == DownloadStatus.RETRYING

    await queue._check_retries()
    assert task.status == DownloadStatus.QUEUED
    await _run_next(queue)

    assert fake.calls == 2
    assert task.status == DownloadStatus.COMPLETED
    assert failures == []
    assert await _db_status() == "ready"


@pytest.mark.anyio
async def test_retry_not_requeued_before_backoff_elapses(audio_dir, monkeypatch):
    await _seed_audio()
    _install_fake(monkeypatch, FakeYtDlp([DownloadError("temporary")]))
    queue = _new_queue([])
    task = await _add_task(queue)
    task.retry_delay = 60

    await _run_next(queue)
    await queue._check_retries()

    assert task.status == DownloadStatus.RETRYING
    assert await _db_status() == "downloading"


@pytest.mark.anyio
async def test_retries_exhausted_marks_error_then_cleanup_removes(
    audio_dir, monkeypatch
):
    await _seed_audio()
    fake = FakeYtDlp([DownloadError(f"fail {n}") for n in range(10)])
    _install_fake(monkeypatch, fake)
    failures: list = []
    queue = _new_queue(failures)
    task = await _add_task(queue)

    await _run_next(queue)
    while task.status == DownloadStatus.RETRYING:
        assert await _db_status() == "downloading"
        await queue._check_retries()
        await _run_next(queue)

    assert fake.calls == task.max_retries + 1
    assert task.status == DownloadStatus.FAILED
    assert len(failures) == 1
    assert await _db_status() == "error"

    assert await cleanup_album_error_tracks(FOLDER_ID) == 1
    assert await _db_status() is None


@pytest.mark.anyio
async def test_permanent_value_error_is_not_retried(audio_dir, monkeypatch):
    await _seed_audio()
    fake = FakeYtDlp([ValueError("bad cookie configuration")])
    _install_fake(monkeypatch, fake)
    failures: list = []
    queue = _new_queue(failures)
    task = await _add_task(queue)

    await _run_next(queue)

    assert fake.calls == 1
    assert task.status == DownloadStatus.FAILED
    assert task.retry_count == 0
    assert len(failures) == 1
    assert await _db_status() == "error"


# --------------------------------------------------------------------------
# Cancel
# --------------------------------------------------------------------------


def _blocking_fake(monkeypatch) -> tuple[threading.Event, threading.Event]:
    started = threading.Event()
    release = threading.Event()

    def _patched(self, url, ydl_opts, progress_data, audio_id, sse_manager):
        started.set()
        release.wait(timeout=10)
        raise DownloadError("aborted")

    monkeypatch.setattr(AudioDownloadManager, "_execute_ydl_download", _patched)
    return started, release


async def _wait_for(event: threading.Event) -> None:
    for _ in range(200):
        if event.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("download never started")


@pytest.mark.anyio
async def test_cancel_active_download_does_not_raise(audio_dir, monkeypatch):
    await _seed_audio()
    started, release = _blocking_fake(monkeypatch)
    queue = DownloadQueue(max_concurrent_downloads=1)
    task = await _add_task(queue)
    await queue._process_next_downloads()
    try:
        await _wait_for(started)
        assert await queue.cancel_download(task.id) is True
    finally:
        release.set()

    assert task.status == DownloadStatus.CANCELLED
    assert task.id not in queue.active_downloads


@pytest.mark.anyio
async def test_cancel_endpoint_returns_200_for_active_download(audio_dir, monkeypatch):
    import app.uwtv.main as main
    from app.services.securities import verify_token

    await _seed_audio()
    started, release = _blocking_fake(monkeypatch)
    queue = DownloadQueue(max_concurrent_downloads=1)
    monkeypatch.setattr(main, "download_queue", queue)
    task = await _add_task(queue)
    await queue._process_next_downloads()

    main.app.dependency_overrides[verify_token] = lambda: {"sub": "test"}
    try:
        await _wait_for(started)
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as http:
            resp = await http.post(f"/downloads/queue/cancel/{task.id}")
    finally:
        release.set()
        main.app.dependency_overrides.clear()

    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert task.status == DownloadStatus.CANCELLED
