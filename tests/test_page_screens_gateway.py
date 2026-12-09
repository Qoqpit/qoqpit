"""The page opened through an authenticating gateway, as through Ona's address: the plugins'
screens, whose sandboxed frames send no credentials, load and connect, the Tasks tab among
them with nothing of the other lists in the sidebar under it, and the note's frames, its
pictures and its editor load nothing the gateway refuses. Screenshots go to the folder
`QOQPIT_SHOTS` names."""

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, FrameLocator, Locator, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.screens import FAKE_FILES
from tests.gateway import COOKIE, SIGNED_IN, Gateway, gateway
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served, show_sidebar
from tests.plugin_folders import manifest, write_guide_examples, write_plugin
from tests.sessions import create
from tests.test_note_pdf import PICTURE
from tests.test_page_screens import SCREEN
from tests.test_page_tasks import tasks
from tests.test_session_worktrees import sample_repo
from tests.test_tasks import issues_file, prepare_tasks

SECOND = 1000
NOTE = (
    "<h1>Login screens</h1><p>The login, drawn and pictured.</p>"
    f"<figure><img src='{PICTURE}' alt='A dot' width='48'></figure>"
    "<svg viewBox='0 0 40 20' width='160' aria-label='Two shapes'><rect x='1' y='1' "
    "width='18' height='18'/><circle cx='30' cy='10' r='8'/></svg>"
)
Scheme = Literal["light", "dark"]


@pytest.fixture
def behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Served, Gateway]]:
    """A kernel with the Tasks plugin listing tasks, the guide's example, the fake screen
    with a module of its own and a note with pictures, opened only through the gateway."""
    issues_file(tmp_path, monkeypatch)
    data = tmp_path / "data"
    write_guide_examples(data / "plugins")
    fake = manifest("fake", static='"web"') + SCREEN.format(
        id="fake", title="Fake", place="session"
    )
    write_plugin(
        data / "plugins",
        "fake",
        {"plugin.toml": fake} | {f"web/{n}": t for n, t in FAKE_FILES.items()},
    )

    async def prepare(kernel: Kernel) -> None:
        await prepare_tasks(kernel, await sample_repo(tmp_path))
        planner = await create(kernel, name="Planner")
        params = {"title": "Login screens", "content": NOTE, "session": planner["id"]}
        await kernel.call("kernel.notes.create", params)

    port = free_port()
    with (
        served(
            data, free_port(), FakeHarness(), prepare, browser_origin=f"http://127.0.0.1:{port}"
        ) as kernel,
        gateway(port, kernel.port) as gate,
    ):
        yield kernel, gate


def through(browser: Browser, gate: Gateway, scheme: Scheme = "light", width: int = 1280) -> Opened:
    """The page in a browser signed in to the gateway, opened through it."""
    context = browser.new_context(color_scheme=scheme, viewport={"width": width, "height": 760})
    context.add_cookies(
        [{"name": COOKIE, "value": SIGNED_IN, "url": gate.address, "sameSite": "Lax"}]
    )
    return Opened(context, gate.address)


def connected(gate: Gateway, shown: Locator) -> None:
    """`shown`, drawn by a screen once it connected, is visible; else the gateway refused
    what the screen's frame asked for."""
    try:
        expect(shown).to_be_visible(timeout=12 * SECOND)
    except AssertionError as error:
        raise AssertionError(f"the screen did not connect; refused: {gate.refused}") from error


def task_rows(frame: FrameLocator) -> Locator:
    return frame.get_by_role("list", name="GitHub tasks").get_by_role("listitem")


def assert_sidebar_lists_nothing(page: Page, tab: str = "Tasks") -> None:
    expect(page.locator(".screen-tab", has_text=tab)).to_have_attribute("aria-current", "page")
    for other in ("#show-sessions", "#open-notes"):
        expect(page.locator(other)).not_to_have_attribute("aria-current", "page")
    for part in ("#sessions", "#note-list", "#places", ".side-head"):
        expect(page.locator(part).first).to_be_hidden()
    expect(page.locator("#open-settings")).to_be_visible()


def test_screens_notes_pictures_and_the_editor_load_through_the_gateway(
    browser: Browser, behind: tuple[Served, Gateway]
) -> None:
    _kernel, gate = behind
    opened = through(browser, gate)
    page = opened.page
    try:
        frame = tasks(page)
        connected(gate, task_rows(frame).filter(has_text="Review work 1"))
        expect(frame.locator("body")).to_have_css("margin", "0px")
        assert_sidebar_lists_nothing(page)
        expect(page.locator("#title")).to_have_text("Tasks")

        page.locator("#open-notes").click()
        expect(page.locator("#note-list")).to_be_visible()
        page.locator(".screen-tab", has_text="Overview").click()
        connected(
            gate,
            page.frame_locator("#screen iframe:visible").get_by_role(
                "button", name="Planner: idle"
            ),
        )
        assert_sidebar_lists_nothing(page, "Overview")

        page.locator("#show-sessions").click()
        expect(page.locator("#sessions")).to_be_visible()
        opened.row("Planner").locator(".row-main").click()
        view_button(page, "Fake").click()
        view = page.frame_locator(".screen-view:visible iframe")
        connected(gate, view.get_by_text(re.compile(r"^Shown by \S+")))
        expect(view.locator("body")).to_have_css("background-color", "rgb(255, 255, 255)")

        notes = page.get_by_role("navigation", name="Notes")
        notes.get_by_role("button", name="Login screens").click()
        note = page.frame_locator("#note iframe")
        picture = note.get_by_role("img", name="A dot")
        expect(picture).to_be_visible()
        assert picture.evaluate("(image) => image.naturalWidth") == 1
        picture.click()
        viewer = page.get_by_role("dialog", name="Picture")
        expect(viewer).to_be_visible()
        expect(viewer.locator(".picture-viewer-image")).to_have_js_property("complete", value=True)
        page.keyboard.press("Escape")
        expect(viewer).to_be_hidden()

        page.locator("#note").get_by_role("button", name="Edit", exact=True).click()
        editing = page.frame_locator("#note .note-edit-frame")
        expect(editing.locator("body[contenteditable=true]")).to_contain_text("The login, drawn")
        expect(editing.get_by_role("img", name="A dot")).to_have_js_property(
            "naturalWidth", value=1
        )

        assert gate.refused == []
        # Why: Playwright reading the note's frames, which run no script, is reported as such.
        sandboxed = "because the document's frame is sandboxed"
        assert [line for line in opened.console if sandboxed not in line] == []
    finally:
        opened.close()


@pytest.mark.parametrize(
    ("scheme", "width"), [("light", 1280), ("dark", 1280), ("light", 390), ("dark", 390)]
)
def test_the_tasks_tab_through_the_gateway_in_both_themes_and_widths(
    browser: Browser, behind: tuple[Served, Gateway], scheme: Scheme, width: int, tmp_path: Path
) -> None:
    _kernel, gate = behind
    opened = through(browser, gate, scheme, width)
    page = opened.page
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    narrow = width < 600
    try:
        if narrow:
            show_sidebar(page)
        frame = tasks(page)
        connected(gate, task_rows(frame).filter(has_text="Review work 1"))
        expect(task_rows(frame)).to_have_count(4)
        page.screenshot(path=shots / f"tasks-gateway-{scheme}-{width}.png")
        if narrow:
            show_sidebar(page)
        assert_sidebar_lists_nothing(page)
        page.screenshot(path=shots / f"tasks-gateway-{scheme}-{width}-sidebar.png")
        assert gate.refused == []
        assert opened.console == []
    finally:
        opened.close()
