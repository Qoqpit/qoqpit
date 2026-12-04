"""The page in a browser against a kernel with the fake harness: the sidebar, its events,
creating and ending a session, the themes, and reconnecting after a restart."""

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, BrowserContext, ConsoleMessage, Locator, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness, Takes
from tests.kernel import free_port
from tests.page import Served, served

SECOND = 1000


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


class Opened:
    """The page in a browser context of its own, with what it requested and reported."""

    def __init__(self, context: BrowserContext, address: str) -> None:
        self.context = context
        self.requests: list[str] = []
        self.errors: list[str] = []
        """Errors the page's code raised."""
        self.console: list[str] = []
        """Errors the browser reported, such as a connection that failed."""
        context.on("request", lambda request: self.requests.append(request.url))
        self.page = context.new_page()
        self.page.on("websocket", lambda socket: self.requests.append(socket.url))
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("console", self.reported)
        self.page.goto(address)
        expect(self.page.locator("body")).to_have_attribute("data-connection", "connected")

    def reported(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self.console.append(message.text)

    def row(self, name: str) -> Locator:
        return self.page.locator(".row", has_text=name)

    def close(self) -> None:
        self.context.close()
        assert self.errors == []


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    context = browser.new_context(color_scheme="light")
    opened = Opened(context, kernel.address)
    yield opened
    opened.close()


def test_a_session_is_created_and_ended_from_the_sidebar_over_the_api_only(
    opened: Opened, kernel: Served, tmp_path: Path
) -> None:
    page = opened.page
    expect(page.locator(".sessions .empty")).to_have_text("No sessions yet")

    page.click("#new-session")
    page.select_option("#create-dialog select[name=harness]", "fake")
    page.select_option("#create-dialog select[name=place]", "fake")
    model = page.locator("#create-dialog select[name=model]")
    expect(model).to_have_value('{"source":"own"}')
    expect(model.locator("optgroup")).to_have_attribute("label", "The harness's own login")
    expect(model.locator("option")).to_have_text(["Default model", "Fake small", "Fake large"])
    model.select_option(label="Fake large")
    page.fill("#create-dialog input[name=folder]", str(tmp_path))
    page.fill("#create-dialog input[name=name]", "Fix the login flow")
    page.click("#create-dialog button[type=submit]")

    row = page.locator(".row", has_text="Fix the login flow")
    expect(row).to_have_attribute("aria-current", "true")
    expect(row.locator(".row-facts")).to_have_text("IdleFakeFake placefake-large")
    (created,) = kernel.call("kernel.sessions.list")["sessions"]
    assert (created["source"], created["model"]) == ("own", "fake-large")
    expect(page.locator("#title")).to_have_text("Fix the login flow")
    expect(page.locator("#chat .chat-text")).to_have_attribute(
        "placeholder", "Message Fix the login flow"
    )

    row.hover()
    row.get_by_role("button", name="End Fix the login flow").click()
    expect(page.locator("#end-title")).to_have_text("End Fix the login flow?")
    page.click("#end-dialog button[type=submit]")
    expect(row.locator(".state")).to_have_text("Ended")
    assert kernel.call("kernel.sessions.list")["sessions"][0]["state"] == "ended"

    row.get_by_role("button", name="Remove Fix the login flow").click()
    expect(page.locator(".sessions .empty")).to_have_text("No sessions yet")
    expect(page.locator("#title")).to_have_text("Choose a session")

    origin = kernel.address.rstrip("/")
    api = {f"{origin}/api/v1", f"ws://{origin.removeprefix('http://')}/api/v1/ws"}
    static = {f"{origin}/{name}" for name in PAGE_FILES}
    assert set(opened.requests) <= api | static, set(opened.requests) - api - static
    assert opened.console == []


PAGE_FILES = (
    "",
    "theme.js",
    "tokens.css",
    "page.css",
    "app.js",
    "api.js",
    "sidebar.js",
    "main-area.js",
    "chat.css",
    "chat.js",
    "chat-model.js",
    "markdown.js",
    "vendor/marked.js",
    "appearance.js",
    "settings-store.js",
    "settings-window.js",
    "icons.js",
    "icon.svg",
)


def test_a_refused_creation_says_why_in_the_dialog(opened: Opened) -> None:
    page = opened.page
    page.click("#new-session")
    place = page.locator("#create-dialog select[name=place]")
    place.evaluate("(select) => select.add(new Option('Gone', 'gone'))")
    place.select_option("gone")
    page.fill("#create-dialog input[name=folder]", "/work")
    page.click("#create-dialog button[type=submit]")

    expect(page.locator("#create-dialog .error")).to_have_text("Unknown place")
    page.click("#create-dialog .cancel")
    expect(page.locator("#create-dialog")).not_to_be_visible()


def test_a_session_of_another_client_appears_within_a_second_and_its_state_follows(
    opened: Opened, kernel: Served, harness: FakeHarness
) -> None:
    page = opened.page
    page.evaluate("window.notReloaded = true")
    params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "From elsewhere"}
    created = kernel.call("kernel.sessions.create", params)

    row = page.locator(".row", has_text="From elsewhere")
    expect(row.locator(".dot")).to_have_attribute("data-state", "idle", timeout=SECOND)

    async def work() -> None:
        harness.session(created["id"]).play(Takes("Fix it"))

    kernel.run(work)
    expect(row.locator(".dot")).to_have_attribute("data-state", "working", timeout=SECOND)
    expect(row.locator(".state")).to_have_text("Working")
    assert page.evaluate("window.notReloaded") is True


