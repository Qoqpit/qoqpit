"""Follow what each running agent does beside its answers, as its harness reads it
(`harness_side_work.py`): read about once a second while the agent runs, kept in memory
with the session's open agent and shown in its info (`work`), the session's change published
only when what it shows changes.

The end of a compaction goes into the chat once, as a notice keyed by the harness's id of it,
which says how it began, how full the context was before and after it and how long it took.
A compaction asked for from the page has the notice `session_changes` gives it instead. One
that ended more than a minute before the kernel began following the session, as it did before
a restart, gets none, so that opening a session again writes nothing when nothing happened.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime, timedelta

import anyio

from qoqpit.kernel.change_records import COMPACTION_KEY, compacted
from qoqpit.kernel.harness_side_work import Compaction, SideWork, SideWorkSession, shown
from qoqpit.kernel.harnesses import HarnessSession
from qoqpit.kernel.session_changes import SessionChanges
from qoqpit.kernel.session_records import now
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

Counting = Callable[[str, HarnessSession], AbstractAsyncContextManager[None]]
READING = 1.0
"""Seconds between two readings of a session's side work."""
EARLIER = timedelta(minutes=1)
"""How long before the kernel began following a session a compaction may have ended and
still get its notice."""


def following(sessions: Sessions, changes: SessionChanges, inner: Counting) -> Counting:
    """What `Sessions` enters around each open harness session: `inner`, and the following
    of the session's side work where its harness reads it."""

    @asynccontextmanager
    async def follow(id: str, session: HarnessSession) -> AsyncIterator[None]:
        async with inner(id, session):
            if not isinstance(session, SideWorkSession):
                yield
                return
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(Follower(sessions, changes, id).follow, session)
                try:
                    yield
                finally:
                    tasks.cancel_scope.cancel()

    return follow


class Follower:
    """The side work of one open session."""

    def __init__(self, sessions: Sessions, changes: SessionChanges, id: str) -> None:
        self.sessions, self.changes, self.id = sessions, changes, id
        self.began = now()
        self.told: set[str] = set()
        """The compactions whose end was seen, by their id."""
        self.seen: dict[str, datetime] = {}
        """When each compaction under way was first seen, for one whose start is not known."""

    async def follow(self, session: SideWorkSession) -> None:
        while True:
            try:
                await self.take(await session.side_work())
            except Exception as error:  # noqa: BLE001 - a failed reading is tried again
                log.warning("the side work of session %s could not be read: %s", self.id, error)
            await anyio.sleep(READING)

    async def take(self, work: SideWork | None) -> None:
        compaction = None if work is None else work.compaction
        if compaction is not None and compaction.ended is not None:
            await self.ended(compaction)
        live = self.sessions.live.get(self.id)
        if live is None:
            return
        since = now()
        if compaction is not None and compaction.ended is None:
            since = self.seen.setdefault(compaction.id, since)
        info = shown(work, since)
        if info != live.work:
            live.work = info
            self.sessions.changed(self.id)

    async def ended(self, compaction: Compaction) -> None:
        ended = compaction.ended
        if ended is None or compaction.id in self.told:
            return
        self.told.add(compaction.id)
        if ended < self.began - EARLIER:
            return
        if compaction.trigger != "auto" and self.changes.compacted_on_request(self.id, ended):
            return
        record = self.sessions.records.get(self.id)
        if record is None or record.ended is not None:
            return
        took = compaction.took
        if took is None and compaction.began is not None:
            took = ended - compaction.began
        window = None if record.context is None else record.context.window
        text = compacted(compaction.trigger, compaction.before, compaction.after, took, window)
        await self.sessions.chats.notice(self.id, text, key=f"{COMPACTION_KEY}{compaction.id}")
