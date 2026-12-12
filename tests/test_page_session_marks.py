"""The mark at the start of a session's row and before its name in the bar, where it is
Switch agent's button: its kind's icon with its harness's mark on the corner, or that mark
alone, and a frame for PRoot."""

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, WebSocketRoute, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules, run
from tests.test_agent_kinds import write
from tests.test_page_sleep import until
from tests.test_session_marks import marked_plugin

MOMENT = "2026-12-01T10:00:00Z"
PROOT = "Runs in PRoot with separate user settings"
SESSIONS: list[tuple[str, str, str, dict[str, object]]] = [
    ("helpful", "Draft the release notes", "fake", {"kind": "helpful-assistant"}),
    ("plain", "Tidy the build", "claude-code", {}),
    ("general", "Answer the mail", "codex", {"kind": "general"}),
    ("proot", "Check the login", "copilot", {"runInProot": True}),
    ("marked", "Plot the figures", "marked", {"kind": "tester"}),
    ("reviewed", "Review the change", "codex", {"kind": "reviewer", "runInProot": True}),
]
# Each mark's icon, the letters on its corner ("" for a drawing there, None for the
# harness's drawing alone), the plugin whose drawing it shows and its tooltip.
MARKS: dict[str, tuple[str, str | None, str | None, str]] = {
    "Draft the release notes": ("assistant", "F", None, "Helpful assistant\nFake"),
    "Tidy the build": ("plain", None, "claude-code", "Claude Code"),
    "Answer the mail": ("plain", None, "codex", "General\nCodex"),
    "Check the login": ("plain", None, "copilot", f"GitHub Copilot\n{PROOT}"),
    "Plot the figures": ("plain", None, "marked", "Tester\nMarked agent"),
    "Review the change": ("review", "", "codex", f"Reviewer\nCodex\n{PROOT}"),
}
FRAMES = """(mark) => [mark, mark.querySelector('.harness-mark')].map((node) => node
    && getComputedStyle(node, '::before').content !== 'none')"""


def logo(plugin: str) -> re.Pattern[str]:
    return re.compile(f'url\\(".*/plugins/{plugin}/mark\\.svg"\\)')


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
    write(data, "general.md", "---\nname: General\n---\nHelp.\n")
    write(data, "reviewer.md", "---\nname: Reviewer\nicon: review\n---\nReview it.\n")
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
    # Why: a row is drawn again as each list the sidebar reads comes, so each part is
    # awaited until it shows what all the lists give, not read once from an earlier draw.
    for name, (icon, letters, plugin, title) in MARKS.items():
        mark = opened.row(name).locator(".session-mark")
        expect(mark).to_have_attribute("data-icon", icon)
        expect(mark).to_have_attribute("title", title)
        if letters is None:
            expect(mark).to_have_class(re.compile("agent-only"))
            expect(mark.locator(":scope > svg, .harness-mark")).to_have_count(0)
            expect(mark.locator(":scope > .harness-drawing")).to_have_css("width", "15px")
        else:
            expect(mark).not_to_have_class(re.compile("agent-only"))
            expect(mark.locator(".harness-mark")).to_have_text(letters)
        if plugin is not None:
            expect(mark.locator(".harness-drawing")).to_have_css("mask-image", logo(plugin))
    framed = re.compile("proot")
    expect(opened.row("Check the login").locator(".session-mark")).to_have_class(framed)
    expect(opened.row("Tidy the build").locator(".session-mark")).not_to_have_class(framed)
    assert page.evaluate("fetch('/plugins/marked/mark.svg').then((reply) => reply.status)") == 200
    for plugin in ("claude-code", "codex", "copilot"):
        address = f"/plugins/{plugin}/mark.svg"
        assert page.evaluate(f"fetch('{address}').then((reply) => reply.status)") == 200


def test_proot_frames_the_harnesss_mark_alone_or_on_the_corner(opened: Opened) -> None:
    alone = opened.row("Check the login").locator(".session-mark")
    expect(alone).to_have_class(re.compile("agent-only"))
    corner = opened.row("Review the change").locator(".harness-mark .harness-drawing")
    expect(corner).to_have_css("mask-image", logo("codex"))

    def frames() -> dict[str, list[bool | None]]:
        return {
            name: opened.row(name).locator(".session-mark").evaluate(FRAMES)
            for name in ("Check the login", "Review the change", "Tidy the build")
        }

    # Why: the rows are drawn again as each list the sidebar reads comes.
    until(
        frames,
        {
            "Check the login": [True, None],
            "Review the change": [False, True],
            "Tidy the build": [False, None],
        },
    )