def test_the_chosen_session_survives_a_reload(opened: Opened, kernel: Served) -> None:
    page = opened.page
    for name in ("First", "Second"):
        kernel.call(
            "kernel.sessions.create",
            {"harness": "fake", "place": "fake", "folder": "/w", "name": name},
        )
    page.locator(".row", has_text="Second").locator(".row-main").click()

    page.reload()

    expect(page.locator(".row[aria-current=true] .row-name")).to_have_text("Second")
    expect(page.locator("#title")).to_have_text("Second")


Scheme = Literal["light", "dark"]
WHITE, DARK_GREY = "rgb(255, 255, 255)", "rgb(30, 30, 30)"


@pytest.mark.parametrize(
    ("scheme", "choice", "drawn"),
    [
        ("light", None, ("light", WHITE)),
        ("dark", None, ("dark", DARK_GREY)),
        ("light", "dark", ("dark", DARK_GREY)),
        ("dark", "light", ("light", WHITE)),
    ],
)
def test_the_page_follows_the_system_theme_or_the_one_chosen(
    browser: Browser, kernel: Served, scheme: Scheme, choice: str | None, drawn: tuple[str, str]
) -> None:
    if choice is not None:
        kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": choice})
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    expect(page.locator("html")).to_have_attribute("data-theme", drawn[0])
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == drawn[1]
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", drawn[0])
    opened.close()


def test_after_a_restart_the_page_reconnects_and_shows_the_current_list(
    browser: Browser, tmp_path: Path
) -> None:
    data, port = tmp_path / "data", free_port()
    with served(data, port, FakeHarness()) as first:
        opened = Opened(browser.new_context(), first.address)
        page = opened.page
        params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "Before"}
        id = first.call("kernel.sessions.create", params)["id"]
        expect(opened.row("Before")).to_be_visible()

    expect(page.locator("#connection")).to_be_visible()
    expect(page.locator("#connection")).to_contain_text("cannot be reached")

    async def changed_while_away(kernel: Kernel) -> None:
        await kernel.call("kernel.sessions.rename", {"id": id, "name": "Renamed while away"})
        for _ in range(20):
            await kernel.call("kernel.ping")

    with served(data, port, FakeHarness(), changed_while_away) as second:
        expect(page.locator("#connection")).to_be_hidden(timeout=5 * SECOND)
        expect(opened.row("Renamed while away")).to_be_visible()
        expect(opened.row("Before")).to_have_count(0)
        params = {"harness": "fake", "place": "fake", "folder": "/work", "name": "After"}
        second.call("kernel.sessions.create", params)
        expect(opened.row("After")).to_be_visible(timeout=SECOND)
    opened.close()
