"""What the agents of the sessions that hold a note are told when it changes, and what a
session's agent is told when a note is attached to it or detached from it.

The notice goes into the session's conversation as the kernel's words, through the same
waiting queue as the person's messages, so that an agent at work takes it between its
steps or once it is idle. A session whose agent does not run now, a sleeping one too, has
the notice kept in that queue, which its agent takes once it runs again; nothing starts an
agent for it, and an ended session is told nothing. So has one whose agent ends, or falls
asleep, just as it is told: a notice its agent took no part of waits, held, for its next
run, and is kept with the conversation over a restart of the kernel (`Chats`). The writer's
own session is not told of its write.

A holder is told of a note's changes at most once in `TELL_EVERY` seconds, with the newest
version: a notice its agent has not been typed yet is replaced by the newer one, and a
change within the time after a notice is owed until that time is over, kept in
`note-notices.json` so that a restart of the kernel loses none. A notice of attaching or
detaching is given at once and is never replaced by one of a change; one of detaching
takes the place of a notice about the note not typed yet, and with one of attaching that
was never typed nothing is told. What was told when is kept in memory only, so that after
a restart the next change is told at once.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Literal
from uuid import uuid4

import anyio
from anyio.abc import TaskGroup
from pydantic import ValidationError

from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.chat_records import KERNEL, ChatEvent
from qoqpit.kernel.chat_state import Chat
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.data import DataWriter, KeptFiles, read_json
from qoqpit.kernel.note_records import Note
from qoqpit.kernel.session_records import now
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

PREFIX = "note-"
OWED = "note-notices.json"
TELL_EVERY = 60.0
"""Seconds within which a holder is told of a note's changes at most once."""
Kind = Literal["change", "attached", "detached", "started"]
Key = tuple[str, str]
"""A session and a note."""


class Owed(ApiModel):
    """A notice of a change owed to a holder until `due`, the newest it is to be told."""

    session: str
    note: str
    text: str
    event: str
    due: datetime


def event_of(note: Note, kind: Kind = "change") -> str:
    """The notice's event in the conversation: one per note and version for a change, and
    one of its own for attaching and detaching."""
    if kind == "change":
        return f"{PREFIX}{note.id}.{note.version}"
    return f"{PREFIX}{note.id}.{kind}-{note.version}-{uuid4().hex[:8]}"


def about(event: str, note: str) -> bool:
    return event.startswith(PREFIX) and event.rpartition(".")[0] == f"{PREFIX}{note}"


def kind_of(event: str) -> str:
    end = event.rpartition(".")[2]
    return "change" if end.isdecimal() else end.partition("-")[0]


def load(data: Path) -> dict[Key, Owed]:
    owed = {}
    entries = read_json(data / OWED).get("owed", [])
    for entry in entries if isinstance(entries, list) else []:
        with suppress(ValidationError):
            each = Owed.model_validate(entry)
            owed[(each.session, each.note)] = each
    return owed


def save(data: Path, owed: list[Owed], files: KeptFiles) -> None:
    if owed:
        files.json(data / OWED, {"owed": [each.model_dump(mode="json") for each in owed]})
    else:
        files.remove(data / OWED)


