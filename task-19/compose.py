"""Put the cockpit's Settings window and Qoqpit's side by side, one image per theme."""

import base64
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

SHOTS = Path(sys.argv[1])
PAIRS = [("settings", "cockpit-settings", "qoqpit-settings"), ("plugin", "cockpit-settings", "qoqpit-plugin")]


def data(name: str) -> str:
    return "data:image/png;base64," + base64.b64encode((SHOTS / name).read_bytes()).decode()


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(device_scale_factor=1)
        for kind, left, right in PAIRS:
            for theme in ("light", "dark"):
                background = "#fff" if theme == "light" else "#111"
                ink = "#1f1f1f" if theme == "light" else "#ececec"
                page.set_content(f"""
                  <body style="margin:0;background:{background};color:{ink};font:600 14px system-ui">
                  <div id="pair" style="display:inline-flex;gap:24px;padding:16px">
                    <figure style="margin:0"><figcaption style="margin-bottom:8px">Ona cockpit ({theme})</figcaption>
                      <img src="{data(f'{left}-{theme}.png')}" style="display:block;width:820px;border:1px solid #8888"></figure>
                    <figure style="margin:0"><figcaption style="margin-bottom:8px">Qoqpit ({theme})</figcaption>
                      <img src="{data(f'{right}-{theme}.png')}" style="display:block;width:820px;border:1px solid #8888"></figure>
                  </div></body>""")
                page.locator("#pair").screenshot(path=SHOTS / f"side-by-side-{kind}-{theme}.png")
        browser.close()


main()
