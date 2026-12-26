"""Fake API, page driver and sample data for the web client tests.

The page runs on ``http://localhost:8000`` because ``app.js`` hard-codes that
address, but nothing is served there: every request is answered from here. One
that nobody mocked is aborted and recorded, and the ``web`` fixture then fails
the test.
"""

import gzip
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import Locator, Page, Request, Route, expect
except ImportError:  # the ``browser`` fixture skips (or fails) with a clear message
    PlaywrightError = Locator = Page = Request = Route = expect = None  # type: ignore

HERE = Path(__file__).parent
WEB_CLIENT_DIR = Path(
    os.environ.get("WEB_CLIENT_DIR") or HERE.parents[1] / "web_client"
).resolve()
ORIGIN = "http://localhost:8000"
STATIC_TYPES = {".js": "text/javascript", ".css": "text/css"}

# URL -> (file, content type, SRI hash published for that version)
VENDOR = {
    "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css": (
        "bootstrap.min.css.gz",
        "text/css",
        "sha384-QWTKZyjpPEjISv5WaRU9OFeRpok6YctnYmDr5pNlyT2bRjXh0JMhjY6hW+ALEwIH",
    ),
    "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js": (
        "bootstrap.bundle.min.js.gz",
        "text/javascript",
        "sha384-YvpcrYf0tY3lHB60NNkmXc5s9fDVZLESaAA55NDzOxhy9GkcIdslK1eN7N6jIeHz",
    ),
    "https://code.jquery.com/jquery-3.7.1.min.js": (
        "jquery-3.7.1.min.js.gz",
        "text/javascript",
        "sha256-/JqT3SQfawRcv/BIHPThkBvs0OEvtFFmqPF/lYI/Cxo=",
    ),
}
# Purely visual: an empty stylesheet is enough.
BLANK_STYLES = (
    "https://fonts.googleapis.com/",
    "https://cdn.jsdelivr.net/npm/bootstrap-icons@",
)
# YouTube thumbnails are only recorded, never fetched.
THUMBNAILS = "https://i.ytimg.com/"

# Runs before app.js. Injected markup is remembered even if the page removes
# it right away, and downloads are recorded instead of saved.
PAGE_PROBES = """
window.__injected = [];
window.__downloads = [];
new MutationObserver((changes) => changes.forEach((change) => {
    change.addedNodes.forEach((node) => {
        if (node.nodeType !== 1) return;
        [node, ...node.querySelectorAll('*')].forEach((el) => {
            if (el.hasAttribute('onerror') || el.getAttribute('src') === 'x') {
                window.__injected.push(el.outerHTML);
            }
        });
    });
})).observe(document, { childList: true, subtree: true });
const click = HTMLAnchorElement.prototype.click;
HTMLAnchorElement.prototype.click = function () {
    if (!this.download) return click.call(this);
    const entry = { name: this.download };
    window.__downloads.push(entry);
    fetch(this.href).then((r) => r.text()).then((text) => { entry.text = text; });
};
"""


def vendor_bytes(name: str) -> bytes:
    return gzip.decompress((HERE / "vendor" / name).read_bytes())


@dataclass
class Call:
    method: str
    path: str
    query: dict[str, str]
    body: Any


@dataclass
class Reply:
    body: Any = None
    status: int = 200
    content_type: str = "application/json"


HOLD = object()  # returned by a handler: the answer waits for ``FakeApi.release``
Handler = Callable[[Call], Any]


