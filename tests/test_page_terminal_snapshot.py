"""A new view reconstructs a running terminal's main and alternate buffers."""

import sys
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from tests.head import view_button
from tests.page import Opened
from tests.test_page_terminal import screen, shell, start
from tests.test_page_terminal_detach import running_machine

PROGRAM = r"""
import os
import tty

tty.setraw(0)
os.write(1, b'\r\n'.join(f'History {line:03}'.encode() for line in range(80)))
os.write(1, b'\r\nNormal buffer\x1b[?1h\x1b[?1049h\x1b[HAlternate buffer')

while keys := os.read(0, 256):
    if keys == b'#':
        os.write(1, b'\x1b[?1049l')
    elif keys == b'?':
        os.write(1, b'\r\nQuery pending\x1b[3;7H\x1b[6')
        if os.read(0, 1) != b'>':
            raise SystemExit(1)
        os.write(1, b'n\r\nQuery ready')
        received = bytearray()
        while chunk := os.read(0, 256):
            received.extend(chunk)
            if received.endswith(b'!'):
                break
        os.write(1, b'\r\nReplies ' + received[:-1].hex().encode())
        os.write(1, b'\r\nAfter CPR 01234')
        os.write(1, b'56789\r\nEnd of output')
    else:
        os.write(1, b'\r\nKey ' + keys.hex().encode())
"""


def open_snapshot(browser: Browser, address: str) -> Opened:
    context = browser.new_context(viewport={"width": 1200, "height": 700})
    opened = Opened(context, address)
    opened.row("Shell").locator(".row-main").click()
    view_button(opened.page, "Chat and terminal").click()
    screen(opened.page).to_contain_text("Alternate buffer")
    return opened


def test_a_reopened_alternate_view_restores_cursor_keys_and_normal_history(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = shell((sys.executable, "-c", PROGRAM))
    with running_machine("local", tmp_path, monkeypatch, harness) as (_, kernel):
        start(kernel, tmp_path / "work")
        opened = open_snapshot(browser, kernel.address)
        page = opened.page
        page.reload()
        screen(page).to_contain_text("Alternate buffer")
        terminal = page.locator("#terminal .xterm")
        terminal.click()
        page.keyboard.press("ArrowUp")
        screen(page).to_contain_text("Key 1b4f41")
        page.keyboard.type("#")
        screen(page).to_contain_text("Normal buffer")
        screen(page).not_to_contain_text("Alternate buffer")

        terminal.hover()
        scrollbar = terminal.locator(".scrollbar.vertical")
        scrollbar.locator(".slider").drag_to(scrollbar, target_position={"x": 7, "y": 1})
        expect(terminal.locator(".xterm-rows")).to_contain_text("History 000")
        expect(terminal.locator(".xterm-rows")).not_to_contain_text("Alternate buffer")
        opened.close()


def test_a_view_opened_during_a_split_query_keeps_its_suffix_out_of_the_screen(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = shell((sys.executable, "-c", PROGRAM))
    with running_machine("local", tmp_path, monkeypatch, harness) as (_, kernel):
        start(kernel, tmp_path / "work")
        first = open_snapshot(browser, kernel.address)
        first.page.locator("#terminal .xterm").click()
        first.page.keyboard.type("?")
        screen(first.page).to_contain_text("Query pending")
        second = open_snapshot(browser, kernel.address)
        screen(second.page).to_contain_text("Query pending")

        second.page.locator("#terminal .xterm").click()
        second.page.keyboard.type(">")
        for opened in (first, second):
            screen(opened.page).to_contain_text("Query ready")
            line = opened.page.locator("#terminal .xterm-rows > div").nth(2)
            expect(line).not_to_contain_text("n")

        second.page.keyboard.press("Shift+F3")
        second.page.keyboard.type("!")
        for opened in (first, second):
            screen(opened.page).to_contain_text("Replies 1b5b333b37521b5b313b3252")
            screen(opened.page).to_contain_text("After CPR 0123456789")
            screen(opened.page).to_contain_text("End of output")
            opened.close()
