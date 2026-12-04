"""The page's modules in a browser without a kernel, for the tests of their logic."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from playwright.sync_api import Browser, Page, Route

from qoqpit.kernel.api.web import PAGE

ORIGIN = "http://page.test"
SUPPORT = PAGE.parents[2] / "tests" / "page_support.js"
BLANK = "<!doctype html><title>Unit tests</title>"


def answer(route: Route) -> None:
    path = route.request.url.removeprefix(ORIGIN)
    if path == "/":
        route.fulfill(body=BLANK, content_type="text/html")
    elif path == "/support.js":
        route.fulfill(path=SUPPORT, content_type="text/javascript")
    elif (PAGE / path.lstrip("/")).is_file():
        route.fulfill(path=PAGE / path.lstrip("/"), content_type="text/javascript")
    else:
        route.fulfill(status=404)


@contextmanager
def modules(browser: Browser) -> Iterator[Page]:
    """A blank page that imports the page's modules; the errors they raise fail the test."""
    context = browser.new_context()
    context.route(f"{ORIGIN}/**", answer)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{ORIGIN}/")
    yield page
    context.close()
    assert errors == []


def run(page: Page, body: str) -> Any:
    """Run `body` as an async function with the modules imported, and return its result."""
    return page.evaluate(
        f"""async () => {{
            const api = await import('/api.js');
            const sidebar = await import('/sidebar.js');
            const main = await import('/main-area.js');
            const terminal = await import('/terminal.js');
            const support = await import('/support.js');
            const {{ fakeKernel, fakeSidebar, fakeTerminalView, settle }} = support;
            {body}
        }}"""
    )