@dataclass
class FakeApi:
    """In-memory backend. Reads come from the attributes; writes need ``on``."""

    audios: list[dict] = field(default_factory=list)
    videos: list[dict] = field(default_factory=list)
    albums: list[dict] = field(default_factory=list)
    folders: list[dict] = field(default_factory=list)
    trails: list[dict] = field(default_factory=list)
    categories: list[dict] = field(default_factory=list)
    assignments: dict[str, dict[str, list[str]]] = field(
        default_factory=lambda: {"audio": {}, "video": {}}
    )
    texts: dict[tuple[str, str], str] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    thumbnails: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    _handlers: dict[tuple[str, str], Handler] = field(default_factory=dict)
    _held: list[tuple[Any, Call]] = field(default_factory=list)

    def on(self, method: str, path: str, reply: Any) -> None:
        """Mock one endpoint. ``reply``: JSON body, ``Reply`` or ``f(call)``."""
        self._handlers[method, path] = reply if callable(reply) else lambda _: reply

    def sent(self, method: str, path: str) -> list[Call]:
        return [c for c in self.calls if (c.method, c.path) == (method, path)]

    def media(self, media_type: str, media_id: str) -> dict:
        items = self.audios if media_type == "audio" else self.videos
        return next(m for m in items if m["id"] == media_id)

    def release(self) -> None:
        """Answer the held requests with their (now replaced) handlers."""
        held, self._held = self._held, []
        for route, call in held:
            self._answer(route, call)

    # --- Interception ---

    def handle(self, route: "Route") -> None:
        request = route.request
        url = request.url
        if url.startswith(ORIGIN + "/"):
            return self._handle_local(route, request)
        if url in VENDOR:
            name, content_type, _ = VENDOR[url]
            return route.fulfill(body=vendor_bytes(name), content_type=content_type)
        if url.startswith(BLANK_STYLES):
            return route.fulfill(body="", content_type="text/css")
        if url.startswith(THUMBNAILS):
            self.thumbnails.append(url)
            return route.abort()
        self._reject(route, f"{request.method} {url}")

    def _reject(self, route: "Route", what: str) -> None:
        self.unexpected.append(what)
        route.abort()

    def _handle_local(self, route: "Route", request: "Request") -> None:
        parts = urlsplit(request.url)
        path = unquote(parts.path)
        if request.method == "GET" and path == "/":
            return route.fulfill(
                body=(WEB_CLIENT_DIR / "index.html").read_bytes(),
                content_type="text/html",
            )
        if request.method == "GET" and path.startswith("/static/"):
            file = (WEB_CLIENT_DIR / path.removeprefix("/static/")).resolve()
            if file.is_relative_to(WEB_CLIENT_DIR) and file.is_file():
                return route.fulfill(
                    body=file.read_bytes(), content_type=STATIC_TYPES[file.suffix]
                )
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        body = json.loads(request.post_data) if request.post_data else None
        call = Call(request.method, path, query, body)
        self.calls.append(call)
        self._answer(route, call)

    def _answer(self, route: "Route", call: Call) -> None:
        handler = self._handlers.get((call.method, call.path))
        reply = handler(call) if handler else self._default(call)
        if reply is HOLD:
            self._held.append((route, call))
            return
        if reply is None:
            return self._reject(route, f"{call.method} {call.path} {call.query}")
        if not isinstance(reply, Reply):
            reply = Reply(reply)
        is_json = reply.content_type == "application/json"
        route.fulfill(
            status=reply.status,
            content_type=reply.content_type,
            body=json.dumps(reply.body) if is_json else reply.body,
        )

    def _default(self, call: Call) -> Any:
        """Reads every tab makes on its own. ``None`` = not mocked."""
        path = call.path
        if (call.method, path) == ("POST", "/auth/token"):
            return {"access_token": "fake-token"}
        if call.method != "GET":
            return None
        simple = {
            "/audio/list": {"audio_files": self.audios},
            "/video/list-downloads": {"videos": self.videos},
            "/albums": self.albums,
            "/folders": self.folders + self.albums,
            "/folders/root": [f for f in self.folders if f["kind"] == "folder"],
            "/categories": self.categories,
            "/categories/assignments": self.assignments,
            "/categories/by-folder": {},
            "/trails": self.trails,
        }
        if path in simple:
            return simple[path]
        if path.startswith(("/audio/stream/", "/video/stream/")):
            return Reply({"detail": "sem mídia nos testes"}, 404)
        if match := re.fullmatch(r"/audio/transcription/(.+)", path, re.DOTALL):
            text = self.texts.get((call.query.get("media_type", ""), match[1]))
            if text is not None:
                return Reply(text, content_type="text/markdown")
        return None


class WebClient:
    """The page plus the few gestures most tests repeat."""

    def __init__(self, page: "Page", api: FakeApi):
        self.page = page
        self.api = api
        self.problems: list[str] = []
        self.toast = page.locator("#toastBody")
        self.rows = page.locator(".yd-transcription-row")

    def open(self, tab: str) -> None:
        """Load the page and go to ``tab`` (audio, video, folders...)."""
        self.page.goto(ORIGIN + "/")
        expect(self.page.locator("#authStatus")).to_have_text("Conectado")
        self.go(tab)

    def go(self, tab: str) -> None:
        self.page.locator(f"#{tab}-tab").click()
        expect(self.page.locator(f"#{tab}-pane")).to_be_visible()

    def row(self, media_id: str, media_type: str = "audio") -> "Locator":
        return self.page.locator(
            f'.yd-transcription-row[data-id="{media_id}"][data-type="{media_type}"]'
        )

    def action(self, name: str, media_id: str, media_type: str = "audio") -> "Locator":
        """Row button: view, download, start or delete."""
        return self.row(media_id, media_type).locator(f'[data-tx-action="{name}"]')

    def modal(self, element_id: str) -> "Locator":
        """An open modal; waits until it accepts clicks."""
        modal = self.page.locator(f"#{element_id}.show")
        expect(modal).to_be_visible()
        return modal

    def close_modal(self, element_id: str) -> None:
        self.modal(element_id).locator(".btn-close").first.click()
        expect(self.page.locator(f"#{element_id}")).to_be_hidden()

    def downloads(self, count: int) -> list[dict]:
        """The files the page tried to save, once ``count`` of them are ready."""
        self.page.wait_for_function(
            "n => window.__downloads.filter(d => 'text' in d).length >= n", arg=count
        )
        found = self.page.evaluate("window.__downloads")
        assert len(found) == count
        return found


def media(media_id: str, title: str | None = None, **extra: Any) -> dict:
    """One item of /audio/list or /video/list-downloads."""
    title = media_id if title is None else title
    item = {
        "id": media_id,
        "title": title,
        "name": f"{title}.m4a",
        "artist": "",
        "youtube_id": media_id,
        "url": "https://youtu.be/x",
        "keywords": [],
        "filesize": 1000,
        "duration": 90,
        "resolution": "720p",
        "modified_date": "2026-12-01T10:00:00",
        "download_status": "ready",
        "play_count": 0,
        "transcription_status": "none",
        "transcription_error": None,
        "transcription_path": None,
    }
    return item | extra


def ended(media_id: str, title: str | None = None, **extra: Any) -> dict:
    done = {"transcription_status": "ended", "transcription_path": f"{media_id}.md"}
    return media(media_id, title, **(done | extra))


def ref(media_id: str, media_type: str) -> dict:
    """How batch, zip and search identify a media."""
    return {"file_id": media_id, "media_type": media_type}
