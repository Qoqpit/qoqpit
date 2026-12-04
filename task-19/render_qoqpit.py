"""Render Qoqpit's settings window against a kernel served in this process with the test
plugin that declares one setting of every type, and synthetic values only."""

import sys
import tempfile
from pathlib import Path

REPO, OUT = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO))

from playwright.sync_api import sync_playwright  # noqa: E402

from qoqpit.testing.fake_harness import FakeHarness  # noqa: E402
from tests.kernel import free_port  # noqa: E402
from tests.page import served  # noqa: E402
from tests.test_settings_page import with_plugin  # noqa: E402


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, served(
        with_plugin(Path(folder) / "data"), free_port(), FakeHarness()
    ) as kernel:
        kernel.call("kernel.settings.set", {"key": "every-setting.notify", "value": True})
        kernel.call("kernel.settings.set", {"key": "every-setting.tone", "value": "brisk"})
        kernel.call(
            "kernel.settings.set",
            {"key": "every-setting.serviceKey", "value": "synthetic-placeholder-0000"},
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            for theme in ("light", "dark"):
                context = browser.new_context(
                    viewport={"width": 1180, "height": 760}, color_scheme=theme, timezone_id="UTC"
                )
                page = context.new_page()
                page.goto(kernel.address)
                page.wait_for_selector("body[data-connection=connected]")
                page.click("#open-settings")
                page.wait_for_selector(".set-row")
                page.screenshot(path=OUT / f"qoqpit-settings-{theme}.png")
                page.click('.set-item[data-page="every-setting"]')
                retries = page.locator('.set-row[data-key="every-setting.retries"] input')
                retries.fill("12")
                retries.press("Enter")
                page.wait_for_selector(".set-error")
                page.locator('.set-row[data-key="every-setting.volume"] input').fill("0.75")
                page.locator('.set-row[data-key="every-setting.volume"] input').press("Enter")
                page.wait_for_timeout(200)
                page.screenshot(path=OUT / f"qoqpit-plugin-{theme}.png")
                kernel.call("kernel.settings.reset", {"key": "every-setting.volume"})
                context.close()
            browser.close()


main()
