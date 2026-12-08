"""The sessions' wakes: at the minutes of each hour a session's agent set, the kernel gives
the agent its own text as the kernel's words, so that an agent that should look at
something every so often need not keep a loop of its own running.

A wake is given while the conversation that set it is idle: at the start of its minute, or
when the agent becomes idle within that minute; a minute through which the agent works,
waits for the person or does not run is skipped, and nothing starts an agent for it. A wake
is given once per minute, and not again while an earlier one still waits for the agent. A
new conversation in the session starts without the wake, which is then dropped. A wake is
set, shown and turned off by its own session's agent with its message key
(`qoqpit-message wake`), and shown and turned off by the person with the session's id.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime

import anyio
from anyio.abc import TaskGroup

from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.chat_records import WAKE
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.message_envelopes import COMMAND, FOLDER_VARIABLE
from qoqpit.kernel.messages import Messages
from qoqpit.kernel.session_records import SessionInfo, refused
from qoqpit.kernel.sessions import CHANGED, Sessions
from qoqpit.kernel.wake_records import (
    PREFIX,
    Wake,
    WakeInfo,
    WakeOwner,
    WakeSet,
    WakeShown,
    due,
    next_minute,
    shown,
)

log = logging.getLogger(__name__)


def local_time() -> datetime:
    """Now on the kernel's computer, in its time zone, whose minutes a wake names."""
    return datetime.now().astimezone()


def notice(wake: WakeInfo) -> str:
    """What the agent is given: a line saying whose wake it is and how to end it, then
    its text."""
    at = ", ".join(f":{minute:02d}" for minute in wake.minutes)
    command = f'"${FOLDER_VARIABLE}/{COMMAND}"'
    return (
        f"[Your wake, set by this session for {at} of each hour; not a message from the "
        f"person. Turn it off with {command} wake off]\n{wake.text}"
    )


@dataclass
class Wakes:
    sessions: Sessions
    messages: Messages
    listen: Callable[[str, Callable[[ApiModel], None]], None]
    clock: Callable[[], datetime] = local_time
    """Now, in the time zone whose minutes the wakes name; tests give a clock they move."""
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep
    _giving: set[str] = field(default_factory=set)
    _lock: anyio.Lock = field(default_factory=anyio.Lock)
    _tasks: TaskGroup | None = None

    def __post_init__(self) -> None:
        self.listen(CHANGED, self.session_changed)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Give the wakes due at the start of every minute while the kernel runs."""
        async with anyio.create_task_group() as tasks:
            self._tasks = tasks
            tasks.start_soon(self._every_minute)
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    async def _every_minute(self) -> None:
        while True:
            await self.give_due()
            await self.sleep(next_minute(self.clock()))

    def session_changed(self, info: ApiModel) -> None:
        """A session that became idle within its wake's minute is given it then."""
        idle = isinstance(info, SessionInfo) and info.state == "idle" and info.wake is not None
        if idle and self._tasks is not None:
            self._tasks.start_soon(self.give_due)

    async def give_due(self) -> None:
        """Give each wake due now to its session, in the background."""
        async with self._lock:
            at = self.clock()
            for record in list(self.sessions.records.values()):
                if record.wake is None or record.ended is not None:
                    continue
                try:
                    await self._give_due(record.id, record.wake, at)
                except Exception:
                    log.exception("the wake of session %s was not looked at", record.id)

    async def _give_due(self, id: str, wake: Wake, at: datetime) -> None:
        live = self.sessions.live.get(id)
        if live is None or live.replacing or id in self._giving:
            return
        conversation = await live.session.conversation()
        if conversation is not None and conversation != wake.conversation:
            await self._replace(id, wake, None)
            return
        minute = due(wake, at)
        if minute is None or conversation is None or live.state.activity != "idle":
            return
        chat = await self.sessions.chats.open(id)
        if any(row.id.startswith(PREFIX) for row in chat.kept.waiting):
            return
        given = wake.model_copy(update={"last": minute})
        if self._tasks is not None and await self._replace(id, wake, given):
            self._giving.add(id)
            self._tasks.start_soon(self._give, id, given, f"{PREFIX}{int(minute.timestamp())}")

    async def _give(self, id: str, wake: Wake, event: str) -> None:
        try:
            await self.sessions.send(id, Outgoing(notice(wake)), WAKE, event)
        except RpcError as error:
            reason = (error.data or {}).get("reason", error.message)
            log.info("the wake of session %s was not given: %s", id, reason)
        except Exception:
            log.exception("the wake of session %s was not given", id)
        finally:
            self._giving.discard(id)

    async def _replace(self, id: str, old: Wake | None, new: Wake | None) -> bool:
        """Keep `new` as the session's wake while its wake is still `old`."""
        async with self.sessions.record_lock:
            record = self.sessions.records.get(id)
            if record is None or record.wake != old:
                return False
            changed = record.model_copy(update={"wake": new})
            await self.sessions.keep_records({**self.sessions.records, id: changed})
        self.sessions.changed(id)
        return True

    async def set(self, params: WakeSet) -> WakeShown:
        """Set the wake of the session the key names, for its current conversation, in
        place of the one it had."""
        record = await self.messages.sender(params.key)
        live = self.sessions.live.get(record.id)
        conversation = record.conversation if live is None else await live.session.conversation()
        if conversation is None:
            raise refused("the session's conversation is not known yet", session=record.id)
        minutes = sorted(set(params.minutes))
        wake = Wake(
            minutes=minutes, text=params.text, since=self.clock(), conversation=conversation
        )
        await self.sessions.update(record.id, wake=wake, conversation=conversation)
        self.sessions.changed(record.id)
        return WakeShown(session=record.id, wake=wake.info())

    async def get(self, params: WakeOwner) -> WakeShown:
        record = self.sessions.record(await self._owner(params))
        return WakeShown(
            session=record.id,
            wake=shown(record.wake, record.conversation, ended=record.ended is not None),
        )

    async def off(self, params: WakeOwner) -> WakeShown:
        id = await self._owner(params)
        if self.sessions.record(id).wake is not None:
            await self.sessions.update(id, wake=None)
            self.sessions.changed(id)
        return WakeShown(session=id, wake=None)

    async def _owner(self, params: WakeOwner) -> str:
        if (params.key is None) == (params.session is None):
            raise refused("give the session's message key or its id, one of them")
        if params.key is not None:
            return (await self.messages.sender(params.key)).id
        return self.sessions.record(params.session or "").id
