"""Slug, ZIP, error messages and parser completeness for transcriptions."""

import asyncio
import sys
import types
import zipfile
from types import SimpleNamespace

import pytest

from app.services.transcription import parsers
from app.services.transcription.errors import describe_transcription_error
from app.services.transcription.export import (
    build_transcriptions_zip,
    slugify_file_name,
    transcription_slug,
)
from app.services.transcription.jobs import TranscriptionJobRegistry
from app.services.transcription.service import TranscriptionService

# Expected values produced by the real slugifyFileName (web_client/js/app.js).
SLUGS = [
    ("Áudio: Exemplo — Parte 1.m4a", "audio-exemplo-parte-1"),
    ("a.MP3", "a"),
    ("a.mp3.md", "a-mp3"),
    (".md", ""),
    ("", ""),
    (None, ""),
    ("???", ""),
    ("ÀÉ ½ ² Ⅷ x", "ae-1-2-2-viii-x"),
    ("İstanbul ΣΑΣ", "istanbul-σας"),
    ("日本語 テスト.webm", "日本語-テスト"),
    ("हिन्दी पाठ", "ह-न-द-प-ठ"),
    ("ﬁm_de_ano", "fim-de-ano"),
    ("--a--b--", "a-b"),
    ("x.md\n", "x-md"),
    ("ſ.oggſ", "s-oggs"),
    ("ß ẞ", "ß-ß"),
    ("Ø đ ł ñ ç", "ø-đ-ł-n-c"),
]


@pytest.mark.parametrize("name,expected", SLUGS)
def test_slug_matches_web_client(name, expected):
    assert slugify_file_name(name) == expected


def test_slug_fallback_uses_safe_id():
    assert transcription_slug("???", "abc-1") == "transcription_abc-1"
    assert "/" not in transcription_slug("", "../../etc")


def test_zip_suffixes_never_collide(tmp_path):
    entries = []
    for index, slug in enumerate(["a", "a", "a-2", "a"]):
        path = tmp_path / f"{index}.md"
        path.write_text(str(index))
        entries.append((slug, path))
    archive, size = build_transcriptions_zip(entries, tmp_path)
    with archive, zipfile.ZipFile(archive) as zf:
        contents = {n: zf.read(n).decode() for n in zf.namelist()}
    assert contents == {"a.md": "0", "a-2.md": "1", "a-2-2.md": "2", "a-3.md": "3"}
    assert size > 0


def test_zip_ignores_files_outside_root(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    secret = tmp_path / "secret.md"
    secret.write_text("secret")
    (root / "link.md").symlink_to(secret)
    entries = [
        ("a", root / ".." / "secret.md"),
        ("b", root / "link.md"),
        ("c", root / "missing.md"),
        ("d", root),
    ]
    assert build_transcriptions_zip(entries, root) == (None, 0)


# ---------------------------------------------------------------------------
# Error messages
# ---------------------------------------------------------------------------


def test_error_message_is_short_single_line_without_traceback():
    text = describe_transcription_error(
        RuntimeError("falhou\n" + "x " * 400 + "\nTraceback (most recent call last):")
    )
    assert len(text) <= 300
    assert "\n" not in text and "Traceback" not in text
    assert text.startswith("falhou")


def test_error_message_without_text_uses_the_type():
    assert describe_transcription_error(TimeoutError()) == "TimeoutError"


@pytest.mark.parametrize(
    "message,secret",
    [
        ("Incorrect API key provided: abcd1234efgh.", "abcd1234efgh"),
        ("bad key gsk_AbCdEf123456", "AbCdEf123456"),
        ("bad key sk-proj-ab***yz", "ab***yz"),
        ("header Authorization: Bearer eyJhbGciOi.x.y", "eyJhbGciOi"),
        ("GET https://b.s3.aws.com/k?X-Amz-Signature=deadbeef 403", "deadbeef"),
        ("proxy http://user:hunter22@host/ failed", "hunter22"),
        ("rejected plain-env-value-123", "plain-env-value-123"),
    ],
)
def test_error_message_hides_secrets(monkeypatch, message, secret):
    monkeypatch.setenv("GROQ_API_KEY", "plain-env-value-123")
    assert secret not in describe_transcription_error(RuntimeError(message))


# ---------------------------------------------------------------------------
# Parsers: incomplete transcriptions
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_groq(monkeypatch):
    """Two 20-min parts; ``outcomes[part]`` is a text or an exception."""
    outcomes = {}

    class _Segment:
        def __init__(self, length):
            self.length = length

        def __len__(self):
            return self.length

        def __getitem__(self, item):
            return _Segment(1)

        def export(self, format):
            return SimpleNamespace(read=lambda: b"mp3")

    def create(file, **_kwargs):
        outcome = outcomes[int(file.name.rsplit("_", 1)[1].split(".")[0])]
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)

    client = SimpleNamespace(
        audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create))
    )
    monkeypatch.setitem(
        sys.modules, "groq", types.SimpleNamespace(Groq=lambda api_key: client)
    )
    monkeypatch.setitem(
        sys.modules,
        "pydub",
        types.SimpleNamespace(
            AudioSegment=SimpleNamespace(
                from_file=lambda _path: _Segment(2 * 20 * 60 * 1000)
            )
        ),
    )
    monkeypatch.setattr(parsers.time, "sleep", lambda _s: None)
    return outcomes


