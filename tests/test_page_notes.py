"""Notes in a browser against a kernel with the fake harness: a note an agent's command
creates shown beside its session's chat, a rewrite marked until it has been open, a note
held by two sessions, and a note drawn safely in the light and the dark theme."""

import json
import subprocess
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, FrameLocator, Page, Route, expect

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.messages import FOLDER_VARIABLE, IDENTITY
from qoqpit.kernel.note_records import Note, NoteChanged, info
from qoqpit.kernel.notes import NOTES_CHANGED
from qoqpit.kernel.session_records import now
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, place
from tests.page import Opened, Served, served
from tests.sessions import create
from tests.test_message_command import shell

SECOND = 1000
COMMAND = Path(str(files("qoqpit.remote").joinpath("note_command.py")))
PLAN = (
    "<h1>Plan</h1><p>Read the login code.</p><p>Fix the redirect.</p>"
    "<svg viewBox='0 0 40 20' width='160'><rect id='box' x='1' y='1' width='18' height='18'/>"
    "<circle cx='30' cy='10' r='8'/></svg>"
)
PLAN_2 = (
    "<h1>Plan</h1><p>Read the login code.</p><p>Fix the redirect after sign-in.</p>"
    "<p>Write a test.</p><svg viewBox='0 0 40 20' width='160'><rect id='box' x='1' y='1' "
    "width='18' height='18'/></svg>"
)


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def kernel(tmp_path: Path, local: FakePlace) -> Iterator[Served]:
    async def prepare(kernel: Kernel) -> None:
        for name in ("Planner", "Reviewer"):
            await create(kernel, place="local", name=name)

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def session(kernel: Served, name: str) -> str:
    sessions = kernel.call("kernel.sessions.list")["sessions"]
    found: str = next(each["id"] for each in sessions if each["name"] == name)
    return found


def agent(local: FakePlace, kernel: Served, name: str, folder: Path) -> Path:
    """The folder the kernel installed the session's commands in, as its agent sees it."""
    prefix = f"{local.LAUNCHES}/{message_launch(session(kernel, name))}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / IDENTITY).write_text(local.files[f"{prefix}/{IDENTITY}"].data.decode())
    return folder


