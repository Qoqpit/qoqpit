"""The Qoqpit engineer in the New session form, in a browser against a kernel with the fake
harness: offered beside the other kinds with its wrench and what it does, for every agent
the form offers, and its sessions marked with the wrench."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served

PLAIN_TERMINAL = ":plain-terminal"
CHOICES = "[role=menuitem], [role=menuitemradio]"
"""A kind in the menu: the one chosen is a checked radio."""
PATHS = "(all) => all.map((path) => path.getAttribute('d'))"
WRENCH = ["M19.8 7.7A5 5 0 1 1 16.3 4.2l-1.8 1.8 3.5 3.5z", "M11.5 12.5l-7 7"]


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture(params=["light", "dark"])
def opened(request: pytest.FixtureRequest, browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme=request.param), kernel.address)
    yield opened
    opened.close()


def engineer_in_the_menu(dialog: Locator) -> Locator:
    dialog.get_by_role("button", name="Kind of agent").click()
    menu = dialog.get_by_role("menu", name="Kind of agent")
    return menu.locator(CHOICES).filter(has_text="Qoqpit engineer")


def test_every_agent_offers_the_qoqpit_engineer_and_its_sessions_carry_the_wrench(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    expect(dialog.locator(".agent-cards")).not_to_have_attribute("aria-busy", "true")
    agents = [
        value
        for value in dialog.locator("input[name=harness]:enabled").evaluate_all(
            "(all) => all.map((card) => card.value)"
        )
        if value != PLAIN_TERMINAL
    ]
    assert "fake" in agents

    for agent in agents:
        choose_agent(dialog, agent)
        engineer = engineer_in_the_menu(dialog)
        expect(engineer.locator(".muted")).to_have_text(
            "Finds out why Qoqpit misbehaves and changes Qoqpit itself when asked."
        )
        assert engineer.locator("svg").first.locator("path").evaluate_all(PATHS) == WRENCH
        engineer.click()
        expect(dialog.locator(f'input[name=harness][value="{agent}"]')).to_be_checked()
        expect(dialog.get_by_role("button", name="Kind of agent")).to_contain_text(
            "Qoqpit engineer"
        )

    choose_agent(dialog, "fake")
    dialog.get_by_role("textbox", name="Folder").fill("/work/qoqpit")
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(dialog).to_be_hidden()
    (created,) = kernel.call("kernel.sessions.list")["sessions"]
    assert (created["harness"], created["kind"]) == ("fake", "qoqpit-engineer")
    row = opened.row(created["name"])
    expect(row.locator(".kind")).to_have_text("Qoqpit engineer")
    expect(row.locator(".session-mark")).to_have_attribute("data-icon", "wrench")
