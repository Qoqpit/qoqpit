# ruff: noqa: E501 (a script handed to the agent, not a part of the kernel)
"""Capture one local mockup or annotated plate as a 2x lossless PNG."""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path)
    parser.add_argument("png", type=Path)
    parser.add_argument("--width", required=True, type=int, help="Viewport width in CSS pixels")
    parser.add_argument("--height", required=True, type=int, help="Viewport height in CSS pixels")
    parser.add_argument(
        "--plate",
        action="store_true",
        help="Check the screen inside the plate and capture the full page",
    )
    parser.add_argument(
        "--chromium", help="Installed Chromium executable if using a system browser"
    )
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        page = browser.new_page(
            viewport={"width": args.width, "height": args.height}, device_scale_factor=2
        )
        page.goto(args.html.resolve().as_uri())
        page.evaluate("document.fonts.ready")
        if args.plate:
            screen = page.locator("main > img")
            screen.evaluate("img => img.decode()")
            page.wait_for_function("document.documentElement.dataset.ready === 'true'")
            pixels = screen.evaluate("""img => {
                const rect = img.getBoundingClientRect();
                return [img.naturalWidth, img.naturalHeight, Math.round(rect.width * 2), Math.round(rect.height * 2)];
            }""")
            width, height, needed_width, needed_height = pixels
            if width < needed_width or height < needed_height:
                parser.exit(
                    1,
                    f"Screen is {width}x{height} px; this plate needs {needed_width}x{needed_height} px. "
                    "Recapture the screen at its intended viewport and density.\n",
                )
        page.screenshot(
            path=args.png, type="png", scale="device", full_page=args.plate, animations="disabled"
        )
        browser.close()


if __name__ == "__main__":
    main()
