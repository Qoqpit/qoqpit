"""A note's PDF, its pictures and its text size in a browser against a kernel with the fake
harness: PDF in the note's bar saves the file the kernel made under the note's title, or
says why there is none; a click on a picture shows it over the window among the others,
with the arrow keys, the buttons and a swipe going through them and Esc or a click beside
it closing it; and the text size of notes changes every shown note at once, apart from the
page's own, in the light and the dark theme."""

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, FrameLocator, Page, expect

from qoqpit.kernel.core import Kernel
from tests.kernel import free_port
from tests.messages import answering, key, place
from tests.page import Opened, Served, served
from tests.page_modules import modules, run
from tests.sessions import create
from tests.test_note_pdf import PICTURE, pages, playwright_browser
from tests.test_page_notes import session

WIDE = (
    "data:image/svg+xml;base64,PHN2ZyB4bWxucz0naHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmcnIHdpZHRo"
    "PSc2NDAnIGhlaWdodD0nMzIwJz48cmVjdCB3aWR0aD0nNjQwJyBoZWlnaHQ9JzMyMCcgZmlsbD0nIzBiNDFj"
    "ZCcvPjwvc3ZnPg=="
)
"""A blue picture, 640 by 320."""
CONTENT = (
    "<h1>Screens</h1><p>Three pictures of the login.</p>"
    f"<figure><img src='{WIDE}' alt='The login screen' width='240'></figure>"
    f"<p>Then <img src='{PICTURE}' alt='A dot' width='24'> and a drawing:</p>"
    "<svg viewBox='0 0 40 20' width='160' aria-label='Two shapes'><rect x='1' y='1' "
    "width='18' height='18'/><circle cx='30' cy='10' r='8'/></svg>"
)
Scheme = Literal["light", "dark"]


@pytest.fixture
def kernel(tmp_path: Path, browser: Browser) -> Iterator[Served]:
    local = place()

    async def prepare(kernel: Kernel) -> None:
        await create(kernel, place="local", name="Planner")

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        planner = session(serving, "Planner")
        params = {"title": "Login screens", "content": CONTENT, "session": planner}
        serving.call("kernel.notes.create", params)
        rewrite = {"id": "login-screens", "content": CONTENT + "<p>Checked.</p>", "base": 1}
        serving.call("kernel.notes.write", rewrite | {"key": key(local, planner)})
        chosen = playwright_browser(Path(browser.browser_type.executable_path))
        serving.call("kernel.settings.set", {"key": "kernel.pdfBrowser", "value": chosen})
        yield serving


def beside(
    browser: Browser, kernel: Served, scheme: Scheme = "light"
) -> tuple[Opened, FrameLocator]:
    opened = Opened(browser.new_context(color_scheme=scheme, accept_downloads=True), kernel.address)
    page = opened.page
    opened.row("Planner").locator(".row-main").click()
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="Login screens").click()
    frame = page.frame_locator("#note iframe")
    expect(frame.locator("p", has_text="Checked.")).to_be_visible()
    return opened, frame


def own_page(browser: Browser, kernel: Served) -> tuple[Opened, FrameLocator]:
    opened = Opened(browser.new_context(accept_downloads=True), kernel.address)
    page = opened.page
    page.locator("#open-notes").click()
    page.locator(".note-row", has_text="Login screens").locator(".note-row-main").click()
    frame = page.frame_locator(".note-page iframe")
    expect(frame.locator("p", has_text="Checked.")).to_be_visible()
    return opened, frame


def downloaded(page: Page, scope: str, name: str = "Save as PDF") -> tuple[str, bytes]:
    with page.expect_download(timeout=60_000) as download:
        page.locator(scope).get_by_role("button", name=name, exact=True).click()
    path = download.value.path()
    return download.value.suggested_filename, Path(path).read_bytes()


def test_pdf_saves_the_note_under_its_title_beside_the_chat_and_on_its_own_page(
    browser: Browser, kernel: Served
) -> None:
    opened, _ = beside(browser, kernel)
    name, pdf = downloaded(opened.page, "#note .note-tools")
    page = opened.page
    page.get_by_role("button", name="History").click()
    page.get_by_role("menu", name="Versions of “Login screens”").locator(".menu-row").nth(1).click()
    earlier_name, earlier = downloaded(page, ".note-earlier", "PDF")
    assert opened.console == []
    opened.close()
    opened, _ = own_page(browser, kernel)
    own_name, own = downloaded(opened.page, ".note-page-actions")
    assert opened.console == []
    opened.close()

    assert (name, earlier_name, own_name) == ("Login screens.pdf",) * 3
    assert all(each.startswith(b"%PDF-") for each in (pdf, earlier, own))
    assert pages(pdf)[1] == {(595, 842)}


