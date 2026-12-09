"""Sessions that begin in a copy of another session's conversation: side chats
(`side_chats.py`) and forks (`forks.py`).

Their harness makes the copy (`CopyingHarness`) and tells it what it is. The first launch
copies the conversation as it stands, every later one resumes the copy, never the original,
so two agents never run one conversation. A copy whose launch does not tell it what it is
is told by the kernel's first message, which its maker gives it (`untold`). What its
conversation holds from before it began is the copy, whose replies were counted for the
original, and are not counted again (`copied`). One that fails after its copy was made has
its harness remove the copy from its own store (`discard`), so that nothing of it is left.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING

from qoqpit.kernel.harness_copies import ConversationCopy, CopyingHarness, DiscardingHarness
from qoqpit.kernel.harnesses import Harness, HarnessError, Launch, LaunchRequest
from qoqpit.kernel.native_history import NativeConversation
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_records import ForkOf, SessionRecord, SideOf

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)


def copy_of(record: SessionRecord) -> SideOf | ForkOf | None:
    """What the session is a copy of: its session for a side chat, its original for a fork;
    None for a session started anew."""
    return record.side or record.fork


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
        copied = copy_of(record)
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


async def no_notes(_: str, __: str) -> None:
    return None
