"""Sessions that begin in a copy of another session's conversation: side chats
(`side_chats.py`) and forks (`forks.py`).

Their harness makes the copy (`CopyingHarness`) and tells it what it is. The first launch
copies the conversation as it stands. Every later launch of a side chat resumes the copy,
never the original, so two agents never run one conversation; a fork is a copy only at its
first launch, and later ones, a switch of its agent included, launch it as any session
(`copying`). A copy whose launch does not tell it what it is is told by the kernel's first
message, which its maker gives it (`untold`). What its conversation holds from before it
began is the copy, whose replies were counted for the original, and are not counted again
(`copied`). One that fails after its copy was made has its harness remove the copy from its
own store (`discard`), so that nothing of it is left.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING

from qoqpit.kernel.copy_records import ForkOf, SideOf
from qoqpit.kernel.full_folders import full_record
from qoqpit.kernel.harness_copies import ConversationCopy, CopyingHarness, DiscardingHarness
from qoqpit.kernel.harnesses import Harness, HarnessError, Launch, LaunchRequest
from qoqpit.kernel.native_history import NativeConversation
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_records import SessionRecord

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)


def copy_of(record: SessionRecord) -> SideOf | ForkOf | None:
    """What the session is a copy of: its session for a side chat, its original for a fork;
    None for a session started anew."""
    return record.side or record.fork


def copying(record: SessionRecord) -> SideOf | ForkOf | None:
    """What the session's launch copies: a side chat's session on every launch, a fork's
    original only at its first, before it has a launch or a switch of its own; None where
    the session launches as any session."""
    if record.fork is not None and (record.launch is not None or record.switch is not None):
        return None
    return copy_of(record)


class Copies:
    def __init__(self, records: Callable[[], dict[str, SessionRecord]]) -> None:
        self.records = records
        self.untold: set[str] = set()
        """Copies launched by a harness that has not told them their note."""
        self.made: dict[str, str] = {}
        """The conversation each copy's first launch named, where its harness fixes it."""
        self.share_notes: Callable[[str, str], Awaitable[None]] = no_notes
        """Let a fork, by its id, hold the notes its original holds (`notes.py`)."""

    async def launch(
        self, harness: Harness, record: SessionRecord, request: LaunchRequest, place: Place
    ) -> Launch:
        """The launch of a session, or of a copy in its own copy of the conversation."""
        copied = copying(record)
        if copied is None:
            return await harness.launch(request, place)
        if not isinstance(harness, CopyingHarness):
            raise HarnessError(f"{harness.name} cannot copy a conversation")
        if request.resume == copied.conversation:
            raise HarnessError("a copy never resumes the conversation it was copied from")
        copy = ConversationCopy(copied.conversation, copied.note)
        made = await harness.copy(request, copy, place)
        if made.launch.conversation == copied.conversation:
            raise HarnessError(f"{harness.name} named the original conversation for its copy")
        if request.resume is None:
            if made.launch.conversation is not None:
                self.made[record.id] = made.launch.conversation
            if not made.told:
                self.untold.add(record.id)
        return made.launch

    async def discard(
        self, harness: Harness, record: SessionRecord, place: Place, conversation: str | None
    ) -> str:
        """Have the harness remove the copy that the side chat or fork `record` began in,
        which failed, from its own store in `place`: `conversation` where its session named
        it, else the one its launch named. What of it is left, in words; empty when nothing
        is, or when it is no copy."""
        copied = copy_of(record)
        named = conversation or record.conversation or self.made.get(record.id)
        self.made.pop(record.id, None)
        if copied is None or named is None or named == copied.conversation:
            return ""
        if not isinstance(harness, DiscardingHarness):
            return f". {harness.name} keeps the copy of the conversation in its own files"
        copy = NativeConversation(record.id, named, record.folder, record.proot_home)
        try:
            await harness.discard_copy(copy, place)
        except (HarnessError, PlaceError, OSError) as error:
            log.warning("the copy of session %s was left: %s", record.id, error)
            return f". The copy of the conversation remains in {harness.name}'s files: {error}"
        return ""

    def copied(self, id: str) -> datetime | None:
        """When the side chat or fork `id` began; None for a session started anew."""
        record = self.records().get(id)
        return None if record is None or copy_of(record) is None else record.created


async def running_conversation(sessions: "Sessions", id: str) -> str | None:
    """The conversation the agent of the session `id` is in, as its harness says now; None
    where it does not run or cannot say."""
    live = sessions.live.get(id)
    if live is None:
        return None
    try:
        return await live.session.conversation()
    except (HarnessError, PlaceError, OSError):
        return None


async def to_copy(sessions: "Sessions", id: str) -> SessionRecord:
    """The record of the session `id` to copy: its folder a full path (`full_record`), and
    its conversation kept as its running agent names it where the record has none yet. The
    agent's new state is shown before its conversation is kept, so a session shown working
    in a conversation may not have it in its record yet."""
    record = await full_record(sessions, id)
    if record.conversation is not None:
        return record
    conversation = await running_conversation(sessions, id)
    if conversation is None:
        return record
    async with sessions.record_lock:
        record = sessions.record(id)
        if record.conversation is not None:
            return record
        record = record.model_copy(update={"conversation": conversation})
        await sessions.keep_records({**sessions.records, id: record})
    sessions.changed(id)
    return record


async def no_notes(_: str, __: str) -> None:
    return None
