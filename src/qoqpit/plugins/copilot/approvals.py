"""Approve Copilot's permission requests by itself, as the Ona cockpit does it
(`dashboard/terminal-permission.py`, and `queue_permission_approvals` in its server).

A request comes from Copilot's own log (`permission.requested`, with the operation's
`intention`) and stays open until the log ends it (`permission.completed`, the end of its
subagent, turn or session). One request is answered at a time: the box Copilot draws is read
from the screen, and a key is sent only when its title is the request's, its question and
choices are whole, one `Yes` answers this request once and one choice is marked. The mark is
moved to that `Yes`, the box read again, and Enter pressed; the request counts as done only
when the log ends it. The next one is answered as soon as Copilot draws its box. A request
whose box is not drawn within `Pace.wait`, or does not match, is refused and tried again after
`Pace.retry` seconds, and one Copilot still asks `Pace.stale` seconds after its Enter is tried
again too, the box read again before any key. A side chat, a session the person turned it off
for and every session while Settings turn it off are left to the person."""

import itertools
import json
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NamedTuple, Protocol

import anyio

from qoqpit.plugin_api import (
    ConversationEvent,
    HarnessHistory,
    Place,
    PlaceError,
    Plugin,
    Running,
    Setting,
)

ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
SIDES = " │┃╭╮╰╯┌┐└┘─"
CHOICE = re.compile(r"\s*(\u276f)?\s*(\d+)\.\s+(.+)")
YES, NO = re.compile(r"Yes\b"), re.compile(r"No\b")
ONCE = re.compile(r"\b(?:all|always|permanent|permanently)\b", re.IGNORECASE)
DOWN, UP, ENTER = b"\x1b[B", b"\x1b[A", b"\r"
NOTICE = "Qoqpit approved: {}"
LEFT_MOST = 1000


def sessions_left(text: str) -> str | None:
    """Why the setting's text is not a list of session ids, or None when it is."""
    try:
        left = json.loads(text)
    except ValueError:
        return "Input should be JSON"
    if not isinstance(left, list) or not all(isinstance(id, str) for id in left):
        return "Input should be a list of session ids"
    return None if len(left) <= LEFT_MOST else f"Input should name at most {LEFT_MOST} sessions"


APPROVE = Setting(
    name="approve",
    value_type=bool,
    default=True,
    label="Approve requests by itself",
    description="Approve each permission request Copilot asks, once the box on its screen is "
    "the request its log names. Side chats are left to you, and so is a session whose menu "
    "turns it off.",
)
LEFT = Setting(
    name="approveLeft",
    value_type=str,
    default="[]",
    label="Sessions left to you",
    description="The sessions whose requests Copilot leaves to you, by id; switched in the "
    "session's menu.",
    listed=False,
    valid=sessions_left,
)


def approving(plugin: Plugin) -> Callable[[Running], bool]:
    """Whether Qoqpit approves the requests of a running session, as Settings say now."""
    on, left = plugin.setting(APPROVE), plugin.setting(LEFT)

    def allowed(running: Running) -> bool:
        if running.side_chat or not plugin.value(on):
            return False
        return running.session not in json.loads(plugin.value(left))

    return allowed


@dataclass(frozen=True)
class Pace:
    """Waits in seconds."""

    retry: float = 15.0
    """A refused request is tried again after this long."""
    wait: float = 8.0
    """How long a request's box may take to be drawn."""
    stale: float = 90.0
    """A request Copilot still asks this long after its Enter never got it: tried again."""
    confirm: float = 5.0
    """How long the log is watched for the end of a request just answered."""
    look: float = 0.25
    """Between two reads of the screen or the log."""


class Box(NamedTuple):
    title: str
    """Without whitespace, as it may wrap."""
    approve: int
    selected: int


def dialog(lines: list[str]) -> list[str]:
    """The rows of the box drawn last from the screen's left edge, without its sides."""
    top = next((at for at in range(len(lines) - 1, -1, -1) if lines[at].lstrip()[:1] == "╭"), 0)
    return [line.strip(SIDES) for line in lines[top:]]


def box_of(screen: bytes) -> Box | None:
    """Copilot's approval box on the screen, when it is whole and offers one `Yes` that answers
    this request alone and one `No`, numbered from 1, one of them marked."""
    lines = ANSI.sub(b"", screen).decode(errors="replace").splitlines()
    if not any(line.lstrip()[:1] == "╭" for line in lines):
        return None
    rows = dialog(lines)
    title = re.sub(r"\s", "", "".join(itertools.takewhile(bool, rows[1:])))
    shown = [row for row in rows if row]
    footer = "\n".join(shown[-8:]).lower()
    if not title or not all(word in footer for word in ("esc", "enter", "select")):
        return None
    asks = [at for at, row in enumerate(shown) if row.lower().startswith("do you want ")]
    if not asks:
        return None
    choices = [found for row in shown[asks[-1] + 1 :] if (found := CHOICE.fullmatch(row))]
    words = [found[3].strip() for found in choices]
    yes = [at for at, said in enumerate(words) if YES.match(said) and not ONCE.search(said)]
    no = [at for at, said in enumerate(words) if NO.match(said)]
    marked = [at for at, found in enumerate(choices) if found[1]]
    numbered = [int(found[2]) for found in choices] == list(range(1, len(choices) + 1))
    if len(yes) != 1 or len(no) != 1 or len(marked) != 1 or not numbered:
        return None
    return Box(title, yes[0], marked[0])


