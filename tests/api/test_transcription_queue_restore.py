"""Queue restore after a restart: provider, language and order of each item.

A "restart" is simulated by dropping the in-memory jobs and calling
``recover_pending_transcriptions``. ``submit`` is captured; no provider is called.
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import app.db.database as database
import app.uwtv.main as main
from app.db.models import Audio, Video
from tests.api.library_helpers import seed, set_columns

MODELS = {"audio": Audio, "video": Video}
KINDS = pytest.mark.parametrize("kind", ["audio", "video"])
T0 = datetime(2026, 1, 1, 12, 0, 0)


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    monkeypatch.setattr(main, "DOWNLOADS_DIR", root)
    monkeypatch.setattr(main, "DEFAULT_TRANSCRIPTION_PROVIDER", "local")
    monkeypatch.setattr(main, "DEFAULT_TRANSCRIPTION_LANGUAGE", "xx")
    return root


@pytest.fixture
def tasks(monkeypatch):
    captured = []
    monkeypatch.setattr(main._transcription_executor, "submit", captured.append)
    return captured


@pytest.fixture
def ran(monkeypatch):
    """(file stem, provider, language) of every transcription executed."""
    calls = []

    def transcribe(file_path, provider, language, strict=False):
        calls.append((file_path.split("/")[-1][:-4], provider.value, language))
        return [SimpleNamespace(page_content="texto")]

    monkeypatch.setattr(main.TranscriptionService, "transcribe_audio", transcribe)
    return calls


def add(root, kind, media_id, **extra):
    path = f"{kind}/{media_id}.bin"
    (root / kind).mkdir(exist_ok=True)
    (root / path).write_bytes(b"media")
    seed(MODELS[kind](id=media_id, title=media_id, name=media_id, path=path, **extra))


def row(kind, media_id):
    async def _go():
        async with database.get_db_context() as session:
            return await session.get(MODELS[kind], media_id)

    return asyncio.run(_go())


def options(kind, media_id):
    item = row(kind, media_id)
    return (
        item.transcription_status,
        item.transcription_provider,
        item.transcription_language,
    )


def restart(tasks):
    tasks.clear()
    main._transcription_jobs.clear()
    return asyncio.run(main.recover_pending_transcriptions())


def run(tasks):
    for task in tasks:
        task()


def submit(client, kind, media_id, **body):
    resp = client.post(
        "/audio/transcribe", json={"file_id": media_id, "media_type": kind, **body}
    )
    assert resp.json()["status"] == "processing", resp.text


# ---------------------------------------------------------------------------
# Options are stored with "queued"
# ---------------------------------------------------------------------------


@KINDS
def test_single_submission_stores_options(client, downloads, tasks, kind):
    add(downloads, kind, "a")
    before = datetime.now()
    submit(client, kind, "a", provider="openai", language="en")
    assert options(kind, "a") == ("queued", "openai", "en")
    assert before <= row(kind, "a").transcription_queued_at <= datetime.now()


def test_batch_stores_options(client, downloads, tasks):
    add(downloads, "audio", "a")
    add(downloads, "video", "a")
    items = [{"file_id": "a", "media_type": k} for k in ("audio", "video")]
    resp = client.post(
        "/audio/transcribe/batch",
        json={"items": items, "provider": "fast", "language": "es"},
    )
    assert resp.json()["submitted"] == items
    assert options("audio", "a") == options("video", "a") == ("queued", "fast", "es")


@KINDS
def test_overwrite_replaces_options(client, downloads, tasks, ran, kind):
    add(downloads, kind, "a")
    submit(client, kind, "a", provider="openai", language="en")
    run(tasks)
    # The text on disk but unreferenced takes the write path that also sets the path.
    set_columns(MODELS[kind], "a", transcription_path="")
    submit(client, kind, "a", provider="fast", language="es", overwrite=True)
    assert options(kind, "a") == ("queued", "fast", "es")
    assert row(kind, "a").transcription_path == f"{kind}/a.md"


def test_options_are_not_exposed_in_the_lists(client, downloads, tasks):
    add(downloads, "audio", "a")
    submit(client, "audio", "a")
    listed = client.get("/audio/list").json()["audio_files"][0]
    assert not {
        "transcription_provider",
        "transcription_language",
        "transcription_queued_at",
    } & set(listed)


# ---------------------------------------------------------------------------
# Restart
# ---------------------------------------------------------------------------


def test_restart_uses_each_items_options_and_order(client, downloads, tasks, ran):
    sent = [
        ("video", "v1", "openai", "en"),
        ("audio", "z", "fast", "es"),
        ("video", "v0", "groq", "fr"),
        ("audio", "b", "openai", "pt"),
    ]
    for kind, media_id, provider, language in sent:
        add(downloads, kind, media_id)
    for kind, media_id, provider, language in sent:
        submit(client, kind, media_id, provider=provider, language=language)
    # Editing an item (e.g. moving it to a folder) must not change its turn.
    set_columns(Video, "v1", modified_date=datetime.now() + timedelta(days=1))
    before = [vars(row(kind, i)).copy() for kind, i, *_ in sent]

    assert restart(tasks) == 4
    assert restart(tasks) == 4  # second restart before anything ran

    after = [vars(row(kind, i)).copy() for kind, i, *_ in sent]
    for old, new in zip(before, after):
        old.pop("_sa_instance_state")
        new.pop("_sa_instance_state")
    assert after == before

    run(tasks)
    assert ran == [(i, provider, language) for _, i, provider, language in sent]
    assert {row(kind, i).transcription_status for kind, i, *_ in sent} == {"ended"}


def test_items_submitted_after_a_restart_go_last(client, downloads, tasks, ran):
    for media_id in ("c", "b", "a"):
        add(downloads, "audio", media_id)
    submit(client, "audio", "c")
    submit(client, "audio", "b")
    restart(tasks)
    submit(client, "audio", "a")
    restart(tasks)
    run(tasks)
    assert [call[0] for call in ran] == ["c", "b", "a"]


@KINDS
@pytest.mark.parametrize(
    "provider,language,expected",
    [
        (None, None, ("local", "xx")),
        ("", "", ("local", "xx")),
        ("extinto", "en", ("local", "en")),
        ("openai", None, ("openai", "xx")),
    ],
)
def test_restart_falls_back_to_defaults(
    client, downloads, tasks, ran, kind, provider, language, expected
):
    add(
        downloads,
        kind,
        "a",
        transcription_status="queued",
        transcription_provider=provider,
        transcription_language=language,
    )
    assert restart(tasks) == 1
    assert options(kind, "a") == ("queued", provider, language)
    run(tasks)
    assert ran == [("a", *expected)]


def test_rows_without_queued_at_use_modified_date(client, downloads, tasks, ran):
    queued = {"transcription_status": "queued"}
    add(downloads, "audio", "third", modified_date=T0 + timedelta(hours=2), **queued)
    add(downloads, "audio", "first", modified_date=T0, **queued)
    add(downloads, "video", "second", modified_date=T0 + timedelta(hours=1), **queued)
    add(downloads, "audio", "new")
    submit(client, "audio", "new", provider="fast")
    restart(tasks)
    restart(tasks)
    run(tasks)
    assert [call[0] for call in ran] == ["first", "second", "third", "new"]


@KINDS
def test_cancel_after_restart(client, downloads, tasks, ran, kind):
    add(downloads, kind, "a")
    submit(client, kind, "a", provider="openai")
    restart(tasks)
    assert client.post("/transcription/queue/cancel").json() == {"cancelled": 1}
    run(tasks)
    assert ran == []
    assert row(kind, "a").transcription_status == "none"
    assert restart(tasks) == 0
