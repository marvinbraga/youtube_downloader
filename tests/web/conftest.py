"""Browser fixtures for the web client tests.

Playwright's sync API keeps an event loop running in the thread that uses it,
which breaks ``asyncio.run`` and ``TestClient`` in other tests of the same
process. So it lives in a thread of its own: the fixtures and the body of every
test that asks for ``web`` run there, and the main thread never sees the loop.
Other fixtures run in the main thread: they may fill ``web.api``, but only the
test itself can open or touch the page.

The autouse fixtures of ``tests/conftest.py`` still apply. They only patch the
app (temporary database, environment), which these tests do not touch.
"""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from tests.web.support import PAGE_PROBES, FakeApi, PlaywrightError, WebClient, expect

REQUIRED = os.environ.get("WEB_TESTS_REQUIRED", "").lower() in ("1", "true", "yes")
# Second barrier behind the interception: even localhost goes to a dead proxy.
OFFLINE_ARGS = [
    "--proxy-server=http://127.0.0.1:9",
    "--proxy-bypass-list=<-loopback>",
]

_skip_reasons: set[str] = set()
_browser_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="playwright")


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    if "browser" not in pyfuncitem.fixturenames:
        return None
    arguments = {
        name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames
    }
    _browser_thread.submit(pyfuncitem.obj, **arguments).result()
    return True


@contextmanager
def _in_browser_thread(manager) -> Iterator:
    """Enter and leave a context manager in the browser thread."""
    value = _browser_thread.submit(manager.__enter__).result()
    try:
        yield value
    finally:
        _browser_thread.submit(manager.__exit__, None, None, None).result()


def _unavailable(reason: str) -> None:
    message = (
        f"Testes do web client não executados: {reason}. Instale um navegador com "
        "`uv run playwright install chromium` ou aponte um Chrome/Chromium com "
        "WEB_TEST_BROWSER=/caminho/do/executavel."
    )
    if REQUIRED:
        pytest.fail(message, pytrace=False)
    _skip_reasons.add(message)
    pytest.skip(message)


def pytest_terminal_summary(terminalreporter) -> None:
    """Say why once, even without ``-rs``."""
    for message in _skip_reasons:
        terminalreporter.write_line(message, yellow=True)


def _launch(playwright):
    """WEB_TEST_BROWSER, else Playwright's Chromium, else the installed Chrome."""
    path = os.environ.get("WEB_TEST_BROWSER")
    options = [{"executable_path": path}] if path else [{}, {"channel": "chrome"}]
    errors = []
    for option in options:
        try:
            return playwright.chromium.launch(args=OFFLINE_ARGS, **option)
        except PlaywrightError as error:
            errors.append(str(error).strip().splitlines()[0])
    raise RuntimeError("; ".join(errors))


@pytest.fixture(scope="session")
def browser():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _unavailable("o pacote playwright não está instalado (`uv sync`)")

    @contextmanager
    def running():
        with sync_playwright() as playwright:
            chromium = _launch(playwright)
            try:
                yield chromium
            finally:
                chromium.close()

    manager = _in_browser_thread(running())
    try:
        chromium = manager.__enter__()
    except RuntimeError as error:
        _unavailable(f"nenhum navegador disponível ({error})")
    yield chromium
    manager.__exit__(None, None, None)


@contextmanager
def _web_client(browser) -> Iterator[WebClient]:
    context = browser.new_context(
        viewport={"width": 1280, "height": 900},
        locale="pt-BR",
        timezone_id="America/Sao_Paulo",
        reduced_motion="reduce",
        service_workers="block",
    )
    expect.set_options(timeout=5000)
    context.set_default_timeout(5000)
    try:
        page = context.new_page()
        client = WebClient(page, FakeApi())
        problems = client.problems
        page.on("pageerror", lambda error: problems.append(f"erro de JS: {error}"))
        page.on(
            "dialog",
            lambda dialog: (
                problems.append(f"diálogo nativo: {dialog.message}"),
                dialog.dismiss(),
            ),
        )
        context.route("**/*", client.api.handle)
        page.add_init_script(PAGE_PROBES)
        yield client
        # Valid for every test, not only the XSS ones.
        if page.url != "about:blank":
            injected = page.evaluate("[window.__injected, window.__xss]")
            assert injected == [[], None], f"HTML injetado: {injected}"
        assert not client.api.unexpected, (
            f"requisições não mockadas: {client.api.unexpected}"
        )
        assert not problems, problems
    finally:
        context.close()


@pytest.fixture
def web(browser) -> Iterator[WebClient]:
    """The web client in a fresh context, with an empty ``web.api``."""
    with _in_browser_thread(_web_client(browser)) as client:
        yield client