@dataclass
class NoteNotices:
    data: Path | None
    sessions: Sessions
    writer: DataWriter
    clock: Callable[[], datetime] = now
    """Now; tests give a clock they move."""
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep
    owed: dict[Key, Owed] = field(default_factory=dict)
    _told: dict[Key, datetime] = field(default_factory=dict)
    """When each holder was last given a notice of a change of each note."""
    _giving: set[Key] = field(default_factory=set)
    _timed: set[Key] = field(default_factory=set)
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    _tasks: TaskGroup | None = None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Give the owed notices when they are due while the kernel runs."""
        if self.data is not None:
            self.owed = await anyio.to_thread.run_sync(load, self.data)
        async with anyio.create_task_group() as tasks:
            self._tasks = tasks
            for key in self.owed:
                self._time(key)
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    def _start(self) -> TaskGroup:
        return self._tasks or self.sessions.tasks()

    async def tell(self, note: Note, text: str, holders: list[str], kind: Kind = "change") -> None:
        """Tell each of `holders` that is not ended of the note, now or once due."""
        event = event_of(note, kind)
        async with self._lock:
            for holder in holders:
                await self._tell((holder, note.id), text, event, kind)

    async def forget(self, session: str, note: str) -> None:
        """The session wrote the note, from its newest version: a change it is owed, or
        not yet typed, is not needed any more."""
        async with self._lock:
            await self._forget({(session, note)})
            chat = await self.sessions.chats.open(session)
            untyped = self._untyped(chat, note)
            if untyped is not None and kind_of(untyped.id) == "change":
                await self._replace(session, chat, note, untyped, None)

    async def forget_note(self, note: str) -> None:
        async with self._lock:
            await self._forget({key for key in self.owed if key[1] == note})

    async def _tell(self, key: Key, text: str, event: str, kind: Kind) -> None:
        holder, note = key
        if self._ended(holder):
            await self._forget({key})
            return
        chat = await self.sessions.chats.open(holder)
        untyped = self._untyped(chat, note)
        if kind == "change":
            if untyped is not None and kind_of(untyped.id) != "change":
                return
            if untyped is not None:
                await self._forget({key})
                await self._replace(holder, chat, note, untyped, (text, event))
                return
            at, every = self.clock(), timedelta(seconds=TELL_EVERY)
            told = self._told.get(key)
            waiting = key in self._giving or any(about(r.id, note) for r in chat.kept.waiting)
            if waiting or (told is not None and at < told + every):
                due = at + every if waiting or told is None else told + every
                await self._owe(Owed(session=holder, note=note, text=text, event=event, due=due))
                return
            self._told[key] = at
        await self._forget({key})
        if kind != "change" and untyped is not None:
            await self._replace(holder, chat, note, untyped, None)
            if kind == "detached" and kind_of(untyped.id) in ("attached", "started"):
                return
        if holder not in self.sessions.live:
            await self._give(key, text, event)
            return
        self._giving.add(key)
        self._start().start_soon(self._give, key, text, event)

    def _ended(self, holder: str) -> bool:
        """Whether the session has ended for good; one whose agent ends to sleep, to be
        switched or by itself is told once it runs again."""
        record = self.sessions.records.get(holder)
        return record is None or record.ended is not None

    def _untyped(self, chat: Chat, note: str) -> ChatEvent | None:
        """A notice about the note waiting for the agent that it has not been typed yet."""
        kept = chat.kept
        for row in kept.waiting:
            pending = chat.inputs.get(row.id)
            if (
                about(row.id, note)
                and kept.input_phase.get(row.id) == "held"
                and (pending is None or pending.state == "waiting")
            ):
                return row
        return None

    async def _replace(
        self, holder: str, chat: Chat, note: str, old: ChatEvent, new: tuple[str, str] | None
    ) -> None:
        """Take the waiting notice `old` back before it is typed to the agent, and keep the
        notice `new`, its text and event, waiting in its place."""
        store = self.sessions.chats.store
        async with chat.dispatch:
            if self._untyped(chat, note) != old:
                return
            async with chat.lock:
                await store.drop(holder, chat, {old.id})
            if new is not None:
                await store.retain(holder, chat, new[0], KERNEL, new[1])

    async def _give(self, key: Key, text: str, event: str) -> None:
        """Give the notice to the holder's agent, or keep it for its next run when its agent
        does not run or takes no message, as one that has just ended takes none."""
        holder = key[0]
        try:
            chat = await self.sessions.chats.open(holder)
            if self._given(holder, chat, event):
                return
            if holder in self.sessions.live:
                try:
                    await self.sessions.send(holder, Outgoing(text), KERNEL, event)
                except RpcError as error:
                    log.info("session %s took no notice %s: %s", holder, event, error.message)
            if not self._given(holder, chat, event):
                await self.sessions.chats.retain(holder, text, KERNEL, event)
        except Exception:
            log.exception("session %s was not told %s", holder, event)
        finally:
            self._giving.discard(key)

    def _given(self, holder: str, chat: Chat, event: str) -> bool:
        """Whether the notice waits for the agent or was taken, or the session ended."""
        kept = chat.kept
        waiting = any(row.id == event for row in kept.waiting)
        return waiting or event in chat.index or event in kept.taken or self._ended(holder)

    async def _owe(self, owed: Owed) -> None:
        key = (owed.session, owed.note)
        if (earlier := self.owed.get(key)) is not None:
            owed = owed.model_copy(update={"due": earlier.due})
        await self._keep({**self.owed, key: owed})
        self._time(key)

    async def _forget(self, keys: set[Key]) -> None:
        if keys & self.owed.keys():
            await self._keep({key: each for key, each in self.owed.items() if key not in keys})

    async def _keep(self, owed: dict[Key, Owed]) -> None:
        def accept(_: None) -> None:
            self.owed = owed

        if self.data is None:
            accept(None)
        else:
            write = partial(save, self.data, sorted(owed.values(), key=lambda each: each.due))
            await self.writer.commit(write, accept=accept)

    def _time(self, key: Key) -> None:
        if key not in self._timed and self._tasks is not None:
            self._timed.add(key)
            self._tasks.start_soon(self._when_due, key)

    async def _when_due(self, key: Key) -> None:
        """Wait until the notice owed to the holder is due, and the sessions are open again
        after a start, then tell it the newest."""
        try:
            await self.sessions.chats.ready.wait()
            while (owed := self.owed.get(key)) is not None:
                wait = (owed.due - self.clock()).total_seconds()
                if wait <= 0:
                    break
                await self.sleep(wait)
        finally:
            self._timed.discard(key)
        async with self._lock:
            if (owed := self.owed.get(key)) is not None and owed.due <= self.clock():
                await self._forget({key})
                await self._tell(key, owed.text, owed.event, "change")
