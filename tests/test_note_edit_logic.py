"""The logic of the person's note editor, run as modules in a browser: the editing frame's
document and the content taken back from it without what the editor added, the addresses a
link may have, a note started by hand, and a refusal because the note moved on."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

SETUP = """
const edit = await import('/note-edit-model.js');
const parsed = (html) => new DOMParser().parseFromString(html, 'text/html');
"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    return page.evaluate(f"async () => {{ {SETUP}\n{body} }}")


def test_the_editing_frame_holds_the_note_editable_and_gives_back_only_its_content(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const parts = '<style>p{color:red}</style><h1>Plan</h1><p>Read <b>it</b>.</p>'
          + '<svg viewBox="0 0 4 4"><circle r="2"></circle></svg>';
        const tokens = { '--surface': '#000' };
        const html = edit.editingDocument(parts, { theme: 'dark', tokens });
        const doc = parsed(html);
        const locked = [...doc.querySelectorAll('[contenteditable="false"]')]
          .map((node) => node.localName);
        const back = edit.editedContent(doc, edit.isWhole(parts));
        const script = Object.assign(doc.createElement('script'), { textContent: 'x()' });
        doc.querySelector('p').append(script);
        doc.querySelector('h1').setAttribute('onclick', 'x()');
        const cleaned = edit.editedContent(doc, false);
        const whole = '<!doctype html><html lang="pl"><head><title>T</title></head>'
          + '<body><p>A</p></body></html>';
        const wholeDoc = parsed(edit.editingDocument(whole));
        return {
          policy: doc.head.firstElementChild.getAttribute('content'),
          root: doc.getElementById('qoqpit-edit-style').textContent.slice(0, 40),
          editable: doc.body.getAttribute('contenteditable'),
          locked,
          back,
          cleaned,
          isWhole: [edit.isWhole(parts), edit.isWhole(whole), edit.isWhole('  <HTML>')],
          whole: edit.editedContent(wholeDoc, true),
        };
        """,
    )

    assert result["policy"] == "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    assert result["root"] == ":root{--surface:#000;--note-scheme:dark}"
    assert result["editable"] == "true"
    assert result["locked"] == ["svg"]
    assert result["back"] == (
        "<style>p{color:red}</style><h1>Plan</h1><p>Read <b>it</b>.</p>"
        '<svg viewBox="0 0 4 4"><circle r="2"></circle></svg>'
    )
    assert "script" not in result["cleaned"]
    assert "onclick" not in result["cleaned"]
    assert result["isWhole"] == [False, True, True]
    assert result["whole"] == (
        '<!doctype html>\n<html lang="pl"><head><title>T</title></head><body><p>A</p></body></html>'
    )


def test_a_link_leads_to_a_site_an_address_or_a_part_of_the_note(page: Page) -> None:
    result = run(
        page,
        """
        const typed = ['https://e.com/a', ' mailto:a@e.com ', '#part', 'e.com/docs',
          'javascript:alert(1)', 'data:text/html,x', 'two words', ''];
        return typed.map((each) => edit.linkAddress(each));
        """,
    )

    assert result == [
        "https://e.com/a",
        "mailto:a@e.com",
        "#part",
        "https://e.com/docs",
        None,
        None,
        None,
        None,
    ]


def test_a_note_started_by_hand_and_a_save_refused_because_the_note_moved_on(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const note = { version: 3, written: null };
        return {
          started: edit.startedContent('Plan <b>& more</b>'),
          moved: [
            edit.movedTo({ data: { reason: 'stale', version: '3' } }),
            edit.movedTo({ data: { reason: 'a note may not hold the element <script>' } }),
            edit.movedTo(new Error('lost')),
          ],
          said: edit.conflictText(note, 'Planner'),
        };
        """,
    )

    assert result["started"] == "<h1>Plan &lt;b&gt;&amp; more&lt;/b&gt;</h1>"
    assert result["moved"] == [3, None, None]
    assert result["said"] == (
        "This note changed while you edited it: version 3 was written by Planner."
    )
