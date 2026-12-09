"""The place's part of the messages between agents: what each session is given in its
place, and the relay that brings what its command leaves there to the kernel.

A session gets three folders of its own in its place, made with `Place.prepare` when its
agent is launched and removed with the session: its message folder (`message_launch`),
with `qoqpit-message`, `qoqpit-page` and its identity, which holds its key and, in the local
place only, the kernel's address and `qoqpit-note`; its outbox (`outbox_launch`); and its
answers (`answers_launch`). A command that has no address of the kernel, or finds nobody
there, appends its request
to `outbox.jsonl` of the outbox, as one line of JSON with the session's key, and waits
for the answer in the answers folder. While the session's agent runs, the relay follows
the outbox through the place's own connection, from its start each time, and answers each
request once, as the session the outbox is for, refusing a key of another. The ids done
are named in `done.json` of the answers folder, by which the command drops them from the
outbox. A request left while the kernel or the connection was away is answered once they
are back; one left by an agent that has since ended is answered before the outbox is made
anew at the session's next launch. A request's line is never logged, since it holds the key.
"""

import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any

import anyio
from anyio.abc import TaskGroup

from qoqpit.kernel.api.table import INTERNAL_ERROR, METHOD_NOT_FOUND, REFUSED, RpcError
from qoqpit.kernel.message_envelopes import COMMAND, FOLDER_VARIABLE, IDENTITY
from qoqpit.kernel.message_records import (
    MessageKeys,
    answers_launch,
    message_launch,
    outbox_launch,
)
from qoqpit.kernel.page_command_records import COMMAND as PAGE_COMMAND
from qoqpit.kernel.places import PLACES, Place
from qoqpit.kernel.session_records import Live, SessionRecord
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

LOCAL_PLACE = "local"
"""The one place whose sessions also reach the kernel by its address, and get every command."""
EVERYWHERE = frozenset({COMMAND, PAGE_COMMAND})
"""The commands a session in any place is given, which reach the kernel through the outbox."""
OUTBOX, DONE = "outbox.jsonl", "done.json"
KEPT_DONE = 1000
"""The most ids of requests done that the kernel keeps for a session and names to it."""
ANSWER_TIME = 120.0
"""Seconds an answer stays in the answers folder for its command to read."""
RETRY = 1.0
LONGEST_WAIT = 30.0
"""Seconds at most between attempts when the place or the kernel failed."""
REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
AS_KEY = frozenset(
    {
        "kernel.messages.send",
        "kernel.messages.reply",
        "kernel.messages.read",
        "kernel.wakes.set",
        "kernel.wakes.get",
        "kernel.wakes.off",
        "kernel.pages.command",
        "kernel.pages.commands",
    }
)
"""The methods a request calls with its key, which names the session they act for."""
PAGE = frozenset({"kernel.pages.command", "kernel.pages.commands"})
"""The page command's methods: a move is made once, never again after a failure, and the
session a view names is the agent's to choose."""
AS_SESSION = frozenset({"kernel.messages.peers", "kernel.messages.list"})
"""The methods a request calls for the session its key names."""

Call = Callable[[str, dict[str, Any]], Awaitable[Any]]
Request = tuple[str, str, dict[str, Any], str]


def message_folder(record: SessionRecord) -> str | None:
    """The folder the session's command was installed in, when it was."""
    return None if record.launch is None else record.launch.environment.get(FOLDER_VARIABLE)


def request_of(line: bytes) -> Request | None:
    """A request's id, method, params and key, or None for a line that is not one."""
    try:
        found = json.loads(line)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    id, method, params, key = (found.get(name) for name in ("id", "method", "params", "key"))
    if not (isinstance(id, str) and REQUEST_ID.fullmatch(id) and isinstance(method, str)):
        return None
    if not (isinstance(params, dict) and isinstance(key, str)):
        return None
    return id, method, params, key


def failure(error: RpcError) -> dict[str, Any]:
    body: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.data is not None:
        body["data"] = error.data
    return {"error": body}


@dataclass
class Outbox:
    """What the kernel knows of one session's requests."""

    done: dict[str, None] = field(default_factory=dict)
    """The ids of the requests answered, the oldest first."""
    answers: dict[str, tuple[float, bytes]] = field(default_factory=dict)
    """The answers written, with when, while their commands may still read them."""
    lock: anyio.Lock = field(default_factory=anyio.Lock)
    loaded: bool = False
    """Whether the ids named in the answers folder were read."""
    unwritten: bool = False
    """Whether an answer could not be written to the place yet."""


