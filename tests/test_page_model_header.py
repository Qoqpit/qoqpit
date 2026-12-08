"""The chosen session's model and effort in the model chip of its message field, never in
its head, in a browser against a kernel with the fake harness: live on every open page and
after a reload, and the harness's default for a session without a model."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.kernel import free_port
from tests.page import Opened, Served, served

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


def chip(page: Page) -> Locator:
    return page.locator(".chip-model")


def chosen(opened: Opened, name: str) -> Page:
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened.page


def test_the_chip_follows_the_newest_reply_on_every_page_and_after_a_reload(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": "Fix the login"}
    id = kernel.call("kernel.sessions.create", params | {"model": "fake-large"})["id"]
    first = Opened(browser.new_context(color_scheme="light"), kernel.address)
    second = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    pages = [chosen(first, "Fix the login"), chosen(second, "Fix the login")]
    for page in pages:
        page.evaluate("window.notReloaded = true")
        expect(chip(page)).to_have_text("fake-large")
        expect(page.locator(".bar")).not_to_contain_text("fake-large")

    reply(kernel, harness, id, Usage("r1", "fake-large", effort="high"))
    for page in pages:
        expect(chip(page)).to_have_text("fake-large · High")

    reply(kernel, harness, id, Usage("r2", "claude-opus-5-5", effort="xhigh"))
    for page in pages:
        expect(chip(page)).to_have_text("Opus 5.5 · Extra high")
        expect(chip(page)).to_have_attribute("title", f"claude-opus-5-5\n{WARNING}")
        expect(page.locator(".row .model")).to_have_text("Opus 5.5")
        expect(page.locator(".bar")).not_to_contain_text("Opus 5.5")
        assert page.evaluate("window.notReloaded") is True

    pages[0].reload()
    expect(chip(pages[0])).to_have_text("Opus 5.5 · Extra high")
    first.close()
    second.close()


def test_a_session_without_a_model_shows_the_default(browser: Browser, kernel: Served) -> None:
    params = {"harness": "fake", "place": "fake", "folder": "/w", "name": "Plain"}
    kernel.call("kernel.sessions.create", params)
    opened = Opened(browser.new_context(), kernel.address)
    page = chosen(opened, "Plain")

    expect(chip(page)).to_have_text("Default model")
    expect(page.locator(".row .model")).to_have_count(0)
    opened.close()
