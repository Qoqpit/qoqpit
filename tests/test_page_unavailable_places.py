"""A container place that cannot work on this computer, in the page, with a Podman stand-in
for each reason it answers with (one that does not answer is the kernel's tests'): a quiet
Unavailable in the sidebar with Podman's reason in its tooltip and once on its page, no
orange line, no new checks while the page is open, and hidden from the sidebar until its
reason changes."""

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel import container_place
from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served, show_sidebar
from tests.podman_answers import info_calls, podman_answering
from tests.test_unavailable_places import IMAGE_MISSING, REASONS

CONTAINER = "Container on this computer"
Scheme = Literal["light", "dark"]


@pytest.fixture
def podman(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "podman"
    podman_answering(folder, "namespaces")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(container_place, "STATE_TIME", 3)
    return folder


@pytest.fixture
def kernel(podman: Path) -> Iterator[Served]:
    with served(podman.parent / "data", free_port(), FakeHarness()) as serving:
        yield serving


def opened(browser: Browser, kernel: Served, scheme: Scheme = "light", width: int = 1300) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": 760}, color_scheme=scheme)
    return Opened(context, kernel.address)


def item(page: Page) -> Locator:
    return page.locator("#place-rows .place-item", has=page.get_by_text(CONTAINER, exact=True))


def read_again(page: Page) -> None:
    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    expect(page.locator("#place-rows .place-line[data-id=local]")).to_be_visible()


@pytest.mark.parametrize(("answer", "words"), [each for each in REASONS if each[0] != "silent"])
def test_the_place_says_once_and_quietly_why_it_cannot_work_here(
    browser: Browser, kernel: Served, podman: Path, answer: str, words: str
) -> None:
    (podman / "answer").write_text(answer)
    shown = opened(browser, kernel)
    page = shown.page
    row = item(page)
    expect(row.locator(".place-state")).to_have_text("Unavailable · 0")
    expect(row.locator(".dot")).to_have_attribute("data-state", "unavailable")
    expect(row.locator(".place-line")).to_have_attribute(
        "title", f"{CONTAINER}\nContainer\nUnavailable on this computer: {words}"
    )
    expect(page.locator(".place-reason")).to_have_count(0)

    row.locator(".place-line").click()
    view = page.locator(".place-page")
    banner = view.locator(".place-banner")
    expect(banner).to_have_class(re.compile(r"\bunavailable\b"))
    expect(banner).not_to_have_attribute("role", re.compile("."))
    expect(banner.locator(".place-banner-title")).to_have_text("Unavailable on this computer")
    expect(banner.locator(".place-banner-text")).to_have_text(words)
    expect(page.get_by_text(words)).to_have_count(1)
    expect(view.locator(".place-section-title")).to_have_text(["Sessions"])
    expect(view.locator(".place-empty")).to_have_text("No sessions here.")
    expect(view.locator(".place-facts .place-state")).to_have_text("Unavailable")
    expect(view.get_by_role("button", name="New session")).to_have_count(0)
    expect(view.get_by_role("button", name="Hide from sidebar")).to_be_visible()
    shown.close()


def test_it_is_hidden_from_the_sidebar_until_its_reason_changes(
    browser: Browser, kernel: Served, podman: Path
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    row = item(page)
    expect(row.locator(".place-state")).to_have_text("Unavailable · 0")
    page.wait_for_timeout(2000)
    asked = info_calls(podman)
    page.wait_for_timeout(4000)
    assert info_calls(podman) == asked

    row.locator(".place-line").click(button="right")
    expect(page.get_by_role("menuitem")).to_have_text(["Show", "Hide from sidebar"])
    page.get_by_role("menuitem", name="Hide from sidebar").click()
    expect(row).to_have_count(0)
    read_again(page)
    expect(row).to_have_count(0)
    page.locator("#places-title").click(button="right")
    expect(page.get_by_role("menuitem")).to_have_text(["New place", "Show the hidden place"])
    page.get_by_role("menuitem", name="Show the hidden place").click()
    expect(row.locator(".place-state")).to_have_text("Unavailable · 0")

    row.locator(".place-line").click()
    view = page.locator(".place-page")
    view.get_by_role("button", name="Hide from sidebar").click()
    expect(row).to_have_count(0)
    expect(view.get_by_role("button", name="Show in sidebar")).to_be_visible()

    (podman / "answer").write_text("image")
    read_again(page)
    expect(row.locator(".place-line")).to_have_attribute(
        "title", f"{CONTAINER}\nContainer\nUnavailable on this computer: {IMAGE_MISSING}"
    )
    assert page.evaluate("localStorage.getItem('qoqpit.hiddenPlaces')") is None

    row.locator(".place-line").click(button="right")
    page.get_by_role("menuitem", name="Hide from sidebar").click()
    expect(row).to_have_count(0)
    (podman / "answer").write_text("rootless")
    read_again(page)
    expect(row.locator(".place-state")).to_have_text("Ready · 0")
    (podman / "answer").write_text("image")
    read_again(page)
    expect(row.locator(".place-state")).to_have_text("Unavailable · 0")
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1300, 390])
def test_it_looks_quiet_in_both_themes_wide_and_on_a_telephone(
    browser: Browser, kernel: Served, tmp_path: Path, scheme: Scheme, width: int
) -> None:
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path / "shots")
    shots.mkdir(parents=True, exist_ok=True)
    size = "wide" if width > 900 else "phone"
    shown = opened(browser, kernel, scheme, width)
    page = shown.page
    show_sidebar(page)
    row = item(page)
    expect(row.locator(".place-state")).to_have_text("Unavailable · 0")
    page.screenshot(path=shots / f"sidebar-{scheme}-{size}.png")
    row.locator(".place-line").click()
    expect(page.locator(".place-page .place-banner.unavailable")).to_be_visible()
    page.screenshot(path=shots / f"place-page-{scheme}-{size}.png")
    page.locator(".place-page").get_by_role("button", name="Hide from sidebar").click()
    show_sidebar(page)
    page.locator("#places-title").click(button="right")
    expect(page.get_by_role("menuitem", name="Show the hidden place")).to_be_visible()
    page.screenshot(path=shots / f"hidden-{scheme}-{size}.png")
    page.keyboard.press("Escape")
    shown.close()
