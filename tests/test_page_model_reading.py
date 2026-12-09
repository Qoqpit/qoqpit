"""The New session form while a harness reads its own login's models on the chosen computer
and account: it offers the default model and says so, shows why the models could not be
read, reads them again when asked, and reads the account's own in PRoot."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.kernel import free_port
from tests.page import Opened, choose_agent, served, unfold_advanced
from tests.test_harness_models import ModelsPlace, reading

SECOND = 1000


@pytest.fixture
def place() -> ModelsPlace:
    return ModelsPlace(wait=1.0)


@pytest.fixture
def page(browser: Browser, place: ModelsPlace) -> Iterator[Page]:
    with served(None, free_port(), reading(), place=place) as kernel:
        opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
        yield opened.page
        assert opened.errors == []
        opened.close()


def opened_form(page: Page) -> Locator:
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    choose_agent(dialog, "fake")
    unfold_advanced(dialog).get_by_label("Place").select_option("fake")
    return dialog


def test_the_form_offers_the_default_model_while_it_reads_the_models_then_offers_them(
    page: Page,
) -> None:
    dialog = opened_form(page)
    model = dialog.get_by_label("Model")

    expect(dialog.get_by_role("status").first).to_have_text("Reading Fake's models…")
    expect(model.locator("option")).to_have_text(["Default model"])
    expect(model).to_have_value("")
    expect(model).to_have_accessible_description("Reading Fake's models…")
    expect(model.locator("option")).to_have_text(
        ["Default model", "Large", "Small"], timeout=5 * SECOND
    )
    expect(model).to_have_value('{"source":"own"}')
    expect(page.locator("#model-status")).to_be_hidden()

    unfold_advanced(dialog)
    dialog.get_by_role("checkbox", name="Run in PRoot").check()
    expect(model.locator("option")).to_have_text(["Default model", "Large"], timeout=5 * SECOND)


def test_models_that_cannot_be_read_leave_the_default_model_with_the_reason_until_read_again(
    page: Page, place: ModelsPlace
) -> None:
    place.wait, place.exit_code, place.stderr = 0.0, 1, b"The picker did not open\n"
    dialog = opened_form(page)
    model = dialog.get_by_label("Model")
    status = page.locator("#model-status")

    expect(status).to_have_text("The picker did not open. Only the default model is offered.")
    expect(status).to_have_class("model-status failed")
    expect(model.locator("option")).to_have_text(["Default model"])
    expect(model).to_have_value('{"source":"own"}')

    place.exit_code = 0
    dialog.get_by_role("button", name="Read the list again").click()
    expect(model.locator("option")).to_have_text(["Default model", "Large", "Small"])
    expect(status).to_be_hidden()
    assert len(place.readings()) == 2
