"""A note as a PDF through the public API, with the Chromium of the tests' Playwright named
as the browser for PDFs, which prints it where its sandbox starts and leaves it to the
printer built into Qoqpit where it makes no PDF (test_note_print.py): A4, named after the
title, a long note over several pages, a picture kept, an earlier version, and the reason
when it cannot be made; and the document it prints: the title and the date of the version,
the light theme, no change marks, a wide table within the page and pictures and tables
kept whole."""

import base64
import re
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Browser, sync_playwright

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.note_pdf import POLICY, document, file_name, light_tokens, note_style
from qoqpit.kernel.note_records import Note
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.page_modules import modules, run
from tests.sessions import refusal, running

PICTURE = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
LONG = "<h1>Long</h1>" + "".join(f"<p>Paragraph {n} of the long note.</p>" for n in range(240))
WIDE = (
    "<table><tr>"
    + "".join(f"<th>Column{n}WithAVeryLongHeadingThatHasNoSpaces</th>" for n in range(12))
    + "</tr><tr>"
    + "".join(f"<td>value-{n}-somewhat-long</td>" for n in range(12))
    + "</tr></table>"
)
MOMENT = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)


def playwright_browser(full: Path) -> str:
    """The Chromium of the tests' Playwright at `full`, or the headless shell Playwright
    keeps beside it when only that is installed, as the browser for PDFs."""
    revision = full.parents[1].name.removeprefix("chromium-")
    shells = sorted(
        full.parents[2].glob(f"chromium_headless_shell-{revision}/*/chrome-headless-shell")
    )
    found = next((path for path in (full, *shells) if path.is_file()), None)
    if found is None:
        pytest.fail(f"Playwright's Chromium is not installed at {full}")
    return str(found)


@pytest.fixture(scope="module")
def chromium() -> str:
    """The browser for PDFs, found before the event loop of any test runs."""
    with sync_playwright() as playwright:
        return playwright_browser(Path(playwright.chromium.executable_path))


def plain(pdf: bytes) -> bytes:
    """The PDF with its compressed streams, its object streams among them, unpacked."""
    unpacked = [pdf]
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", pdf, re.DOTALL):
        try:
            unpacked.append(zlib.decompress(stream))
        except zlib.error:
            continue
    return b"\n".join(unpacked)


def pages(pdf: bytes) -> tuple[int, set[tuple[int, int]]]:
    """How many pages the PDF has, and the sizes of its media boxes in points."""
    text = plain(pdf)
    count = len(re.findall(rb"/Type\s*/Page\b(?!s)", text))
    boxes = re.findall(rb"/MediaBox\s*\[([^\]]*)\]", text)
    sizes = {tuple(round(float(value)) for value in box.split()[2:4]) for box in boxes}
    return count, {(width, height) for width, height in sizes}


def pictures(pdf: bytes) -> int:
    """How many pictures the PDF holds, without the masks of their transparency."""
    text = plain(pdf)
    images = len(re.findall(rb"/Subtype\s*/Image", text))
    return images - len(re.findall(rb"/SMask\s+\d+\s+\d+\s+R", text))


async def printed(kernel: Kernel, **params: object) -> tuple[str, bytes]:
    made = await kernel.call("kernel.notes.pdf", params)
    return made["name"], base64.b64decode(made["data"])


@pytest.mark.anyio
async def test_a_note_prints_on_a4_named_after_its_title_over_as_many_pages_as_it_needs(
    tmp_path: Path, chromium: str
) -> None:
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        await kernel.call("kernel.settings.set", {"key": "kernel.pdfBrowser", "value": chromium})
        short = f"<h1>Plan</h1><p>One page.</p><img src='{PICTURE}' width='300' alt='dot'>"
        await kernel.call("kernel.notes.create", {"title": "Login plan / draft", "content": short})
        await kernel.call("kernel.notes.create", {"title": "Long", "content": LONG})
        await kernel.call(
            "kernel.notes.write", {"id": "login-plan-draft", "content": WIDE, "base": 1}
        )

        name, pdf = await printed(kernel, id="login-plan-draft", version=1)
        wide_name, wide = await printed(kernel, id="login-plan-draft")
        long_name, long = await printed(kernel, id="long")

    assert (name, wide_name, long_name) == ("Login plan - draft.pdf",) * 2 + ("Long.pdf",)
    for each in (pdf, wide, long):
        assert each.startswith(b"%PDF-")
        assert pages(each)[1] == {(595, 842)}
    assert pages(pdf)[0] == pages(wide)[0] == 1
    assert pages(long)[0] > 3
    assert pictures(pdf) == 1
    assert list((tmp_path / "pdf").iterdir()) == []