@dataclass
class MessageRelays:
    sessions: Sessions
    keys: MessageKeys
    commands: dict[str, str]
    address: Callable[[], str | None]
    call: Call | None = None
    """How a request calls the kernel's method, as a client would; set by the kernel."""
    tasks: TaskGroup | None = None
    """Where relays run, while the kernel's messages run."""
    retry: float = RETRY
    _outboxes: dict[str, Outbox] = field(default_factory=dict)
    _relays: dict[str, tuple[Live, anyio.CancelScope]] = field(default_factory=dict)

    async def install(self, record: SessionRecord, place: Place) -> dict[str, str]:
        """Answer what the session's earlier agent left, make its folders anew, install its
        command and identity, and return their environment."""
        known = await self._identity(place, record)
        if known is not None and isinstance(outbox := known.get("outbox"), str):
            await self._drain(record.id, place, outbox, known)
        folders = [await place.prepare(launch(record.id), {}) for launch in FRESH]
        self._outboxes[record.id] = Outbox(loaded=True)
        return await self._identify(record, place, *folders)

    async def install_again(self, record: SessionRecord) -> None:
        """Give a local session that runs the API's current address, keeping its outbox."""
        if record.id not in self.sessions.live or record.place != LOCAL_PLACE:
            return
        place = self.sessions.contributions.of(PLACES).get(record.place)
        if place is None:
            return
        try:
            known = await self._identity(place.implementation, record) or {}
            folders = [known.get("outbox"), known.get("answers")]
            if not all(isinstance(folder, str) for folder in folders):
                prepare = place.implementation.prepare
                folders = [await prepare(launch(record.id), {}) for launch in FRESH]
            await self._identify(record, place.implementation, *map(str, folders))
        except Exception as error:  # noqa: BLE001 - one place that fails leaves the other sessions their commands
            log.warning("session %s has no message command: %s", record.id, error)

    async def _identify(
        self, record: SessionRecord, place: Place, outbox: str, answers: str
    ) -> dict[str, str]:
        local = place.id == LOCAL_PLACE
        identity: dict[str, Any] = {
            "session": record.id,
            "key": await self.keys.key_for(record.id),
            "outbox": outbox,
            "answers": answers,
        }
        if local:
            identity["api"] = self.address()
        commands = self.installed(place)
        remote = files("qoqpit.remote")
        content = {name: remote.joinpath(module).read_bytes() for name, module in commands.items()}
        content[IDENTITY] = json.dumps(identity).encode()
        folder = await place.prepare(message_launch(record.id), content, list(commands))
        return {FOLDER_VARIABLE: folder}

    async def _identity(self, place: Place, record: SessionRecord) -> dict[str, Any] | None:
        """What the kernel installed for the session last, when it can be read."""
        folder = message_folder(record)
        if folder is None:
            return None
        try:
            found = json.loads(await place.read_file(f"{folder}/{IDENTITY}"))
        except (FileNotFoundError, ValueError):
            return None
        return found if isinstance(found, dict) and found.get("session") == record.id else None

    def installed(self, place: Place) -> dict[str, str]:
        """The commands a session in the place is given: in another place than the local
        one, those that reach the kernel without its address, the message and page commands."""
        local = place.id == LOCAL_PLACE
        return {
            name: module for name, module in self.commands.items() if local or name in EVERYWHERE
        }

    def can_reply(self, record: SessionRecord) -> bool:
        return message_folder(record) is not None

    def forget(self, id: str) -> None:
        self._outboxes.pop(id, None)

    def watch(self, id: str) -> None:
        """Follow the outbox of the session's agent while it runs, from each change of the
        session: a new agent gets a new relay, and an agent gone takes its relay with it."""
        live, running = self.sessions.live.get(id), self._relays.get(id)
        if running is not None and running[0] is live:
            return
        if running is not None:
            running[1].cancel()
            del self._relays[id]
        record = self.sessions.records.get(id)
        if live is None or self.tasks is None or record is None or not self.can_reply(record):
            return
        scope = anyio.CancelScope()
        self._relays[id] = (live, scope)
        self.tasks.start_soon(self._relay, record, live, scope)

    async def _relay(self, record: SessionRecord, live: Live, scope: anyio.CancelScope) -> None:
        wait = self.retry
        with scope:
            try:
                place = live.place or self.sessions.sources.place(record.place)
                while True:
                    try:
                        known = await self._identity(place, record)
                        if known is None or not isinstance(outbox := known.get("outbox"), str):
                            return
                        await self._load(record.id, place, known)
                        async for line in place.follow(f"{outbox}/{OUTBOX}", from_start=True):
                            await self._take(record.id, place, line)
                            wait = self.retry
                    except Exception as error:  # noqa: BLE001 - the place failed: try again later
                        log.info("outbox of session %s: %s", record.id, error)
                    await anyio.sleep(wait)
                    wait = min(wait * 2, LONGEST_WAIT)
            finally:
                running = self._relays.get(record.id)
                if running is not None and running[1] is scope:
                    del self._relays[record.id]

    async def _load(self, id: str, place: Place, known: dict[str, Any]) -> None:
        """Know the requests done that the answers folder names, and write what is owed."""
        outbox = self._outboxes.setdefault(id, Outbox())
        if not outbox.loaded and isinstance(answers := known.get("answers"), str):
            try:
                named = json.loads(await place.read_file(f"{answers}/{DONE}")).get("done", [])
            except (FileNotFoundError, ValueError, AttributeError):
                named = []
            outbox.done.update((done, None) for done in named if isinstance(done, str))
            outbox.loaded = True
        if outbox.unwritten:
            async with outbox.lock:
                await self._write(id, place, outbox)

    async def _drain(self, id: str, place: Place, folder: str, known: dict[str, Any]) -> None:
        try:
            lines = (await place.read_file(f"{folder}/{OUTBOX}")).splitlines()
        except FileNotFoundError:
            return
        await self._load(id, place, known)
        for line in lines:
            await self._take(id, place, line, write=False)

    async def _take(self, id: str, place: Place, line: bytes, *, write: bool = True) -> None:
        """Answer the request once, as the session `id`, and write the answer."""
        request = request_of(line)
        if request is None:
            return
        outbox = self._outboxes.setdefault(id, Outbox())
        async with outbox.lock:
            if request[0] in outbox.done:
                return
            answer = await self._answer(id, *request[1:])
            outbox.done[request[0]] = None
            while len(outbox.done) > KEPT_DONE:
                del outbox.done[next(iter(outbox.done))]
            outbox.answers[request[0]] = (time.monotonic(), json.dumps(answer).encode())
            if write:
                await self._write(id, place, outbox)

    async def _answer(self, id: str, method: str, params: dict[str, Any], key: str) -> Any:
        if method not in AS_KEY | AS_SESSION:
            return failure(RpcError(METHOD_NOT_FOUND, "Method not found"))
        if self.call is None or await self.keys.session_of(key) != id:
            reason = "the message key is not this session's"
            return failure(RpcError(REFUSED, "Refused", {"reason": reason}))
        dropped = ("key",) if method in PAGE else ("key", "session")
        given = {name: value for name, value in params.items() if name not in dropped}
        given |= {"key": key} if method in AS_KEY else {"session": id}
        wait = self.retry
        while True:
            try:
                return {"result": await self.call(method, given)}
            except RpcError as error:
                if error.code != INTERNAL_ERROR or method in PAGE:
                    return failure(error)
            log.warning("a request of session %s failed; again in %.1fs", id, wait)
            await anyio.sleep(wait)
            wait = min(wait * 2, LONGEST_WAIT)

    async def _write(self, id: str, place: Place, outbox: Outbox) -> None:
        """Write the answers still read and the ids done into the answers folder."""
        oldest = time.monotonic() - ANSWER_TIME
        outbox.answers = {rid: kept for rid, kept in outbox.answers.items() if kept[0] > oldest}
        content = {DONE: json.dumps({"done": list(outbox.done)}).encode()}
        content |= {f"{rid}.json": data for rid, (_, data) in outbox.answers.items()}
        outbox.unwritten = True
        await place.prepare(answers_launch(id), content)
        outbox.unwritten = False


FRESH = (outbox_launch, answers_launch)
"""The folders made anew at each launch, in the order the identity names them."""
