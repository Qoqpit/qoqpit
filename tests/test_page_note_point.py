"""An agent shows a note of its session and points at a part of it, in a browser against a
kernel with the fake harness, through the public API as the agent's note command calls it:
the note opened beside the chat of the pages that show the session, a heading framed with its
whole section and scrolled into view, the frame going when the answer has ended, on the next
point, on clear, on the person's own scroll or click in the note, on a new version and when
the note is read aloud, but not on a change of theme; refusals that move nothing; a note
kept for the session while no page shows it, opened once when it is next opened; and no move
of a page the person has moved elsewhere. Finding a part in a note is tested as a module."""

import json
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness, Finishes, Takes
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import key
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.test_chat_page import play
from tests.test_page_sleep import until
from tests.test_voice_page import STAND_INS

TITLE = "Release checklist"
FILLER = "".join(f"<p>Earlier check {n} is done and signed off by its owner.</p>" for n in range(8))
CONTENT = (
    f"<h1>{TITLE}</h1><p>What has to be true before <strong>acme-shop 4.2</strong> goes out.</p>"
    "<h2>Ready</h2><ul><li>Sign-in keeps the page people came from.</li>"
    "<li>The basket survives a sign-in.</li></ul>"
    '<h2 id="export">Export</h2><p>The table fits on one page. The footer still names version '
    "4.1, so the export waits for that fix.</p><pre><code>npm run export:pdf</code></pre>"
    '<p id="last">The PDF goes to the release page with the notes.</p>'
    f"<h2>History</h2>{FILLER}"
    '<h2 id="follow-up">Follow-up</h2><ul><li>Review the sharing settings of the release page.'
    "</li><li>Docs refresh: two pages left.</li></ul>"
)
MARK = "#qoqpit-note-point"
# The frame's box and those of the parts it should hold, in the note's own view.
BOXES = """(frame, ids) => {
    const doc = frame.contentDocument;
    const box = (node) => { const r = node.getBoundingClientRect(); return [r.top, r.bottom]; };
    const mark = doc.getElementById('qoqpit-note-point');
    return {
        mark: mark ? box(mark) : null,
        parts: ids.map((id) => box(doc.getElementById(id))),
        view: frame.contentWindow.innerHeight,
    };
}"""


class Agent:
    """The agent of a session, calling the kernel with its key as its note command does."""

    def __init__(self, kernel: Served, place: FakePlace, session: str) -> None:
        self.kernel, self.key, self.session = kernel, key(place, session), session

    def ask(self, method: str, **params: Any) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": 1, "method": f"kernel.notes.{method}", "params": params}
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.kernel.port}/api/v1",
            data=json.dumps({**body, "params": {"key": self.key, **params}}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as reply:
            answer: dict[str, Any] = json.load(reply)
        return answer

    def done(self, method: str, **params: Any) -> dict[str, Any]:
        answer = self.ask(method, **params)
        assert "result" in answer, answer
        result: dict[str, Any] = answer["result"]
        return result

    def refused(self, method: str, **params: Any) -> str:
        answer = self.ask(method, **params)
        assert "error" in answer, answer
        reason: str = answer["error"]["data"]["reason"]
        return reason


@pytest.fixture
def local() -> FakePlace:
    return FakePlace("local", "This computer")


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness(), place=local) as serving:
        for name in ("Release notes", "Build checks"):
            params = {"harness": "fake", "place": "local", "folder": "/work", "name": name}
            serving.call("kernel.sessions.create", params)
        mine, theirs = sessions(serving)
        for title, content, holder in (
            (TITLE, CONTENT, mine),
            ("Old plan", "<p>Old.</p>", mine),
            ("Theirs", "<p>Theirs.</p>", theirs),
        ):
            params = {"title": title, "content": content, "session": holder}
            serving.call("kernel.notes.create", params)
        yield serving


def sessions(kernel: Served) -> tuple[str, str]:
    found = {s["name"]: s["id"] for s in kernel.call("kernel.sessions.list")["sessions"]}
    return found["Release notes"], found["Build checks"]


def agent(kernel: Served, place: FakePlace) -> Agent:
    return Agent(kernel, place, sessions(kernel)[0])


def opened(browser: Browser, kernel: Served, name: str, *, voice: bool = False) -> Opened:
    context = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 900})
    if voice:
        context.add_init_script(STAND_INS.read_text())
    shown = Opened(context, kernel.address)
    choose(kernel, shown, name)
    return shown