@pytest.mark.anyio
async def test_without_a_browser_the_reason_is_given(tmp_path: Path) -> None:
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        missing = str(tmp_path / "no-browser")
        await kernel.call("kernel.settings.set", {"key": "kernel.pdfBrowser", "value": missing})
        await kernel.call("kernel.notes.create", {"title": "Plan", "content": "<p>x</p>"})

        error = await refusal(kernel, "kernel.notes.pdf", {"id": "plan"})

    assert error.code == REFUSED
    assert error.data["reason"] == f"the browser for PDFs, {missing}, is not on this computer"


def note(content: str, title: str = "Plan <draft>") -> Note:
    return Note(
        id="plan",
        title=title,
        content=content,
        holders=[],
        writer=None,
        version=4,
        created=MOMENT,
        updated=MOMENT,
        written=MOMENT,
    )


def test_the_document_has_the_title_and_date_the_light_theme_and_no_change_marks() -> None:
    page = document(note("<h1>Plan</h1><p>Text.</p>"))
    local = MOMENT.astimezone()

    assert '<p class="q-print-title">Plan &lt;draft&gt;</p>' in page
    assert f"Version 4 · {local.day} {local:%B %Y, %H:%M}" in page
    assert f'content="{POLICY}"' in page
    assert "--note-scheme:light" in page
    assert "--surface: #ffffff" in page
    assert "@page{size:A4" in page
    assert not re.search(r"q-(ins|del|added|changed|removed)\b", page)
    assert file_name(note("", title=" :/ ")) == "plan.pdf"


def test_the_printed_layout_keeps_a_wide_table_within_the_page_and_pictures_whole(
    browser: Browser,
) -> None:
    context = browser.new_context(viewport={"width": 680, "height": 960})
    page = context.new_page()
    page.emulate_media(media="print")
    page.set_content(document(note(f"<p>Text.</p>{WIDE}<img src='{PICTURE}' width='200'>")))
    measured = page.evaluate(
        """() => {
            const table = document.querySelector('table');
            const style = (selector) => getComputedStyle(document.querySelector(selector));
            return {
                fits: table.getBoundingClientRect().right
                    <= document.body.getBoundingClientRect().right + 1,
                table: style('table').breakInside,
                picture: style('img').breakInside,
                font: style('body').fontFamily.length > 0,
                ground: style('html').backgroundColor,
            };
        }"""
    )
    context.close()

    assert measured == {
        "fits": True,
        "table": "avoid",
        "picture": "avoid",
        "font": True,
        "ground": "rgb(255, 255, 255)",
    }


def test_the_print_takes_the_note_style_and_light_tokens_the_page_uses(browser: Browser) -> None:
    with modules(browser) as page:
        shown = run(
            page,
            """
            const { NOTE_STYLE } = await import('/note-document.js');
            const sheet = document.createElement('style');
            sheet.textContent = await (await fetch('/tokens.css')).text();
            document.head.append(sheet);
            const root = getComputedStyle(document.documentElement);
            const names = ['--surface', '--text', '--text-muted', '--line', '--accent'];
            return {
                style: NOTE_STYLE,
                tokens: names.map((name) => `${name}: ${root.getPropertyValue(name).trim()};`),
            };
            """,
        )

    assert note_style() == shown["style"]
    assert all(token in light_tokens() for token in shown["tokens"])
    assert "--surface: #ffffff;" in shown["tokens"]
