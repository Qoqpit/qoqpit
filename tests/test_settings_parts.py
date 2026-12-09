"""The parts of a settings page that a setting's description asks for, in a browser: the
button of a check and what it found, the values of an offered list ticked with their
marks, Advanced folded at the foot with the field that types an offered setting by hand,
and Show on a secret's field."""

import json
import shutil
from pathlib import Path

from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import served
from tests.test_settings_page import PLACEHOLDER, PLUGIN, open_page, row, show, stored

OFFERED = PLUGIN.with_name("offered-setting")


def typed(page: Page, key: str) -> Locator:
    return page.locator(f'.set-row[data-key="{key}"][data-typed]')


def test_a_check_says_what_it_found_and_an_offered_setting_is_also_typed_under_advanced(
    browser: Browser, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    shutil.copytree(OFFERED, data / "plugins" / OFFERED.name)
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = open_page(browser, kernel.address)
        page = opened.page
        show(page, "Offered setting")
        image = row(page, "offered-setting.image")
        image.get_by_role("button", name="Try it").click()
        expect(image.locator(".set-check")).to_have_text(
            "localhost/gone:0 is not installed; choose another."
        )
        expect(image.locator(".set-check")).to_have_attribute("data-state", "failed")
        image.get_by_label("Image").select_option("localhost/python:3")
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        image.get_by_role("button", name="Try it").click()
        expect(image.locator(".set-check")).to_have_text("localhost/python:3 is installed.")
        expect(image.locator(".set-check")).to_have_attribute("data-state", "ok")

        fold = page.locator("details.set-advanced")
        expect(fold.locator("summary")).to_have_text("Advanced")
        expect(typed(page, "offered-setting.image")).to_be_hidden()
        fold.locator("summary").click()
        field = typed(page, "offered-setting.image").get_by_role("textbox")
        expect(field).to_have_value("localhost/python:3")
        tried = typed(page, "offered-setting.image").get_by_role("button", name="Try it")
        expect(tried).to_have_count(0)
        field.fill("registry.invalid/own:9")
        field.press("Enter")
        expect(image.get_by_label("Image")).to_have_value("registry.invalid/own:9")
        expect(image.locator("option").first).to_have_text("registry.invalid/own:9 (not found)")
        stored_image = stored(kernel, "offered-setting.image")
        opened.close()

    assert stored_image == "registry.invalid/own:9"


def test_an_offered_list_is_ticked_with_marks_and_its_rows_are_under_advanced(
    browser: Browser, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    shutil.copytree(OFFERED, data / "plugins" / OFFERED.name)
    with served(data, free_port(), FakeHarness()) as kernel:
        opened = open_page(browser, kernel.address)
        page = opened.page
        show(page, "Offered setting")
        tags = row(page, "offered-setting.tags")
        expect(tags.locator(".set-tick")).to_have_text(["fast", "small", "gone (not found)"])
        expect(tags.locator(".set-tick .set-mark")).to_have_count(2)
        expect(tags.get_by_role("checkbox", name="gone (not found)")).to_be_checked()
        tags.get_by_role("checkbox", name="small").check()
        expect(page.locator("#settings-saved")).to_have_text("Saved")
        tags.get_by_role("checkbox", name="gone (not found)").click()
        expect(tags.locator(".set-tick")).to_have_text(["fast", "small"])
        assert json.loads(str(stored(kernel, "offered-setting.tags"))) == ["small"]

        page.locator("details.set-advanced summary").click()
        listed = page.locator('.set-list[data-key="offered-setting.tags"]')
        expect(listed.locator(".set-entry")).to_have_count(1)
        listed.get_by_role("button", name="Add a tag").click()
        listed.get_by_label("Tag", exact=True).fill("own")
        listed.get_by_role("button", name="Add tag", exact=True).click()
        expect(tags.locator(".set-tick")).to_have_text(["fast", "small", "own (not found)"])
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