def _parse(strict):
    parser = parsers.TranscriptionFactory.get_instance(
        parsers.TranscriptionProvider.GROQ, api_key="k", lang="pt", strict=strict
    )
    blob = SimpleNamespace(path="a.m4a", source="a.m4a")
    return [doc.page_content for doc in parser.lazy_parse(blob)]


def test_groq_lost_part_fails_only_in_strict_mode(fake_groq):
    fake_groq.update({0: "um", 1: RuntimeError("rate limit")})
    assert _parse(strict=False) == ["um"]
    with pytest.raises(RuntimeError, match="rate limit"):
        _parse(strict=True)


def test_groq_total_failure_reports_the_reason(fake_groq):
    fake_groq.update({0: RuntimeError("rate limit"), 1: RuntimeError("rate limit")})
    with pytest.raises(RuntimeError, match="rate limit"):
        _parse(strict=False)


@pytest.mark.parametrize(
    "duration,parts,complete",
    [("1200.4", 1, True), ("1500", 1, False), ("1500", 2, True), ("30", 1, True)],
)
def test_openai_part_count(monkeypatch, duration, parts, complete):
    import pydub.utils

    monkeypatch.setattr(
        pydub.utils, "mediainfo_json", lambda _p: {"format": {"duration": duration}}
    )
    if complete:
        TranscriptionService._ensure_all_parts([{}] * parts, "a.m4a")
    else:
        with pytest.raises(RuntimeError, match="incompleta"):
            TranscriptionService._ensure_all_parts([{}] * parts, "a.m4a")


# ---------------------------------------------------------------------------
# Job registry
# ---------------------------------------------------------------------------


def test_registry_allows_one_active_job_per_media():
    registry = TranscriptionJobRegistry()
    job = registry.claim(("audio", "x"))
    assert registry.claim(("audio", "x")) is None
    assert registry.claim(("video", "x")) is not None
    assert asyncio.run(registry.cancel(("audio", "x"))) is True
    assert job.cancelled
    newer = registry.claim(("audio", "x"))
    registry.release(job)  # the old worker must not free the newer job
    assert newer is not None and registry.claim(("audio", "x")) is None


def test_registry_cancel_waits_for_the_worker_critical_section():
    registry = TranscriptionJobRegistry()
    job = registry.claim(("audio", "x"))

    async def scenario():
        job.lock.acquire()
        task = asyncio.create_task(registry.cancel(job.key))
        await asyncio.sleep(0.05)
        assert not task.done()
        job.finished = True
        job.lock.release()
        return await task

    assert asyncio.run(scenario()) is False
    assert not job.cancelled
