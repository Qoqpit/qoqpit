"""The change panel that opens from the session's model and effort in the header, in a
browser against a kernel with the fake harness: a change made at once, one that waits while
the agent works and is withdrawn, a refusal, a long name renamed beside it, a harness that
keeps an auto-compact size past the session, and one that changes nothing."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.harnesses import ChangeOutcome, Usage
from qoqpit.testing.fake_harness import CHANGING, FakeHarness, Finishes, Says, Takes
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


def panel(page: Page) -> Page:
    page.locator("#session-model").click()
    expect(page.locator("#change-panel")).to_be_visible()
    expect(page.locator("#change-panel select")).to_have_count(3)
    return page


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_choice_changes_the_running_session_and_the_header_names_it(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    id = started(kernel, harness, "Fix the login")
    opened = opened_on(browser, kernel, "Fix the login", scheme)
    page = panel(opened.page)
    rows = page.locator(".change-row")
    expect(rows.locator("label")).to_have_text(["Model", "Effort", "Auto-compact"])
    expect(page.locator("#change-panel select[name=model]")).to_have_value("fake-small")
    expect(page.locator("#change-panel select[name=effort] option")).to_have_text(["Low", "High"])

    page.locator("#change-panel select[name=model]").select_option("fake-large")
    expect(page.locator(".change-outcome")).to_have_text(
        "Model set to Fake large for this session."
    )
    expect(page.locator("#change-panel select[name=effort] option")).to_have_text(
        ["Low", "Medium", "High"]
    )
    page.locator("#change-panel select[name=effort]").select_option("medium")
    expect(page.locator("#session-model")).to_have_text("fake-large · Medium")
    page.locator("#change-panel select[name=compact]").select_option("200k")
    expect(page.locator(".change-outcome")).to_have_text(
        "Auto-compact set to 200k for this session."
    )
    expect(page.locator("#change-panel select[name=compact]")).to_have_value("200k")
    page.keyboard.press("Escape")
    expect(page.locator("#change-panel")).to_be_hidden()
    expect(page.locator("#session-model")).to_be_focused()
    given = [(change.kind, change.value) for change in harness.session(id).changed]
    assert given == [("model", "fake-large"), ("effort", "medium"), ("compact", "200k")]
    opened.close()


def apart(name: Locator, model: Locator, width: int) -> None:
    left, right = name.bounding_box(), model.bounding_box()
    assert left is not None
    assert right is not None
    assert left["x"] + left["width"] <= right["x"]
    assert right["x"] + right["width"] <= width


@pytest.mark.parametrize("width", [1280, 640])
def test_a_long_name_is_renamed_beside_the_model_and_neither_covers_the_other(
    browser: Browser, kernel: Served, harness: FakeHarness, width: int
) -> None:
    name = "Rename the settings file and update every place in the repository that reads it"
    started(kernel, harness, name)
    opened = opened_on(browser, kernel, name, width=width)
    page = opened.page
    title, model = page.locator("#title"), page.locator("#session-model")
    expect(model).to_have_text("fake-small · Low")
    apart(title, model, width)
    title.click()
    field = page.locator(".session-title input.rename")
    expect(field).to_be_focused()
    apart(field, model, width)
    field.fill("Settings file")
    field.press("Enter")
    expect(title).to_have_text("Settings file")
    apart(title, model, width)
    panel(page)
    opened.close()


def test_a_change_waits_while_the_agent_works_and_can_be_withdrawn(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Busy")

    async def busy() -> None:
        harness.session(id).play(Takes("Go on"))

    kernel.run(busy)
    opened = opened_on(browser, kernel, "Busy", width=640)
    page = panel(opened.page)
    page.locator("#change-panel select[name=effort]").select_option("high")
    waiting = page.locator(".change-waiting")
    expect(waiting).to_contain_text("Effort → High")
    expect(waiting).to_contain_text("Waits until the agent is idle.")
    expect(page.locator("#change-panel select[name=effort]")).to_have_class("waiting")
    box = page.locator("#change-panel").bounding_box()
    assert box is not None
    assert box["x"] >= 0
    assert box["x"] + box["width"] <= 640

    waiting.get_by_role("button", name="Withdraw").click()
    expect(waiting).to_have_count(0)
    expect(page.locator("#change-panel select[name=effort]")).to_have_value("low")
    assert harness.session(id).changed == []
    opened.close()


def test_a_refusal_is_shown_with_its_reason_and_the_header_keeps_the_model(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Refused")
    harness.session(id).outcomes = [ChangeOutcome("refused", "The picker does not offer it.")]
    opened = opened_on(browser, kernel, "Refused")
    page = panel(opened.page)
    page.locator("#change-panel select[name=model]").select_option("fake-large")

    expect(page.locator(".change-outcome")).to_have_text(
        "Model not set to Fake large: The picker does not offer it."
    )
    expect(page.locator(".change-outcome")).to_have_class("change-outcome failed")
    expect(page.locator("#session-model")).to_have_text("fake-small · Low")
    opened.close()


def test_a_harness_that_changes_nothing_offers_no_panel(browser: Browser, tmp_path: Path) -> None:
    plain = FakeHarness()
    with served(tmp_path / "plain", free_port(), plain) as kernel:
        started(kernel, plain, "Plain")
        opened = opened_on(browser, kernel, "Plain")
        model = opened.page.locator("#session-model")
        expect(model).to_have_text("fake-small · Low")
        expect(model).to_be_disabled()
        expect(opened.page.locator("#change-panel")).to_be_hidden()
        opened.close()


def test_a_harness_that_keeps_the_auto_compact_size_says_where(
    browser: Browser, tmp_path: Path
) -> None:
    assert CHANGING.changes is not None
    changes = replace(CHANGING.changes, compact_kept=True)
    keeping = FakeHarness(capabilities=replace(CHANGING, changes=changes))
    kept = "Fake keeps this size for that model on this computer and account, past this session."
    with served(tmp_path / "keeping", free_port(), keeping) as kernel:
        started(kernel, keeping, "Keeping")
        opened = opened_on(browser, kernel, "Keeping")
        page = panel(opened.page)
        about = page.locator(".change-about")
        expect(about).to_have_text("Model and effort change for this session only.")
        expect(page.locator(".change-note")).to_have_text(f"Auto-compact: {kept}")
        page.locator("#change-panel select[name=compact]").select_option("200k")
        expect(page.locator(".change-outcome")).to_have_text("Auto-compact set to 200k.")
        opened.close()
