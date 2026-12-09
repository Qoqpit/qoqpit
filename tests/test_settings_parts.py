"""The parts of a settings page that a setting's description asks for, in a browser: the
button of a check and what it found, the values of an offered list ticked with their
marks, Other… typing another value in the same control, each setting drawn once, Advanced
folded at the foot, and Show on a secret's field."""

import json
import shutil
from pathlib import Path

from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import served
from tests.test_settings_page import PLACEHOLDER, PLUGIN, open_page, row, show, stored

OFFERED = PLUGIN.with_name("offered-setting")


def test_a_check_says_what_it_found_and_other_types_a_value_in_the_same_row(
    browser: Browser, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    shutil.copytree(OFFERED, data / "plugins" / OFFERED.name)
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = open_page(browser, kernel.address)
        page = opened.page
        show(page, "Offered setting")
        image = row(page, "offered-setting.image")
        listed = image.get_by_label("Image", exact=True)
        field = image.get_by_label("Image, typed")
        expect(image).to_have_count(1)
        expect(listed).to_have_value("qoqpit:other")
        expect(field).to_have_value("localhost/gone:0")
        image.get_by_role("button", name="Try it").click()
        expect(image.locator(".set-check")).to_have_text(
            "localhost/gone:0 is not installed; choose another."
        )
        expect(image.locator(".set-check")).to_have_attribute("data-state", "failed")
        listed.select_option("localhost/python:3")
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        expect(field).to_be_hidden()
        image.get_by_role("button", name="Try it").click()
        expect(image.locator(".set-check")).to_have_text("localhost/python:3 is installed.")
        expect(image.locator(".set-check")).to_have_attribute("data-state", "ok")

        expect(image.locator("option")).to_have_text(
            ["localhost/base:1", "localhost/python:3", "Other…"]
        )
        listed.select_option(label="Other…")
        expect(field).to_be_focused()
        field.fill("registry.invalid/own:9")
        field.press("Enter")
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        expect(listed).to_have_value("qoqpit:other")
        expect(field).to_have_value("registry.invalid/own:9")
        expect(page.locator('.set-row[data-key="offered-setting.image"]')).to_have_count(1)
        stored_image = stored(kernel, "offered-setting.image")
        opened.close()

    assert stored_image == "registry.invalid/own:9"


def test_an_offered_list_is_ticked_with_marks_and_other_adds_a_value_typed(
    browser: Browser, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    shutil.copytree(OFFERED, data / "plugins" / OFFERED.name)
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = open_page(browser, kernel.address)
        page = opened.page
        show(page, "Offered setting")
        tags = row(page, "offered-setting.tags")
        expect(tags.locator(".set-tick")).to_have_text(["fast", "small", "gone"])
        expect(tags.locator(".set-tick .set-mark")).to_have_count(2)
        expect(tags.get_by_role("checkbox", name="gone")).to_be_checked()
        tags.get_by_role("checkbox", name="small").check()
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        tags.get_by_role("checkbox", name="gone").click()
        expect(tags.locator(".set-tick")).to_have_text(["fast", "small"])
        assert json.loads(str(stored(kernel, "offered-setting.tags"))) == ["small"]

        tags.get_by_role("button", name="Other…").click()
        tags.get_by_label("Tags, typed").fill("own")
        tags.get_by_role("button", name="Add", exact=True).click()
        expect(tags.locator(".set-tick")).to_have_text(["fast", "small", "own"])
        expect(tags.get_by_role("checkbox", name="own")).to_be_checked()
        expect(page.locator('.set-list[data-key="offered-setting.tags"]')).to_have_count(0)
        stored_tags = stored(kernel, "offered-setting.tags")
        opened.close()

    assert json.loads(str(stored_tags)) == ["small", "own"]


def test_an_advanced_secret_is_folded_and_its_field_shows_what_is_typed(
    browser: Browser, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    shutil.copytree(OFFERED, data / "plugins" / OFFERED.name)
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = open_page(browser, kernel.address)
        page = opened.page
        show(page, "Offered setting")
        page.locator(".set-search input").fill("registry")
        expect(page.locator("details.set-advanced")).to_have_attribute("open", "")
        page.locator(".set-search input").fill("")
        page.locator("details.set-advanced summary").click()
        secret = row(page, "offered-setting.key")
        secret.get_by_role("button", name="Set", exact=True).click()
        field = secret.get_by_label("New Key")
        field.fill(PLACEHOLDER)
        expect(field).to_have_attribute("type", "password")
        secret.get_by_role("button", name="Show").click()
        expect(field).to_have_attribute("type", "text")
        expect(secret.get_by_role("button", name="Hide")).to_have_attribute("aria-pressed", "true")
        secret.get_by_role("button", name="Save").click()
        expect(secret.locator(".set-secret")).to_have_text("Set")
        secret.get_by_role("button", name="Replace").click()
        expect(field).to_have_attribute("type", "password")
        expect(field).to_have_value("")
        is_set = kernel.call("kernel.settings.get", {"key": "offered-setting.key"})["isSet"]
        opened.close()

    assert is_set
