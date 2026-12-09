"""Sessions that begin in a copy of another session's conversation: side chats
(`side_chats.py`) and forks (`forks.py`).

Their harness makes the copy (`CopyingHarness`) and tells it what it is. The first launch
copies the conversation as it stands, every later one resumes the copy, never the original,
so two agents never run one conversation. A copy whose launch does not tell it what it is
is told by the kernel's first message, which its maker gives it (`untold`). What its
conversation holds from before it began is the copy, whose replies were counted for the
original, and are not counted again (`copied`).
"""

from collections.abc import Callable
from datetime import datetime

from qoqpit.kernel.harness_copies import ConversationCopy, CopyingHarness
from qoqpit.kernel.harnesses import Harness, HarnessError, Launch, LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.kernel.session_records import ForkOf, SessionRecord, SideOf


def copy_of(record: SessionRecord) -> SideOf | ForkOf | None:
    """What the session is a copy of: its session for a side chat, its original for a fork;
    None for a session started anew."""
    return record.side or record.fork


class Copies:
    def __init__(self, records: Callable[[], dict[str, SessionRecord]]) -> None:
        self.records = records
        self.untold: set[str] = set()
        """Copies launched by a harness that has not told them their note."""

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
        if not made.told and request.resume is None:
            self.untold.add(record.id)
        return made.launch

    def copied(self, id: str) -> datetime | None:
        """When the side chat or fork `id` began; None for a session started anew."""
        record = self.records().get(id)
        return None if record is None or copy_of(record) is None else record.created
