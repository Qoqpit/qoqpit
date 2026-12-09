"""A change of a running session's model refused by its harness, in a browser against a
kernel with the fake harness: the refusal said in the model chip's menu, the chip keeping
the model, and nothing of the model in the head's menu; and the models in that menu by their
names alone, whatever their family. The helpers here start and open a session for the
message field's tests (test_page_compose.py)."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.harnesses import ChangeOutcome, Model, Usage
from qoqpit.testing.fake_harness import CHANGING, FakeHarness, Finishes, Says, Takes
from tests.head import head_menu
from tests.kernel import free_port
from tests.page import Opened, Served, served

Scheme = Literal["light", "dark"]
PARAMS = {"harness": "fake", "place": "fake", "folder": "/w", "model": "fake-small"}


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(capabilities=CHANGING)


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        yield serving


def started(kernel: Served, harness: FakeHarness, name: str) -> str:
    id: str = kernel.call("kernel.sessions.create", PARAMS | {"name": name})["id"]

    async def work() -> None:
        usage = Usage("r1", "fake-small", effort="low")
        harness.session(id).play(Takes("Hi"), Says("Hi.", usage), Finishes())

    kernel.run(work)
    return id


def opened_on(
    browser: Browser, kernel: Served, name: str, scheme: Scheme = "light", width: int = 1280
) -> Opened:
    context = browser.new_context(color_scheme=scheme, viewport={"width": width, "height": 720})
    opened = Opened(context, kernel.address)
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    return opened


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_refusal_is_said_in_the_chips_menu_and_the_chip_keeps_the_model(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    id = started(kernel, harness, "Refused")
    harness.session(id).outcomes = [ChangeOutcome("refused", "The picker does not offer it.")]
    opened = opened_on(browser, kernel, "Refused", scheme)
    page = opened.page
    chip = page.locator(".chip-model")
    expect(chip).to_have_text("fake-small · Low")
    chip.click()
    menu = page.locator(".menu.model-menu")
    menu.locator(".menu-row", has_text="Fake large").click()
    expect(menu.locator(".menu-text.failed")).to_have_text(
        "Model not set to Fake large: The picker does not offer it."
    )
    page.keyboard.press("Escape")
    expect(chip).to_have_text("fake-small · Low")
    head_menu(page)
    expect(page.get_by_role("menu", name="More for Refused")).not_to_contain_text("Model")
    opened.close()


FAMILIES = {
    "claude-opus-5-5": "Opus 5.5",
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-haiku-5": "Haiku 5",
}


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_menu_shows_each_model_by_its_name_alone(
    tmp_path: Path, browser: Browser, scheme: Scheme
) -> None:
    models = tuple(Model(id, name, efforts=("low", "high")) for id, name in FAMILIES.items())
    harness = FakeHarness(capabilities=replace(CHANGING, models=models))
    with served(tmp_path / "data", free_port(), harness) as kernel:
        params = PARAMS | {"name": "Families", "model": "claude-sonnet-5-5"}
        id: str = kernel.call("kernel.sessions.create", params)["id"]

        async def work() -> None:
            usage = Usage("r1", "claude-sonnet-5-5", effort="low")
            harness.session(id).play(Takes("Hi"), Says("Hi.", usage), Finishes())

        kernel.run(work)
        opened = opened_on(browser, kernel, "Families", scheme)
        opened.page.locator(".chip-model").click()
        rows = opened.page.locator(".menu.model-menu .menu-row")
        expect(rows.locator(".menu-label")).to_have_text(list(FAMILIES.values()))
        expect(rows.locator(".muted")).to_have_count(0)
        expect(rows.nth(1)).to_have_attribute("aria-checked", "true")
        opened.close()
