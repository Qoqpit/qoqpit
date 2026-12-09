"""A copy of a conversation: a new conversation that goes on from what another one holds.

A harness that follows `CopyingHarness` starts a session in a copy of an earlier
conversation of its own, the way its program makes one, and tells the copy what it is; the
original is left as it is, its agent running or not, and no agent ever runs it from the
copy. A harness that does not follow it offers no copy, and so no side chat and no fork.
The kernel's side chats (`side_chats.py`) and forks (`forks.py`) are made this way
(`copies.py`). A copy starts in the folder its request names, which for a fork may be a new
Git worktree, unless its harness is `FolderBound`. A side chat or fork that fails after its
copy was made has its harness remove the copy from its own store where it can
(`DiscardingHarness`), so that nothing of it is left.
"""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from qoqpit.kernel.harnesses import Launch, LaunchRequest
from qoqpit.kernel.native_history import NativeConversation
from qoqpit.kernel.places import Place


@dataclass(frozen=True)
class ConversationCopy:
    conversation: str
    """The harness's id of the conversation copied, as the original's session knows it."""
    note: str
    """What the copy is told before anything else: that it is a copy, and of what."""


@dataclass(frozen=True)
class CopyLaunch:
    launch: Launch
    told: bool
    """Whether the launch itself tells the copy `note`, as instructions it carries on
    every launch; otherwise the kernel gives the note to the agent as its own first
    message, once, before any of the person's."""


@runtime_checkable
class CopyingHarness(Protocol):
    """A harness that can start a session in a copy of one of its conversations."""

    async def copy(
        self, request: LaunchRequest, copy: ConversationCopy, place: Place
    ) -> CopyLaunch:
        """What to run in `place` to start the session `request.session` in a new copy
        of `copy.conversation` as it stands now, in the harness's own way; with
        `request.resume`, to resume that copy, made earlier, telling it again where the
        harness needs that. The launch names the copy's conversation when the harness
        fixes it, never the original's. `ValueError` or `HarnessError` when it cannot."""
        ...


@runtime_checkable
class DiscardingHarness(Protocol):
    """A copying harness that can remove a copy it made from its own store."""

    async def discard_copy(self, copy: NativeConversation, place: Place) -> None:
        """Remove the copy `copy.conversation`, made for the session `copy.session` in
        `copy.folder`, from the harness's own store in `place`, with what holds only it;
        nothing where it is not there. The original is never named. `HarnessError` or
        `PlaceError` when it cannot."""
        ...


@runtime_checkable
class FolderBound(Protocol):
    """A copying harness whose copy starts only in the folder the original's conversation
    was held in, as its program finds a conversation by its folder; it offers no fork into
    another folder, such as a new Git worktree."""

    @property
    def copies_in_original_folder(self) -> bool:
        """True where a copy starts only in the original's folder."""
        ...


def folder_bound(harness: object) -> bool:
    """Whether the harness's copy starts only in the original's folder."""
    return isinstance(harness, FolderBound) and harness.copies_in_original_folder
