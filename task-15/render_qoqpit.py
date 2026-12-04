"""Render Qoqpit's page against an in-process kernel with the fake harness and the same
synthetic sessions as the cockpit's rendering, for side-by-side screenshots."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/workspaces/work/qoqpit-task-15")

from playwright.sync_api import sync_playwright

from qoqpit.testing.fake_harness import FakeHarness, Takes, AsksPermission, Ends
from qoqpit.kernel.harnesses import Usage
from tests.kernel import free_port
from tests.page import served

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")
NAMES = ["Fix the login flow", "Refactor the API client", "Review the release notes", "Analyse the slow test"]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    harness = FakeHarness()
    with tempfile.TemporaryDirectory() as data, served(Path(data), free_port(), harness) as kernel:
        ids = [kernel.call("kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": "/work/app", "name": n})["id"] for n in NAMES]

        async def play() -> None:
            harness.session(ids[0]).play(Takes("Fix it"))
            harness.session(ids[2]).play(Takes("Review"), AsksPermission("Bash", "{}", "c1", Usage("r1", "fake-small", fresh_input=1, output=1)))

        kernel.run(play)
        kernel.call("kernel.sessions.end", {"id": ids[3]})
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            for theme in ("light", "dark"):
                context = browser.new_context(viewport={"width": 1100, "height": 640}, color_scheme=theme)
                context.add_init_script(f"localStorage.setItem('qoqpit.session', '{ids[0]}')")
                page = context.new_page()
                page.on("console", lambda m: print("console:", m.type, m.text))
                page.goto(kernel.address)
                page.wait_for_selector(".row[aria-current='true']")
                page.wait_for_timeout(300)
                page.screenshot(path=OUT / f"qoqpit-page-{theme}.png")
                page.locator("aside").screenshot(path=OUT / f"qoqpit-sidebar-{theme}.png")
                if theme == "light":
                    page.click("#new-session")
                    page.screenshot(path=OUT / "qoqpit-create-light.png")
                context.close()
            browser.close()


main()
