"""The endpoint source's Models in Settings, in a browser against a kernel with the fake
harness: without an address or a key it says quietly what the list needs, with no error; an
address that cannot be reached is an error in the error colour."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.model_sources import KEY, closed_address
from tests.page import Opened, Served, served
from tests.test_page import Scheme
from tests.test_page_compose import colour
from tests.test_settings_page import row, show

OWNER = "endpoint-source"
NEEDED = "The list of models appears once the address and the key are set."


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_models_without_an_address_say_what_is_needed_and_an_unreachable_one_is_an_error(
    browser: Browser, kernel: Served, scheme: Scheme
) -> None:
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    show(page, "An endpoint with a key")
    models = row(page, f"{OWNER}.models")
    need = models.locator(".set-need")
    expect(need).to_have_text(NEEDED)
    expect(need).to_have_css("color", colour(page, "--text-muted"))
    expect(models.locator(".set-error")).to_have_count(0)

    kernel.call("kernel.settings.set", {"key": f"{OWNER}.address", "value": closed_address()})
    expect(need).to_have_text(NEEDED)
    expect(models.locator(".set-error")).to_have_count(0)

    kernel.call("kernel.settings.set", {"key": f"{OWNER}.key", "value": KEY})
    error = models.locator(".set-error")
    expect(error).to_contain_text("The address cannot be reached: ")
    expect(error).to_have_css("color", colour(page, "--danger"))
    expect(need).to_have_count(0)
    opened.close()