def note(folder: Path, *arguments: str, stdin: str = "") -> Any:
    """The installed note command, run as a program from the agent's shell."""
    done = subprocess.run(
        [str(COMMAND), *arguments],
        input=stdin,
        env=shell(**{FOLDER_VARIABLE: str(folder)}),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def choose(page: Page, name: str) -> None:
    page.locator(".row", has_text=name).locator(".row-main").click()


def shown(page: Page) -> FrameLocator:
    return page.frame_locator("#note iframe")


def view(page: Page, name: str) -> None:
    page.locator("#views button", has_text=name).click()


def test_a_note_an_agent_creates_is_shown_beside_its_chat_within_a_second(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    choose(page, "Planner")
    expect(page.locator("#views")).to_be_hidden()
    planner = agent(local, kernel, "Planner", tmp_path / "planner")

    created = note(planner, "create", "Login plan", stdin=PLAN)

    expect(page.locator("#notes .note-tab")).to_have_text("Login plan", timeout=SECOND)
    expect(page.locator("#note")).to_be_visible(timeout=SECOND)
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#title")).to_have_text("Planner")
    expect(page.locator(".note-title")).to_have_text("Login plan")
    expect(page.locator(".note-about")).to_contain_text("Version 1 · written by Planner")
    expect(shown(page).locator("h1")).to_have_text("Plan", timeout=SECOND)
    expect(shown(page).locator("svg circle")).to_be_visible()
    assert created["id"] == "login-plan"
    assert note(planner, "list") == [
        {k: v for k, v in created.items() if k != "content"},
    ]
    expect(page.locator("#views button[aria-checked=true]")).to_have_text("Note")
    expect(page.locator(".note-new")).to_have_count(0)

    choose(page, "Reviewer")
    expect(page.locator("#notes")).to_be_hidden()
    expect(page.locator("#note")).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Reviewer")


def test_a_rewrite_is_marked_until_the_person_has_had_the_note_open(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    choose(page, "Planner")
    planner = agent(local, kernel, "Planner", tmp_path / "planner")
    first = note(planner, "create", "Login plan", stdin=PLAN)
    expect(shown(page).locator("h1")).to_have_text("Plan")
    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()

    note(planner, "write", first["id"], "--base", "1", stdin=PLAN_2)

    tab = page.locator("#notes .note-tab")
    expect(tab.locator(".note-new")).to_be_visible(timeout=SECOND)
    tab.click()
    frame = shown(page)
    expect(frame.locator("ins.q-ins")).to_have_text(["redirect after sign-in."], timeout=SECOND)
    expect(frame.locator("del.q-del")).to_have_text(["redirect. "])
    expect(frame.locator("p.q-added")).to_have_text("Write a test.")
    expect(frame.locator("p.q-changed")).to_have_count(1)
    expect(frame.locator("p:not([class])")).to_have_text(["Read the login code."])
    expect(tab.locator(".note-new")).to_have_count(0)
    expect(page.locator(".note-about")).to_contain_text("Version 2")

    third = PLAN_2.replace("Write a test.", "Write two tests.")
    note(planner, "write", first["id"], "--base", "2", stdin=third)
    expect(frame.locator("ins.q-ins")).to_have_text(["two tests."], timeout=SECOND)
    expect(frame.locator("del.q-del")).to_have_text(["a test. "])
    expect(frame.locator("p.q-added")).to_have_count(0)

    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()
    view(page, "Note")
    expect(shown(page).locator("p", has_text="Write two tests.")).to_be_visible()
    expect(shown(page).locator(".q-changed, .q-added, ins, del")).to_have_count(0)

    page.reload()
    expect(page.locator("body")).to_have_attribute("data-connection", "connected")
    expect(shown(page).locator("h1")).to_have_text("Plan")
    expect(shown(page).locator("p", has_text="Write two tests.")).to_be_visible()
    expect(shown(page).locator(".q-changed, .q-added, ins, del")).to_have_count(0)
    expect(page.locator(".note-new")).to_have_count(0)


def test_a_rename_updates_the_open_note_heading(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    choose(page, "Planner")
    planner = agent(local, kernel, "Planner", tmp_path / "planner")
    created = note(planner, "create", "Login plan", stdin=PLAN)
    expect(page.locator(".note-title")).to_have_text("Login plan")

    kernel.call("kernel.notes.rename", {"id": created["id"], "title": "Sign-in plan"})

    expect(page.locator("#notes .note-tab")).to_have_text("Sign-in plan")
    expect(page.locator(".note-title")).to_have_text("Sign-in plan")
    expect(page.locator(".note-frame")).to_have_attribute("title", "Sign-in plan")
    expect(page.locator(".note-about")).to_contain_text("Version 1")
    expect(shown(page).locator("h1")).to_have_text("Plan")


def test_a_note_attached_to_a_second_session_is_listed_for_both_until_detached(
    opened: Opened, kernel: Served, local: FakePlace, tmp_path: Path
) -> None:
    page = opened.page
    planner, reviewer = session(kernel, "Planner"), session(kernel, "Reviewer")
    created = note(agent(local, kernel, "Planner", tmp_path / "p"), "create", "Plan", stdin=PLAN)
    choose(page, "Reviewer")
    expect(page.locator("#notes")).to_be_hidden()

    kernel.call("kernel.notes.attach", {"id": created["id"], "session": reviewer})
    expect(page.locator("#notes .note-tab")).to_have_text("Plan")
    page.locator("#notes .note-tab").click()
    expect(shown(page).locator("h1")).to_have_text("Plan")
    expect(page.locator("#title")).to_have_text("Reviewer")
    choose(page, "Planner")
    expect(page.locator("#title")).to_have_text("Planner")
    expect(page.locator("#notes .note-tab")).to_have_text("Plan")
    expect(shown(page).locator("h1")).to_have_text("Plan")

    kernel.call("kernel.notes.detach", {"id": created["id"], "session": planner})
    expect(page.locator("#notes")).to_be_hidden()
    expect(page.locator("#note")).to_be_hidden()
    expect(page.locator("#chat")).to_be_visible()
    choose(page, "Reviewer")
    expect(page.locator("#notes .note-tab")).to_have_text("Plan")
    holders = kernel.call("kernel.notes.list", {"session": reviewer})["notes"][0]["holders"]
    assert holders == [reviewer]


def slipped_through(kernel: Served, holder: str, content: str) -> None:
    """A note whose content the kernel's check would refuse, put straight into its store, so
    that the frame alone stands between it and the page."""

    async def work() -> None:
        assert kernel.kernel is not None
        notes = kernel.kernel.notes
        at = now()
        sly = Note(
            id="sly",
            title="Sly",
            content=content,
            holders=[holder],
            writer=None,
            version=1,
            created=at,
            updated=at,
        )
        notes.notes[sly.id] = sly
        notes.publish(NOTES_CHANGED, NoteChanged(note=info(sly), change="created"))

    kernel.run(work)


def test_a_note_runs_no_script_loads_nothing_and_follows_the_theme(
    browser: Browser, kernel: Served
) -> None:
    opened = Opened(browser.new_context(color_scheme="dark"), kernel.address)
    page = opened.page
    reached: list[str] = []

    def outside(route: Route) -> None:
        reached.append(route.request.url)
        route.abort()

    opened.context.route("https://example.com/**", outside)
    choose(page, "Planner")
    slipped_through(
        kernel,
        session(kernel, "Planner"),
        "<h1>Sly</h1><script>parent.document.body.dataset.pwned = 'script'</script>"
        "<img src='https://example.com/x.png' onerror=\"parent.document.body.dataset.pwned='img'\">"
        "<p style=\"background:url('https://example.com/b.png')\">Text</p>"
        "<a href='https://example.com/'>Out</a>",
    )
    page.locator("#notes .note-tab").click()
    frame = shown(page)
    expect(frame.locator("h1")).to_have_text("Sly")
    expect(page.locator("#note iframe")).to_have_attribute(
        "sandbox", "allow-popups allow-popups-to-escape-sandbox"
    )
    expect(frame.locator("a")).to_have_attribute("target", "_blank")
    expect(frame.locator("html")).to_have_attribute("data-theme", "dark")
    expect(frame.locator("html")).to_have_css("background-color", "rgb(30, 30, 30)")
    page.wait_for_timeout(300)
    assert page.locator("body").get_attribute("data-pwned") is None
    assert reached == []
    blocked = [line for line in opened.console if "violates the following Content Security" in line]
    assert {line.split("'")[1] for line in blocked} == {
        "https://example.com/x.png",
        "https://example.com/b.png",
    }

    page.evaluate("() => document.documentElement.setAttribute('data-theme', 'light')")
    page.evaluate("() => document.dispatchEvent(new Event('qoqpit:appearance'))")
    expect(frame.locator("html")).to_have_attribute("data-theme", "light")
    expect(frame.locator("html")).to_have_css("background-color", "rgb(255, 255, 255)")
    assert reached == []
    opened.close()
