"""The mark at the start of a session's row and before its name in the bar: its kind's icon,
or the plain one, its harness's mark on the corner, and a frame for PRoot."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run
from tests.test_agent_kinds import write
from tests.test_session_marks import marked_plugin

MOMENT = "2026-12-01T10:00:00Z"
PROOT = "Runs in PRoot with separate user settings"
SESSIONS: list[tuple[str, str, str, dict[str, object]]] = [
    ("helpful", "Draft the release notes", "fake", {"kind": "helpful-assistant"}),
    ("plain", "Tidy the build", "claude-code", {}),
    ("general", "Answer the mail", "codex", {"kind": "general"}),
    ("proot", "Check the login", "copilot", {"runInProot": True}),
    ("marked", "Plot the figures", "marked", {"kind": "tester"}),
]


def plant(data: Path) -> None:
    records: list[dict[str, object]] = [
        {
            "id": id,
            "name": name,
            "harness": harness,
            "place": "fake",
            "folder": "/work",
            "created": MOMENT.replace("10:", f"1{index}:"),
            "active": MOMENT,
            **fields,
        }
        for index, (id, name, harness, fields) in enumerate(SESSIONS)
    ]
    data.mkdir()
    (data / "sessions.json").write_text(json.dumps({"sessions": records}))
    write(data, "tester.md", "---\nname: Tester\nicon: rocket-ship\n---\nTest it.\n")
    marked_plugin(data / "plugins", "marked", "mark.svg")


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    data = tmp_path / "data"
    plant(data)
    with served(data, free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture(params=["light", "dark"])
def opened(request: pytest.FixtureRequest, browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme=request.param), kernel.address)
    yield opened
    opened.close()


def test_each_row_starts_with_its_kinds_icon_and_its_harnesss_mark(opened: Opened) -> None:
    page = opened.page
    shown = {}
    for _, name, _, _ in SESSIONS:
        mark = opened.row(name).locator(".session-mark")
        expect(mark).to_be_visible()
        corner = mark.locator(".harness-mark")
        shown[name] = (
            mark.get_attribute("data-icon"),
            corner.text_content(),
            mark.get_attribute("title"),
        )

    assert shown == {
        "Draft the release notes": ("assistant", "F", "Helpful assistant\nFake"),
        "Tidy the build": ("plain", "CC", "Claude Code"),
        "Answer the mail": ("plain", "C", "General\nCodex"),
        "Check the login": ("plain", "GC", f"GitHub Copilot\n{PROOT}"),
        "Plot the figures": ("plain", "", "Tester\nMarked agent"),
    }
    drawing = opened.row("Plot the figures").locator(".harness-drawing")
    expect(drawing).to_have_css("mask-image", re.compile(r'url\(".*/plugins/marked/mark\.svg"\)'))
    framed = re.compile("proot")
    expect(opened.row("Check the login").locator(".session-mark")).to_have_class(framed)
    expect(opened.row("Tidy the build").locator(".session-mark")).not_to_have_class(framed)
    assert page.evaluate("fetch('/plugins/marked/mark.svg').then((reply) => reply.status)") == 200


def test_the_harness_kind_and_proot_are_words_for_a_screen_reader(opened: Opened) -> None:
    expect(opened.row("Tidy the build").locator(".row-main")).to_have_accessible_name(
        re.compile(r"^Tidy the build.*Claude Code")
    )
    expect(opened.row("Check the login").locator(".row-main")).to_have_accessible_name(
        re.compile(f"GitHub Copilot.*{PROOT}")
    )
    kind = opened.row("Draft the release notes").locator(".kind")
    expect(kind).to_have_text("Helpful assistant")
    harness = opened.row("Tidy the build").locator(".row-facts .harness")
    expect(harness).to_have_css("position", "absolute")
    expect(harness).to_have_css("width", "1px")


def test_the_name_keeps_its_room_and_the_mark_sits_before_it(opened: Opened) -> None:
    for _, name, _, _ in SESSIONS:
        expect(opened.row(name).locator(".row-name")).to_be_visible()
    boxes = opened.page.evaluate(
        """() => [...document.querySelectorAll('.row-main')].map((main) => [main, '.session-mark',
            '.row-name'].map((part) => (typeof part === 'string' ? main.querySelector(part) : part)
            .getBoundingClientRect().toJSON()))"""
    )

    assert len(boxes) == len(SESSIONS)
    for main, mark, title in boxes:
        assert title["x"] - main["x"] == pytest.approx(28)
        assert mark["x"] + mark["width"] <= title["x"]
        assert title["y"] <= mark["y"] + mark["height"] / 2 <= title["y"] + title["height"]


def test_the_bar_shows_the_chosen_sessions_mark_beside_its_name(opened: Opened) -> None:
    page = opened.page
    bar = page.locator("#session-mark")
    expect(bar).to_be_hidden()
    opened.row("Check the login").locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Check the login")
    expect(bar).to_be_visible()
    expect(bar).to_have_attribute("aria-label", f"GitHub Copilot, {PROOT}")
    expect(bar.locator(".session-mark")).to_have_class(re.compile("proot"))
    expect(bar.locator(".harness-mark")).to_have_text("GC")
    opened.row("Draft the release notes").locator(".row-main").click()
    expect(bar).to_have_attribute("aria-label", "Helpful assistant, Fake")
    expect(bar.locator(".session-mark")).to_have_attribute("data-icon", "assistant")


def test_a_mark_is_worked_out_from_the_names_the_kernel_gave(browser: Browser) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const { markLetters, markOf, markWords } = await import('/session-mark.js');
            const names = {
                harnesses: new Map([['h', 'Some Agent Tool'], ['d', 'Drawn']]),
                marks: new Map([['h', null], ['d', '/plugins/d/mark.svg']]),
                kinds: new Map([['k', { name: 'Kind', icon: 'review' }],
                    ['odd', { name: 'Odd', icon: 'toString' }]]),
            };
            const marks = [
                { harness: 'h', kind: 'k' },
                { harness: 'd', kind: 'odd', runInProot: true },
                { harness: 'gone', kind: 'removed' },
            ].map((session) => markOf(session, names));
            const bare = markOf({ harness: 'h' }, { harnesses: new Map() });
            const letters = ['  élan vital  ', 'One', '', 'a b c'].map(markLetters);
            return { marks, words: marks.map(markWords), bare, letters };
            """,
        )

    assert [(m["icon"], m["drawing"], m["letters"], m["proot"]) for m in result["marks"]] == [
        ("review", None, "SA", False),
        ("plain", "/plugins/d/mark.svg", "D", True),
        ("plain", None, "G", False),
    ]
    assert result["words"] == [
        ["Kind", "Some Agent Tool"],
        ["Odd", "Drawn", PROOT],
        ["removed", "gone"],
    ]
    assert result["bare"] == {
        "kind": None,
        "icon": "plain",
        "harness": "h",
        "drawing": None,
        "letters": "H",
        "proot": False,
    }
    assert result["letters"] == ["ÉV", "O", "?", "AB"]