class Requests(Protocol):
    permissions: dict[str, tuple[str, str]]
    titles: dict[str, tuple[str, str]]
    """Each open request's title and the conversation that owns it, as the log names them."""


@dataclass
class Tried:
    at: float
    submitted: bool


class Approvals:
    def __init__(self, place: Place, terminal: str, conversation: str, log: Requests) -> None:
        self.place, self.terminal, self.conversation, self.log = place, terminal, conversation, log
        self.tried: dict[str, Tried] = {}
        self.pace = Pace()
        self.history: HarnessHistory | None = None
        """Where a request approved is said, as a notice of the conversation."""
        self.allowed: Callable[[], bool] = lambda: True
        self.typing = anyio.Lock()
        """Held for the keys, so that they never mix with a message being typed."""

    async def run(self, ended: Callable[[], bool]) -> None:
        """Answer the requests, one at a time, until the session ends."""
        while not ended():
            with suppress(PlaceError, OSError):
                await self.approve()
            await anyio.sleep(self.pace.look)

    def waits(self, id: str) -> bool:
        """Whether a request was tried too recently to be tried now."""
        tried = self.tried.get(id)
        if tried is None:
            return False
        wait = self.pace.stale if tried.submitted else self.pace.retry
        return anyio.current_time() - tried.at < wait

    def due(self) -> tuple[dict[str, str], set[str]]:
        """The open requests to answer now, oldest first, by their titles, and the titles of
        the others, whose box may be the one shown."""
        due, others = {}, set()
        for id, owner in self.log.permissions.items():
            title, conversation = self.log.titles.get(id, ("", ""))
            mine = owner != ("", "") or conversation in ("", self.conversation)
            title = re.sub(r"\s", "", title)
            if title and mine and not self.waits(id):
                due[id] = title
            else:
                others.add(title)
        return due, others

    async def approve(self) -> None:
        """Answer the next open request whose box Copilot draws, if Settings allow it."""
        self.tried = {id: tried for id, tried in self.tried.items() if id in self.log.permissions}
        due, others = self.due()
        if not self.allowed() or not due:
            return
        found = await self.box(
            lambda box: box.title in due.values() and box.title not in others,
            lambda: not self.log.permissions.keys().isdisjoint(due),
        )
        if found is None:
            for id in self.log.permissions.keys() & due.keys():
                self.tried[id] = Tried(anyio.current_time(), submitted=False)
            return
        id = next(id for id, title in due.items() if title == found.title)
        title = found.title
        key = DOWN if found.approve > found.selected else UP
        named = self.log.titles.get(id, (title, ""))[0]
        async with self.typing:
            for _ in range(abs(found.approve - found.selected)):
                await self.send(key)
            marked = await self.box(
                lambda box: box.title == title and box.selected == box.approve,
                lambda: id in self.log.permissions,
            )
            if marked is None or id not in self.log.permissions:
                self.tried[id] = Tried(anyio.current_time(), submitted=False)
                return
            await self.send(ENTER)
            self.tried[id] = Tried(anyio.current_time(), submitted=True)
        with anyio.move_on_after(self.pace.confirm):
            while id in self.log.permissions:  # noqa: ASYNC110 - another task follows the log
                await anyio.sleep(self.pace.look)
        if id not in self.log.permissions and self.history is not None:
            at, shown = datetime.now(UTC), NOTICE.format(named)
            if self.history.add(ConversationEvent(f"approved:{id}", "notice", at, shown)):
                self.history.wake()

    async def box(self, wanted: Callable[[Box], bool], asked: Callable[[], bool]) -> Box | None:
        """The box on the screen once it is the one wanted, within `Pace.wait` and while the
        requests it may answer are open."""
        with anyio.move_on_after(self.pace.wait):
            while asked():
                try:
                    async with self.place.attach(self.terminal) as terminal:
                        box = box_of(await terminal.read())
                except (PlaceError, OSError):
                    box = None
                if box is not None and wanted(box):
                    return box
                await anyio.sleep(self.pace.look)
        return None

    async def send(self, key: bytes) -> None:
        async with self.place.attach(self.terminal) as terminal:
            await terminal.send(key)