def choose(kernel: Served, shown: Opened, name: str) -> None:
    """The person chooses the session; the page has told the kernel once it belongs to it."""
    shown.row(name).locator(".row-main").click()
    expect(shown.page.locator("#title")).to_have_text(name)
    id = dict(zip(("Release notes", "Build checks"), sessions(kernel), strict=True))[name]
    until(lambda: belonging(kernel, id) > 0, wanted=True)


def belonging(kernel: Served, id: str) -> int:
    """How many open pages the kernel counts as the session's, read from the test's thread."""
    assert kernel.kernel is not None
    pages = list(kernel.kernel.pages.shown.items())
    return sum(id in (s.session, s.follows) and not c.closed.is_set() for c, s in pages)


def note(page: Page) -> Locator:
    return page.frame_locator("#note iframe").locator("h1")


def marks(page: Page) -> Locator:
    return page.frame_locator("#note iframe").locator(MARK)


def boxes(page: Page, *ids: str) -> dict[str, Any]:
    found: dict[str, Any] = page.locator("#note iframe").evaluate(BOXES, list(ids))
    return found


def test_an_agent_opens_its_note_and_frames_a_whole_section_in_view_while_it_answers(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    me = agent(kernel, local)
    shown = opened(browser, kernel, "Release notes")
    page = shown.page
    expect(page.locator("#note")).to_be_hidden()
    play(kernel, me.session, Takes("Where is the export check?"))

    assert me.done("open", note="release checklist") == {
        "id": "release-checklist",
        "title": TITLE,
        "pages": 1,
        "kept": False,
        "said": f"{TITLE!r} is open beside the chat on 1 page",
    }
    expect(note(page)).to_have_text(TITLE)
    framed = {"pages": 1, "said": f"Framed the part in “{TITLE}”."}
    assert me.done("point", part="Export") == framed

    expect(marks(page)).to_have_count(1)
    found = boxes(page, "export", "last", "follow-up")
    (top, bottom), parts = found["mark"], found["parts"]
    (heading, _), (_, last), (follow, _) = parts
    assert top < heading
    assert last < bottom < follow
    me.done("point", part="Follow-up")
    expect(marks(page)).to_have_count(1)
    until(lambda: 0 <= boxes(page, "follow-up")["mark"][0] < boxes(page)["view"], wanted=True)
    page.wait_for_timeout(4500)
    expect(marks(page)).to_have_count(1)

    play(kernel, me.session, Finishes())
    expect(marks(page)).to_have_count(0, timeout=8000)
    shown.close()


def test_the_frame_goes_on_clear_on_the_persons_scroll_or_click_and_on_a_new_version(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    me = agent(kernel, local)
    shown = opened(browser, kernel, "Release notes")
    page = shown.page
    play(kernel, me.session, Takes("Show me the checklist"))
    me.done("open", note=TITLE)
    expect(note(page)).to_have_text(TITLE)

    me.done("point", part="#export")
    expect(marks(page)).to_have_count(1)
    assert me.done("clearPoint") == {"pages": 1, "said": "The note shows no frame now."}
    expect(marks(page)).to_have_count(0)

    me.done("point", part="The basket survives")
    page.locator("#note iframe").hover()
    page.mouse.wheel(0, 120)
    expect(marks(page)).to_have_count(0)

    me.done("point", part="Ready")
    note(page).click()
    expect(marks(page)).to_have_count(0)

    me.done("point", part="Export")
    kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": "dark"})
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.wait_for_timeout(300)
    expect(marks(page)).to_have_count(1)
    current = kernel.call("kernel.notes.get", {"id": "release-checklist"})["version"]
    written = {"content": CONTENT + "<p>New.</p>", "base": current, "person": True}
    kernel.call("kernel.notes.write", {"id": "release-checklist", **written})
    expect(page.frame_locator("#note iframe").get_by_text("New.")).to_be_visible()
    expect(marks(page)).to_have_count(0)
    shown.close()


def test_reading_the_note_aloud_takes_the_frame_away(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    me = agent(kernel, local)
    shown = opened(browser, kernel, "Release notes", voice=True)
    page = shown.page
    play(kernel, me.session, Takes("Read it to me"))
    me.done("open", note=TITLE)
    me.done("point", part="Export")
    expect(marks(page)).to_have_count(1)

    page.locator("#note .note-toolbar .note-read").click()
    expect(page.locator("#note .note-reading")).to_be_visible()
    expect(marks(page)).to_have_count(0)
    shown.close()


def test_a_part_or_note_that_is_not_there_is_refused_and_nothing_moves(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    me = agent(kernel, local)
    shown = opened(browser, kernel, "Release notes")
    page = shown.page
    no_note = me.refused("point", part="Export")
    me.done("open", note=TITLE)
    expect(note(page)).to_have_text(TITLE)

    assert no_note == "no page took it: This page shows no note of this session; open one first"
    assert me.refused("point", part="A banana split recipe") == (
        f"no page took it: Nothing in “{TITLE}” matches that text"
    )
    assert me.refused("point", part="#nowhere") == (
        f"no page took it: Nothing in “{TITLE}” matches that id"
    )
    assert me.refused("point", part="Old", note="Old plan") == (
        f"no page took it: This page shows another note, “{TITLE}”"
    )
    assert me.refused("open", note="Theirs") == "this session does not hold the note 'Theirs'"
    page.wait_for_timeout(300)
    expect(marks(page)).to_have_count(0)
    expect(note(page)).to_have_text(TITLE)
    expect(page.locator("#title")).to_have_text("Release notes")
    shown.close()


def test_a_note_opened_while_no_page_shows_the_session_opens_once_it_is_next_opened(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    me = agent(kernel, local)
    shown = opened(browser, kernel, "Build checks")
    page = shown.page

    kept = me.done("open", note=TITLE)
    assert (kept["pages"], kept["kept"]) == (0, True)
    assert kept["said"] == f"no page shows this session now; {TITLE!r} opens when it is next opened"
    page.wait_for_timeout(300)
    expect(page.locator("#title")).to_have_text("Build checks")
    expect(page.locator("#note")).to_be_hidden()

    choose(kernel, shown, "Release notes")
    expect(note(page)).to_have_text(TITLE)
    assert kernel.kernel is not None
    until(lambda: kernel.kernel is not None and kernel.kernel.pages.kept == {}, wanted=True)
    other = opened(browser, kernel, "Release notes")
    other.page.wait_for_timeout(300)
    expect(other.page.locator("#note")).to_be_hidden()
    other.close()
    shown.close()


def test_an_agent_moves_only_its_own_sessions_pages_and_none_the_person_moved(
    browser: Browser, kernel: Served, local: FakePlace
) -> None:
    me = agent(kernel, local)
    mine, theirs = opened(browser, kernel, "Release notes"), opened(browser, kernel, "Build checks")

    assert me.done("open", note=TITLE)["pages"] == 1
    expect(note(mine.page)).to_have_text(TITLE)
    expect(theirs.page.locator("#title")).to_have_text("Build checks")
    expect(theirs.page.locator("#note")).to_be_hidden()

    choose(kernel, mine, "Build checks")
    until(lambda: belonging(kernel, me.session), 0)
    kept = me.done("open", note="Old plan")
    assert (kept["pages"], kept["kept"]) == (0, True)
    assert me.refused("point", part="Old") == "no page took it: no open page shows this session"
    mine.page.wait_for_timeout(300)
    for page in (mine.page, theirs.page):
        expect(page.locator("#title")).to_have_text("Build checks")
    theirs.close()
    mine.close()


NOTE = """
<h1>Plan</h1><p>Intro words here.</p>
<h2 id="a">Export</h2><p>The table fits on <em>one page</em> now.</p><pre>npm run export</pre>
<h3>Detail</h3><p>Small print.</p>
<h2>Next</h2><p>Docs refresh: two pages left.</p><p><del class="q-del">Gone words</del> kept.</p>
"""


def test_a_part_is_found_by_id_heading_quote_or_words_and_a_heading_frames_its_section(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        found = page.evaluate(
            """async (html) => {
                const { notePart, partRun } = await import('/note-point.js');
                const doc = new DOMParser().parseFromString(html, 'text/html');
                const named = (part) => {
                    const node = notePart(doc, part);
                    return node && `${node.tagName}:${node.textContent.slice(0, 12)}`;
                };
                const run = partRun(notePart(doc, 'Export')).map((node) => node.tagName);
                return {
                    id: named('#a'), heading: named('export'),
                    quote: named('“fits on one page”'), words: named('table fits one page'),
                    code: named('npm run export'),
                    removed: named('Gone words'), none: named('banana split'),
                    missing: named('#b'), blank: named('  '), run,
                };
            }""",
            NOTE,
        )
    assert found == {
        "id": "H2:Export",
        "heading": "H2:Export",
        "quote": "P:The table fi",
        "words": "P:The table fi",
        "code": "PRE:npm run expo",
        "removed": None,
        "none": None,
        "missing": None,
        "blank": None,
        "run": ["H2", "P", "PRE", "H3", "P"],
    }
