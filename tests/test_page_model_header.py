"""The chosen session's model and effort in the header, in a browser against a kernel with
the fake harness: live on every open page, after a reload, and at a narrow width."""

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.kernel import free_port
from tests.page import Opened, Served, served

LONG_NAME = "Find out why the nightly import of the partner catalogue stops halfway through"
WARNING = "fake-large was asked for, but the newest reply came from claude-opus-5-5"


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness()


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def reply(kernel: Served, harness: FakeHarness, id: str, usage: Usage) -> None:
    async def work() -> None:
        harness.session(id).play(Takes("Go on"), Says("Done.", usage), Finishes())

    kernel.run(work)


def chosen(opened: Opened, name: str) -> Page:
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


def test_the_header_follows_the_newest_reply_on_every_page_and_after_a_reload(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": "Fix the login"}
    id = kernel.call("kernel.sessions.create", params | {"model": "fake-large"})["id"]
    first = Opened(browser.new_context(color_scheme="light"), kernel.address)
    second = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    pages = [chosen(first, "Fix the login"), chosen(second, "Fix the login")]
    for page in pages:
        page.evaluate("window.notReloaded = true")
        expect(page.locator("#session-model")).to_have_text("fake-large")

    reply(kernel, harness, id, Usage("r1", "fake-large", effort="high"))
    for page in pages:
        expect(page.locator("#session-model")).to_have_text("fake-large · High")
        expect(page.locator("#session-model")).to_have_attribute("title", "fake-large")

    reply(kernel, harness, id, Usage("r2", "claude-opus-5-5", effort="xhigh"))
    for page in pages:
        model = page.locator("#session-model")
        expect(model).to_have_text("Opus 5.5 · Extra high")
        expect(model).to_have_class("session-model warning")
        expect(model).to_have_attribute("title", f"claude-opus-5-5\n{WARNING}")
        expect(page.locator(".row .model")).to_have_text("Opus 5.5")
        assert page.evaluate("window.notReloaded") is True

    pages[0].reload()
    expect(pages[0].locator("#session-model")).to_have_text("Opus 5.5 · Extra high")
    first.close()
    second.close()


def test_a_session_without_a_model_shows_no_model_line(browser: Browser, kernel: Served) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": "Plain"}
    kernel.call("kernel.sessions.create", params)
    opened = Opened(browser.new_context(), kernel.address)
    page = chosen(opened, "Plain")

    expect(page.locator("#session-model")).to_be_hidden()
    expect(page.locator(".row .model")).to_have_count(0)
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_a_narrow_width_the_name_gives_way_and_the_model_stays_whole(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Literal["light", "dark"]
) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": LONG_NAME}
    id = kernel.call("kernel.sessions.create", params)["id"]
    context = browser.new_context(viewport={"width": 640, "height": 480}, color_scheme=scheme)
    opened = Opened(context, kernel.address)
    page = chosen(opened, LONG_NAME)
    reply(kernel, harness, id, Usage("r1", "claude-sonnet-5-5", effort="medium"))
    model = page.locator("#session-model")
    expect(model).to_have_text("Sonnet 5.5 · Medium")

    fits = page.evaluate(
        """() => {
            const model = document.querySelector('#session-model').getBoundingClientRect();
            const title = document.querySelector('#title');
            const bar = document.querySelector('.bar').getBoundingClientRect();
            const shown = document.querySelector('#session-model');
            return {
                inside: model.right <= bar.right && model.left >= bar.left,
                whole: shown.scrollWidth <= shown.clientWidth,
                nameCut: title.scrollWidth > title.clientWidth,
                apart: title.getBoundingClientRect().right <= model.left,
            };
        }"""
    )
    assert fits == {"inside": True, "whole": True, "nameCut": True, "apart": True}
    muted = page.evaluate(
        "[getComputedStyle(document.querySelector('#session-model')).color,"
        " getComputedStyle(document.querySelector('#title')).color]"
    )
    assert muted[0] != muted[1]
    opened.close()
