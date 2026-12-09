"""Copilot's permission requests approved by Qoqpit itself, on the fake Copilot: the request
from its log, its box checked on the screen before any key, one at a time and the next at once,
a refused one tried again after the retry, done only when the log ends it, and nothing sent for
a request that ended by itself, a box that does not match, a side chat, a session the person
turned it off for, or while Settings turn it off."""

import json
import runpy
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, LaunchRequest, Running
from qoqpit.kernel.places import Attachment
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.testing.harness_events import until
from tests.test_copilot import CopilotPlace, Driver, Input

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli")]
APPROVALS = runpy.run_path(str(BUILT_IN / "copilot" / "approvals.py"))
FAST = APPROVALS["Pace"](retry=1.5, wait=0.3, stale=5.0, confirm=1.0, look=0.02)
DOWN, UP, ENTER = b"\x1b[B", b"\x1b[A", b"\r"
CHOICES = ("1. Yes", "2. No, and tell Copilot what to do differently (Esc to stop)")
URL_CHOICES = (
    "1. Yes",
    '2. Yes, and approve all URLs from "http://127.0.0.1:7700" for this session',
    '3. Yes, and approve all URLs from "http://127.0.0.1:7700" permanently',
    "4. No (Esc)",
)


def box(title: str, marked: int = 0, choices: tuple[str, ...] = CHOICES) -> str:
    """Copilot's approval box, as its terminal draws it."""
    width = 78

    def row(text: str) -> str:
        return "│ " + text.ljust(width - 4) + " │"

    rows = [
        title,
        "─" * (width - 4),
        "Do you want to run this command?",
        *(("\u276f " if at == marked else "  ") + choice for at, choice in enumerate(choices)),
        "↑/↓ to navigate · enter to select · esc to cancel",
    ]
    rule = "─" * (width - 2)
    return "\n".join([f"╭{rule}╮", *map(row, rows), f"╰{rule}╯"])


class Asking(CopilotPlace):
    """The fake Copilot asking its requests one at a time in its box, the oldest first: Down
    and Up move the mark, and Enter on `Yes` approves the request shown, which the log then
    ends, and draws the next one's box."""

    def __init__(self) -> None:
        super().__init__()
        self.asking: list[tuple[str, str]] = []
        self.marked = 0
        self.drawn = True

    def ask(self, id: str, title: str, *, drawn: bool = True) -> None:
        self.drivers["one"].write(
            "permission.requested",
            {"requestId": id, "permissionRequest": {"kind": "shell", "intention": title}},
        )
        self.asking.append((id, title))
        self.drawn = drawn
        self.draw()

    def draw(self, title: str | None = None) -> None:
        driver = self.drivers["one"]
        if not self.asking or not self.drawn:
            driver.screen()
            return
        shown = box(title or self.asking[0][1], self.marked)
        self.terminals_by_name["one"].screen[:] = shown.encode()

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        @asynccontextmanager
        async def attached() -> AsyncIterator[Attachment]:
            yield Answering(self.drivers[name], self)

        return attached()


class Answering(Input):
    def __init__(self, driver: Driver, place: Asking) -> None:
        super().__init__(driver)
        self.asking = place

    async def send(self, data: bytes) -> None:
        place = self.asking
        if data not in (DOWN, UP, ENTER) or not place.asking:
            await super().send(data)
            return
        place.typed["one"].append(data)
        if data == ENTER and place.marked == 0:
            id, _ = place.asking.pop(0)
            approved: dict[str, object] = {"requestId": id, "result": {"kind": "approved"}}
            self.driver.write("permission.completed", approved)
        else:
            place.marked = min(1, place.marked + 1) if data == DOWN else max(0, place.marked - 1)
        place.draw()


@asynccontextmanager
async def copilot(
    tmp_path: Path, settings: dict[str, Any] | None = None, *, side_chat: bool = False
) -> AsyncIterator[tuple[Asking, Any]]:
    kernel = Kernel(tmp_path / "data")
    async with kernel.running():
        for key, value in (settings or {}).items():
            await kernel.call("kernel.settings.set", {"key": key, "value": value})
        harness: Any = kernel.contributions.of(HARNESSES)["copilot"].implementation
        harness.poll, harness.confirm, harness.pace = 0.02, 0.25, FAST
        place = Asking()
        launch = await harness.launch(LaunchRequest("one", "/work"), place)
        await place.start(launch.terminal("one"))
        running = Running("one", launch, "one", side_chat=side_chat)
        async with harness.open(running, place) as session:
            place.drivers["one"].write("assistant.turn_start", {})
            yield place, session


async def typed(place: Asking, count: int) -> list[bytes]:
    with anyio.fail_after(5):
        while len(place.typed["one"]) < count:  # noqa: ASYNC110 - watch the fake terminal input
            await anyio.sleep(0.01)
    return place.typed["one"]