def holding_kinds(context: BrowserContext) -> Callable[[], None]:
    """Hold the kernel's answers to `kernel.agentKinds.list` on their way to the page, and
    give the function that lets them through."""
    held: list[tuple[WebSocketRoute, str | bytes]] = []
    asked: set[object] = set()
    state = {"holding": True}

    def route(page_side: WebSocketRoute) -> None:
        kernel_side = page_side.connect_to_server()

        def to_kernel(message: str | bytes) -> None:
            if isinstance(message, str) and '"kernel.agentKinds.list"' in message:
                asked.add(json.loads(message).get("id"))
            kernel_side.send(message)

        def to_page(message: str | bytes) -> None:
            answer = json.loads(message) if isinstance(message, str) else {}
            if state["holding"] and isinstance(answer, dict) and answer.get("id") in asked:
                held.append((page_side, message))
                return
            page_side.send(message)

        page_side.on_message(to_kernel)
        kernel_side.on_message(to_page)

    def let_through() -> None:
        state["holding"] = False
        for page_side, message in held:
            page_side.send(message)

    context.route_web_socket(re.compile(r"^wss?://"), route)
    return let_through


def test_a_kinds_icon_comes_when_the_kinds_come_after_the_sessions(
    browser: Browser, kernel: Served
) -> None:
    context = browser.new_context()
    let_through = holding_kinds(context)
    opened = Opened(context, kernel.address)
    mark = opened.row("Draft the release notes").locator(".session-mark")
    expect(mark).to_have_attribute("data-icon", "plain")
    expect(mark).to_have_attribute("title", "helpful-assistant\nFake")

    let_through()
    expect(mark).to_have_attribute("data-icon", "assistant")
    expect(mark).to_have_attribute("title", "Helpful assistant\nFake")
    opened.close()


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


def test_a_row_is_one_line_with_the_dot_and_the_mark_before_the_name(opened: Opened) -> None:
    for _, name, _, _ in SESSIONS:
        expect(opened.row(name).locator(".row-name")).to_be_visible()
    boxes = opened.page.evaluate(
        """() => [...document.querySelectorAll('#sessions .row-main')].map((main) => [main, '.dot',
            '.session-mark', '.row-name'].map((part) => (typeof part === 'string'
            ? main.querySelector(part) : part).getBoundingClientRect().toJSON()))"""
    )

    assert len(boxes) == len(SESSIONS)
    for main, dot, mark, title in boxes:
        assert title["x"] - main["x"] == pytest.approx(45)
        assert dot["x"] + dot["width"] <= mark["x"]
        assert mark["x"] + mark["width"] <= title["x"]
        assert main["height"] == pytest.approx(32)
        assert title["y"] <= mark["y"] + mark["height"] / 2 <= title["y"] + title["height"]


def test_the_bar_shows_the_chosen_sessions_mark_beside_its_name_as_switch_agent(
    opened: Opened,
) -> None:
    page = opened.page
    bar = page.locator("#session-switch")
    expect(bar).to_be_hidden()
    opened.row("Check the login").locator(".row-main").click()
    expect(page.locator("#title")).to_have_text("Check the login")
    expect(bar).to_be_visible()
    expect(page.locator("#session-mark")).to_be_hidden()
    expect(page.locator("#session-mark")).to_have_attribute(
        "aria-label", f"GitHub Copilot, {PROOT}"
    )
    expect(bar).to_have_accessible_name(f"GitHub Copilot, {PROOT}. Switch agent")
    expect(bar.locator(".session-mark")).to_have_class(re.compile("proot"))
    expect(bar.locator(".session-mark")).to_have_class(re.compile("agent-only"))
    expect(bar.locator(".harness-drawing")).to_have_css("mask-image", logo("copilot"))
    opened.row("Draft the release notes").locator(".row-main").click()
    expect(bar).to_have_accessible_name("Helpful assistant, Fake. Switch agent")
    expect(bar.locator(".session-mark")).to_have_attribute("data-icon", "assistant")
    # The harness's logo on the corner is 11 px in the head, as the cockpit's, 10 in a row.
    expect(bar.locator(".harness-mark")).to_have_css("height", "11px")
    corner = opened.row("Draft the release notes").locator(".harness-mark")
    expect(corner).to_have_css("height", "10px")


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
