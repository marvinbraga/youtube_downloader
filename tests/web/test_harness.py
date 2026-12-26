"""The guarantees the other web tests rely on."""

import asyncio
import base64
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests.web.support import VENDOR, PlaywrightError, media, vendor_bytes


@pytest.mark.parametrize("name, integrity", [(v[0], v[2]) for v in VENDOR.values()])
def test_vendored_file_matches_the_published_hash(name, integrity):
    algorithm, expected = integrity.split("-", 1)
    digest = hashlib.new(algorithm, vendor_bytes(name)).digest()
    assert base64.b64encode(digest).decode() == expected


def test_browser_cannot_reach_a_local_server(browser):
    """Without interception, a request to localhost still goes nowhere."""
    hits = []

    class Recorder(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    context = browser.new_context()
    try:
        with pytest.raises(PlaywrightError, match="ERR_PROXY_CONNECTION_FAILED"):
            context.new_page().goto(f"http://localhost:{server.server_port}/")
    finally:
        context.close()
        server.shutdown()
        server.server_close()
    assert hits == []


def test_unmocked_request_is_aborted_and_recorded(web):
    web.api.audios = [media("a1")]
    web.open("transcription")
    web.action("start", "a1").click()  # nobody mocked the POST
    web.page.wait_for_function(
        "document.querySelector('#toastBody').textContent !== ''"
    )
    assert web.api.unexpected == ["POST /audio/transcribe {}"]
    web.api.unexpected.clear()  # expected here; the fixture would fail the test


@pytest.fixture
def loop_in_main_thread(web):
    """Fixtures run in the main thread, with the browser already open."""
    return asyncio.run(asyncio.sleep(0, "ok"))


def test_browser_does_not_block_asyncio_in_the_main_thread(loop_in_main_thread):
    assert loop_in_main_thread == "ok"
