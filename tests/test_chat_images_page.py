"""The chat's pictures on the page: a thumbnail under the person's message, the pictures the
agent looked at under its answer, the files its answer names read from the session's
computer, what cannot be shown as its name and reason, an address of another site left a
link, and a picture opened over the page with the mouse or the keyboard."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.event_images import EventImage
from qoqpit.testing.fake_harness import Calls, FakeHarness, Finishes, Returns, Says, Step, Takes
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.test_chat_images import png
from tests.test_chat_page import Scheme, at_end, choose, play
from tests.test_session_files import ProcessPlace

CHECKS, BUILD = png(120, 62), png(240, 90)
ANSWER = (
    "Added it as `release-notes/checks.png` under the summary, and drew the build times: "
    "![Build time](release-notes/build-time.png). The old banner `screens/old-banner.png` is "
    "gone. The live one is at ![status](https://status.example.com/builds/187.png)."
)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    folder = tmp_path / "acme-shop"
    (folder / "release-notes").mkdir(parents=True)
    (folder / "release-notes" / "checks.png").write_bytes(CHECKS)
    (folder / "release-notes" / "build-time.png").write_bytes(BUILD)
    return folder


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness(), place=ProcessPlace()) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def converse(kernel: Served, work: Path, name: str) -> str:
    params = {"harness": "fake", "place": "fake", "folder": str(work), "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    read = json.dumps({"file_path": f"{work}/release-notes/checks.png"})
    play(
        kernel,
        id,
        Takes("Add this chart under the summary.", images=(EventImage("image/png", CHECKS),)),
        Calls("Read", read, "c1", usage("r1")),
        Returns("c1", "", images=(EventImage("image/png", CHECKS),)),
        Says(ANSWER, usage("r2")),
        Finishes(),
    )
    return id


def loaded(page: Page, selector: str) -> None:
    """Wait until the thumbnails `selector` finds have drawn their pictures."""
    expect(page.locator(selector).first).to_have_attribute("data-loaded", "")
    page.locator(selector).first.locator("img").evaluate(
        "(img) => img.complete || new Promise((done) => img.addEventListener('load', done))"
    )


def test_the_pictures_of_a_turn_show_where_they_belong(
    opened: Opened, kernel: Served, work: Path
) -> None:
    page = opened.page
    converse(kernel, work, "Release notes")
    choose(page, "Release notes")
    person = page.locator("#chat .msg.person").first
    sent = person.locator(".msg-images .msg-image")
    expect(sent).to_have_accessible_name("Open Image 1")
    loaded(page, "#chat .msg.person .msg-image")
    box = sent.bounding_box()
    assert box is not None
    assert (round(box["width"]), round(box["height"])) == (200, 130)
    assert sent.locator("img").evaluate("(img) => img.naturalWidth") == 120

    answer = page.locator("#chat .msg.agent").last
    # The person's message, the folded steps whose pictures the answer shows, the answer.
    expect(page.locator("#chat .chat-items > *")).to_have_count(3)
    expect(page.locator("#chat .chat-items > .chat-steps")).to_have_count(1)
    looked = answer.locator(".msg-images").first
    expect(looked.locator(".msg-image-caption")).to_contain_text("release-notes/checks.png")
    expect(looked.locator(".msg-image[data-loaded]")).to_have_count(1)
    shown = answer.locator(".msg-images").nth(1).locator(".msg-image")
    expect(shown).to_have_count(2)
    expect(shown.nth(0)).to_have_accessible_name("Open checks.png")
    expect(shown.nth(1)).to_have_accessible_name("Open Build time")
    expect(answer.locator(".msg-image-missing")).to_have_text(
        "screens/old-banner.png· there is no such file in the session's folder"
    )
    remote = answer.get_by_role("link", name="status")
    expect(remote).to_have_attribute("href", "https://status.example.com/builds/187.png")
    expect(answer.locator(".msg-remote-note")).to_have_text(
        " · not loaded here; opens in the browser"
    )
    expect(page.locator("img[src^='http']")).to_have_count(0)


def test_a_picture_opens_over_the_page_and_closes_where_the_chat_was(
    opened: Opened, kernel: Served, work: Path
) -> None:
    page = opened.page
    converse(kernel, work, "Charts")
    choose(page, "Charts")
    named = page.locator("#chat .msg.agent").last.locator(".msg-images").nth(1)
    loaded(page, "#chat .msg.agent .msg-images >> nth=1 >> .msg-image")
    thumbnail = named.locator(".msg-image").first
    expect(named.locator(".msg-image[data-loaded]")).to_have_count(2)
    expect(thumbnail.locator("img")).to_have_attribute("alt", "checks.png")
    place = page.locator(".chat-list").evaluate("(list) => list.scrollTop")
    thumbnail.click()
    viewer = page.locator("dialog.picture-viewer[open]")
    expect(viewer).to_be_visible()
    expect(viewer.locator(".picture-viewer-title")).to_have_text("checks.png")
    details = viewer.locator(".picture-viewer-details")
    by = "\N{MULTIPLICATION SIGN}"
    expect(details).to_have_text(f"release-notes · 120 {by} 62 · {len(CHECKS)} B")
    expect(viewer.locator(".picture-viewer-count")).to_have_text("1 of 2")
    expect(viewer.locator(".picture-viewer-hint")).to_have_text(
        "Esc or a click outside the picture closes it"
    )
    page.keyboard.press("Escape")
    expect(viewer).to_have_count(0)
    expect(thumbnail).to_be_focused()
    page.keyboard.press("Enter")
    expect(viewer).to_be_visible()
    page.mouse.click(5, 450)
    expect(viewer).to_have_count(0)
    assert page.locator(".chat-list").evaluate("(list) => list.scrollTop") == place


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_pictures_arriving_at_the_end_keep_the_chat_at_its_end(
    browser: Browser, kernel: Served, work: Path, scheme: Scheme
) -> None:
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    params = {"harness": "fake", "place": "fake", "folder": str(work), "name": "Long"}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    lines: list[Step] = []
    for n in range(30):
        lines += [Takes(f"Part {n}"), Says(f"Line {n} of a long answer.\n\n" * 3, usage(f"r{n}"))]
    play(kernel, id, *lines)
    choose(page, "Long")
    expect(page.locator("#chat .msg.agent")).to_have_count(30)
    assert at_end(page)
    play(kernel, id, Says(ANSWER, usage("r99")), Finishes())
    loaded(page, "#chat .msg.agent .msg-image")
    page.wait_for_timeout(200)
    assert at_end(page)
    opened.close()
