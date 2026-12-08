"""What the agents of the sessions that hold a note are told when the person changes it or
starts it for them.

The notice goes into the session's conversation as the kernel's words, through the same
waiting queue as the person's messages, so that an agent at work takes it once it is
idle. A session whose agent does not run now, but which may run again, has the notice
kept in that queue, which its agent takes once resumed; an ended session is told
nothing. A session is told only once while an earlier notice about the same note is being
given or still waits for it; a session not told learns of the change from the refusal of
a write based on an older version.
"""

import logging
from dataclasses import dataclass, field

from qoqpit.kernel.chat_records import KERNEL
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.note_records import Note
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

PREFIX = "note-"


def event_of(note: Note) -> str:
    """The notice's event in the conversation: one per note and version."""
    return f"{PREFIX}{note.id}.{note.version}"


def about(event: str, note: Note) -> bool:
    return event.startswith(PREFIX) and event.rpartition(".")[0] == f"{PREFIX}{note.id}"


@dataclass
class NoteNotices:
    sessions: Sessions
    _giving: set[tuple[str, str]] = field(default_factory=set)
    """The sessions and notes whose notice is being given now."""

    async def tell(self, note: Note, text: str, holders: list[str]) -> None:
        """Tell each of `holders` that is not ended, in the background, unless a notice
        about the note is being given to it or still waits for it."""
        for holder in holders:
            record = self.sessions.records.get(holder)
            gone = record is None or record.ended is not None or holder in self.sessions.ending
            if gone or (holder, note.id) in self._giving:
                continue
            chat = await self.sessions.chats.open(holder)
            if any(about(row.id, note) for row in chat.kept.waiting):
                continue
            self._giving.add((holder, note.id))
            self.sessions.tasks().start_soon(self._give, holder, note, text)

    async def _give(self, holder: str, note: Note, text: str) -> None:
        try:
            if holder in self.sessions.live:
                await self.sessions.send(holder, Outgoing(text), KERNEL, event_of(note))
            else:
                await self.sessions.chats.retain(holder, text, KERNEL, event_of(note))
        except Exception:
            told = f"version {note.version} of {note.id}"
            log.exception("session %s was not told of %s", holder, told)
        finally:
            self._giving.discard((holder, note.id))