async def noticed(session: Any) -> list[str]:
    """The notices of the conversation, once there is one."""
    with anyio.fail_after(5):
        while True:
            if notices := [e.text for e in session.history.snapshot() if e.kind == "notice"]:
                return notices
            await anyio.sleep(0.01)


@pytest.mark.parametrize("marked", [0, 1], ids=["yes-marked", "no-marked"])
async def test_a_request_is_approved_once_its_box_is_the_one_in_the_log(
    tmp_path: Path, marked: int
) -> None:
    async with copilot(tmp_path) as (place, session):
        place.marked = marked
        place.ask("request1", "Run command")
        keys = [UP, ENTER] if marked else [ENTER]
        assert await typed(place, len(keys)) == keys
        await until(session, "working")
        assert "request1" not in session.log.permissions
        assert await noticed(session) == ["Qoqpit approved: Run command"]
        await anyio.sleep(0.3)
        assert place.typed["one"] == keys


async def test_the_next_request_in_the_queue_is_approved_as_soon_as_its_box_is_drawn(
    tmp_path: Path,
) -> None:
    async with copilot(tmp_path) as (place, session):
        place.ask("request1", "Run command")
        place.ask("request2", "Create file")
        with anyio.fail_after(FAST.retry):
            assert await typed(place, 2) == [ENTER, ENTER]
        await until(session, "working")
        assert place.asking == []


async def test_a_request_whose_box_is_not_drawn_is_refused_and_tried_again_after_the_retry(
    tmp_path: Path,
) -> None:
    assert APPROVALS["Pace"]().retry == 15
    async with copilot(tmp_path) as (place, session):
        place.ask("request1", "Run command", drawn=False)
        with anyio.fail_after(5):
            while "request1" not in session.approvals.tried:  # noqa: ASYNC110 - the refusal is kept in memory
                await anyio.sleep(0.01)
        refused = session.approvals.tried["request1"]
        assert refused.submitted is False
        place.drawn = True
        place.draw()
        await anyio.sleep(FAST.retry / 2)
        assert place.typed["one"] == []
        assert await typed(place, 1) == [ENTER]
        assert anyio.current_time() - refused.at >= FAST.retry
        await until(session, "working")


async def test_a_request_that_ended_by_itself_gets_no_key(tmp_path: Path) -> None:
    async with copilot(tmp_path) as (place, session):
        place.ask("request1", "Run command", drawn=False)
        await until(session, "waiting", "permission")
        place.drivers["one"].write(
            "permission.completed", {"requestId": "request1", "result": {"kind": "approved"}}
        )
        await until(session, "working")
        place.drawn = True
        place.draw()
        await anyio.sleep(FAST.wait + FAST.retry)
        assert place.typed["one"] == []


async def test_a_box_that_does_not_match_the_log_gets_no_key(tmp_path: Path) -> None:
    async with copilot(tmp_path) as (place, session):
        place.ask("request1", "Create file")
        place.draw("Run command")
        await anyio.sleep(FAST.wait * 2 + FAST.retry)
        assert place.typed["one"] == []
        state = await session.state()
        assert (state.activity, state.waiting_for) == ("waiting", "permission")
        assert session.approvals.tried["request1"].submitted is False


@pytest.mark.parametrize(
    ("settings", "side_chat"),
    [
        ({"copilot.approve": False}, False),
        ({"copilot.approveLeft": json.dumps(["other", "one"])}, False),
        (None, True),
    ],
    ids=["settings-off", "session-left", "side-chat"],
)
async def test_requests_are_left_to_the_person_where_approval_is_off(
    tmp_path: Path, settings: dict[str, Any] | None, *, side_chat: bool
) -> None:
    async with copilot(tmp_path, settings, side_chat=side_chat) as (place, session):
        place.ask("request1", "Run command")
        await until(session, "waiting", "permission")
        await anyio.sleep(FAST.wait + 0.3)
        assert place.typed["one"] == []
        assert session.approvals.tried == {}


def test_only_a_whole_box_with_one_answer_for_this_request_is_read() -> None:
    box_of = APPROVALS["box_of"]
    found = box_of(box("Run command").encode())
    assert (found.title, found.approve, found.selected) == ("Runcommand", 0, 0)
    url = box_of(box("Fetch URL", 3, URL_CHOICES).encode())
    assert (url.approve, url.selected) == (0, 3)
    for other in (
        box("Run command").replace("1. Yes", "1. Yes, always"),
        box("Run command").replace("enter to select", "type a message"),
        box("Run command").replace("Do you want", "Would you like"),
        box("Run command").replace("\u276f 1. Yes", "  1. Yes"),
        box("Run command").replace("2. No", "3. No"),
        "Run command\nDo you want to run this command?\n\u276f 1. Yes\n  2. No",
    ):
        assert box_of(other.encode()) is None