def test_without_a_browser_for_pdfs_the_bar_says_why(browser: Browser, kernel: Served) -> None:
    kernel.call("kernel.settings.set", {"key": "kernel.pdfBrowser", "value": "/nowhere/chrome"})
    opened, _ = own_page(browser, kernel)
    page = opened.page

    page.locator(".note-page-actions").get_by_role("button", name="Save as PDF").click()

    expect(page.locator(".note-page-head > .error")).to_have_text(
        "No PDF: the browser for PDFs, /nowhere/chrome, is not on this computer"
    )
    expect(
        page.locator(".note-page-actions").get_by_role("button", name="Save as PDF")
    ).to_be_enabled()
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_picture_opens_over_the_window_and_goes_to_the_others(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    opened, frame = beside(browser, kernel, scheme)
    page = opened.page
    viewer = page.get_by_role("dialog", name="Picture")
    count = viewer.locator(".picture-viewer-count")
    image = viewer.locator(".picture-viewer-image")

    frame.get_by_role("img", name="A dot").click()
    expect(viewer).to_be_visible()
    expect(count).to_have_text("2 of 3")
    expect(image).to_have_attribute("alt", "A dot")
    page.keyboard.press("ArrowRight")
    expect(count).to_have_text("3 of 3")
    assert (image.get_attribute("src") or "").startswith("data:image/svg+xml")
    expect(viewer.locator(".picture-viewer-caption")).to_have_text("Two shapes")
    expect(viewer.get_by_role("button", name="Next picture")).to_be_disabled()
    viewer.get_by_role("button", name="Previous picture").click()
    viewer.get_by_role("button", name="Previous picture").click()
    expect(count).to_have_text("1 of 3")
    box = image.bounding_box()
    assert box is not None
    assert box["width"] > 400
    expect(viewer.locator(".picture-viewer-plate")).to_have_css(
        "background-color", "rgb(30, 30, 30)" if scheme == "dark" else "rgb(255, 255, 255)"
    )
    middle = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.move(*middle)
    page.mouse.down()
    page.mouse.move(middle[0] - 120, middle[1], steps=4)
    page.mouse.up()
    expect(count).to_have_text("2 of 3")
    expect(viewer).to_be_visible()
    page.keyboard.press("Escape")
    expect(viewer).to_be_hidden()

    frame.locator("svg").click()
    expect(count).to_have_text("3 of 3")
    page.mouse.click(8, 300)
    expect(viewer).to_be_hidden()
    assert opened.console == []
    opened.close()


def test_the_text_size_of_notes_is_apart_from_the_pages_and_applies_at_once(
    browser: Browser, kernel: Served
) -> None:
    opened, frame = beside(browser, kernel, "dark")
    page = opened.page
    note_size = frame.locator("p", has_text="Checked.")
    page_size = page.locator(".note-about")
    size_of = "(node) => getComputedStyle(node).fontSize"
    before = page_size.evaluate(size_of)
    page.click("#open-settings")
    page.locator(".set-item", has_text="General").click()
    rows = page.locator(".set-row")
    labels = rows.locator(".set-label").all_inner_texts()
    assert labels.index("Text size of notes") == labels.index("Text size") + 1
    notes_row = page.locator('.set-row[data-key="kernel.noteTextSize"]')
    expect(notes_row.locator(".set-scope")).to_have_text("This device only")

    notes_row.get_by_role("combobox").select_option("20 px")
    expect(note_size).to_have_css("font-size", "20px")
    expect(page_size).to_have_css("font-size", before)
    page.locator('.set-row[data-key="kernel.textSize"]').get_by_role("combobox").select_option(
        "16 px"
    )
    expect(page_size).not_to_have_css("font-size", before)
    expect(note_size).to_have_css("font-size", "20px")
    notes_row.get_by_role("combobox").select_option("As the text size")
    expect(note_size).to_have_css("font-size", "16px")
    assert opened.console == []
    opened.close()


def test_the_viewer_takes_images_and_outermost_drawings_and_swipes_sideways(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const viewer = await import('/picture-viewer.js');
            const doc = new DOMParser().parseFromString(
                `<img alt="a"><svg aria-label="b"><svg></svg></svg><p><img alt="c"></p>`,
                'text/html');
            const from = { x: 100, y: 100 };
            const step = (dx, dy) => viewer.swipeStep(from, { x: 100 + dx, y: 100 + dy });
            const name = (node) => node.getAttribute('alt') ?? node.getAttribute('aria-label');
            return {
                pictures: viewer.picturesOf(doc).map(name),
                steps: [step(-60, 5), step(60, 5), step(20, 0), step(-60, 90)],
            };
            """,
        )

    assert result == {"pictures": ["a", "b", "c"], "steps": [1, -1, 0, 0]}
