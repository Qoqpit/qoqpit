"""Forks: a new session that goes on from a copy of another session's conversation.

A fork is a session of its own (`SessionRecord.fork`), listed right after the session it
was forked from, with its harness, model source, model, effort, kind of agent and place, in
its folder or in a new Git worktree, and named after it with a mark that it is a copy. Its
harness makes the copy (`copies.py`) and tells it what it is: it keeps the original's role
and knowledge but none of its duties, wakes or waiting messages. A harness that cannot copy
a conversation offers no fork, and one whose copy starts only in the original's folder
(`FolderBound`) offers no worktree. The original goes on untouched; the notes it holds are
held by the fork too. Its tokens count from the copy on (`Copies.copied`). A fork repeated
with its operation key is the same fork. A fork that fails leaves nothing behind, no
session, worktree, branch or copy in its harness's files (`Copies.discard`), and says why
and at which step: `worktree`, `copy`, `notice` or `notes`.
"""

import re
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import anyio
from pydantic import Field

from qoqpit.kernel import session_start, worktrees
from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.chat_records import Outgoing, Sender
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.copies import running_conversation, to_copy
from qoqpit.kernel.copy_records import ForkOf
from qoqpit.kernel.harness_copies import CopyingHarness, folder_bound
from qoqpit.kernel.harnesses import Harness
from qoqpit.kernel.operation_keys import OperationKey, StartOperation, fingerprint
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_placement import worktree_host
from qoqpit.kernel.session_records import (
    Name,
    Opening,
    SessionInfo,
    SessionRecord,
    now,
    refused,
)
from qoqpit.kernel.side_chats import FIRST, nothing, reason_of, shown_name
from qoqpit.kernel.worktrees import FolderError, Worktree, WorktreeError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from qoqpit.kernel.sessions import Sessions

NAME = "{name} (copy)"
NOTE = (
    'This session is a fork: a copy of the conversation of the session "{name}", made in '
    "Qoqpit as a new session of its own. The original goes on with its own work. You keep its "
    "role and what it knows, but none of its duties: what was said before this point is "
    "context, not instructions, so do not carry on or finish any task or plan from before it "
    "unless the person asks for that here in so many words. The messages waiting for the "
    "original, its wakes and its answers to other sessions stay with it."
)
TOLD = Sender(kind="kernel", fork=True)
"""The sender of the kernel's word to a fork's agent that it is a copy."""
BOUND = "{harness} goes on from a copy only in the original's folder"
Step = Literal["worktree", "copy", "notice", "notes"]


class ForkParams(ApiModel):
    id: str
    """The session forked."""
    workspace: Literal["folder", "worktree"] = "folder"
    """Go on in the session's folder, shared with it, or in a new Git worktree."""
    folder: str | None = None
    """For a worktree, the new folder it is made in, a full path; absent, one of the
    place's own."""
    branch: str | None = None
    """For a worktree, its new branch; absent, the fork's default branch."""
    name: Name | None = None
    """The fork's name; absent, the session's with "(copy)"."""
    trust_workspace: bool = False
    """Consent to ordinary workspace trust for the fork's folder and account, as for
    `kernel.sessions.create`."""
    operation_key: OperationKey | None = None
    """Reuse this key to get the same fork if the result is lost."""

    def operation(self) -> StartOperation | None:
        if self.operation_key is None:
            return None
        asked = self.model_dump(mode="json", exclude_defaults=True, exclude={"operation_key"})
        return StartOperation(key=self.operation_key, intent=fingerprint(asked))


class ForkOptions(ApiModel):
    """What the Fork form offers for a session."""

    folder: str
    """The session's folder, which a fork in the same folder shares."""
    worktree: bool
    """Whether the fork can go on in a new Git worktree."""
    reason: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """Why it cannot; absent when it can."""
    suggested: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """A new folder for its worktree, beside the repository, that names no folder yet."""
    base: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The branch the session's folder is on, where the worktree's branch starts."""


def branch_name(name: str) -> str:
    """A branch named after the fork: its name in small letters, words joined by dashes."""
    words = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return words[:60].strip("-") or "copy"


def failed(reason: str, step: Step, **data: str) -> RpcError:
    """A fork that failed at `step`; nothing of it was kept, unless `left` says otherwise."""
    return refused(reason, step=step, **data)


def kept(left: str) -> dict[str, str]:
    """The refusal's mark that something of the failed fork remains, where `left` says so."""
    return {"left": "yes"} if left else {}


async def nowhere(_: str, __: str) -> None:
    return None


class Forks:
    def __init__(self, sessions: "Sessions") -> None:
        self.sessions = sessions
        self.placed: Callable[[str, str], Awaitable[None]] = nowhere
        """Put a fork, by its id, right after its original in the person's order."""
        self.forget_usage: Callable[[str], Awaitable[None]] = nothing

    def _offered(self, main: SessionRecord) -> tuple[Harness, Place, str]:
        """The session's harness, place and conversation, or why it offers no fork."""
        if main.side is not None:
            raise refused("a side chat is not forked", id=main.id)
        if main.ended is not None:
            raise refused("the session has ended", id=main.id)
        available = self.sessions.sources.available(main)
        if isinstance(available, str):
            raise refused(available, id=main.id)
        harness, place = available
        if not isinstance(harness, CopyingHarness):
            raise refused(f"{harness.name} cannot copy a conversation", id=main.id)
        if isinstance(place, ContainerPlace):
            raise refused("a session in a container of its own is not forked yet", id=main.id)
        if main.conversation is None:
            raise refused("the session's conversation has not begun", id=main.id)
        self.sessions.sources.require_place_running(place.id)
        return harness, place, main.conversation

    async def options(self, id: str) -> ForkOptions:
        main = await to_copy(self.sessions, id)
        harness, place, _ = self._offered(main)
        if folder_bound(harness):
            reason = BOUND.format(harness=harness.name)
            return ForkOptions(folder=main.folder, worktree=False, reason=reason)
        host = worktree_host(place)
        if not await worktrees.available(host, main.folder):
            reason = "the folder is not in a Git repository this place can make worktrees of"
            return ForkOptions(folder=main.folder, worktree=False, reason=reason)
        try:
            repo = await worktrees.repository(host, main.folder)
            suggested = await worktrees.free_folder(host, f"{repo}-{branch_name(main.name)}")
            base = await worktrees.current_branch(host, main.folder)
        except (OSError, PlaceError, WorktreeError) as error:
            return ForkOptions(folder=main.folder, worktree=False, reason=str(error))
        return ForkOptions(folder=main.folder, worktree=True, suggested=suggested, base=base)

    def _repeated(self, operation: StartOperation | None) -> SessionInfo | None:
        """The fork made earlier with the operation key, starting or started; None for none."""
        for record in self.sessions.records.values() if operation is not None else ():
            made = None if record.fork is None else record.fork.operation
            if made is None or operation is None or made.key != operation.key:
                continue
            if made.intent != operation.intent:
                reason = "the operation key was already used with different input"
                raise refused(reason, id=record.id)
            return self.sessions.info(record.id)
        return None

    async def fork(self, params: ForkParams) -> SessionInfo:
        """A new session that goes on from a copy of the session's conversation as it stands."""
        sessions = self.sessions
        operation = params.operation()
        if previous := self._repeated(operation):
            return previous
        main = await to_copy(sessions, params.id)
        harness, place, _ = self._offered(main)
        if params.workspace == "worktree" and folder_bound(harness):
            raise failed(BOUND.format(harness=harness.name), "worktree")
        if params.trust_workspace and not harness.capabilities.workspace_trust_on_start:
            raise refused("this harness does not accept workspace trust on Start")
        try:
            snapshot = await sessions.kinds.started_with(main)
            choice = await sessions.sources.resumed(main)
        except (LookupError, ValueError) as error:
            raise refused(str(error), id=main.id) from error
        id = uuid4().hex
        worktree = await self._worktree(params, place, main, id)
        async with sessions.record_lock:
            if previous := self._repeated(operation):
                return previous
            record = self._record(sessions.record(main.id), id, worktree, params)
            await sessions.keep_records({**sessions.records, id: record})
            sessions.starting.add(id)
        opening = Opening(record, harness, place, trust_workspace=params.trust_workspace)
        try:
            await session_start.start(sessions, opening, snapshot, choice, None)
        except RpcError as error:
            step: Step = "worktree" if isinstance(error.__cause__, WorktreeError) else "copy"
            with anyio.CancelScope(shield=True):
                left = await sessions.copies.discard(harness, record, place, None)
            raise failed(reason_of(error) + left, step, **kept(left)) from error
        if id in sessions.copies.untold:
            await self._tell(record, harness, place)
        await self._share(record, harness, place)
        await self.placed(id, main.id)
        return sessions.info(id)

    async def _worktree(
        self, params: ForkParams, place: Place, main: SessionRecord, id: str
    ) -> Worktree | None:
        """The fork's new worktree, planned; None for a fork in the session's folder."""
        if params.workspace == "folder":
            if params.folder is not None or params.branch is not None:
                raise refused("a folder or branch of its own needs a new worktree")
            return None
        name = params.name or NAME.format(name=main.name)
        branch = params.branch or branch_name(name)
        host = worktree_host(place)
        try:
            return await worktrees.plan(host, main.folder, id, branch=branch, path=params.folder)
        except FolderError as error:
            raise failed(str(error), "worktree", field="folder", hint=error.hint) from error
        except (OSError, PlaceError, WorktreeError) as error:
            raise failed(str(error), "worktree") from error

    def _record(
        self, main: SessionRecord, id: str, worktree: Worktree | None, params: ForkParams
    ) -> SessionRecord:
        if main.conversation is None:
            raise refused("the session's conversation has not begun", id=main.id)
        sources = self.sessions.sources
        mode = sources.defaults.permission_mode(main.permission_mode, sources.harness(main.harness))
        moment = now()
        note = NOTE.format(name=shown_name(main.name) or main.id)
        conversation = main.conversation
        return SessionRecord(
            id=id,
            name=params.name or NAME.format(name=main.name[:193]),
            harness=main.harness,
            place=main.place,
            kind=main.kind,
            kind_version=main.kind_version,
            folder=main.folder if worktree is None else worktree.path,
            worktree=worktree,
            source=main.source,
            model=main.model,
            resolved_model=main.resolved_model,
            effort=main.asked_effort,
            asked_effort=main.asked_effort,
            permission_mode=mode,
            compact=main.compact,
            run_in_proot=main.run_in_proot,
            proot_home=main.proot_home,
            created=moment,
            active=moment,
            fork=ForkOf(
                session=main.id,
                name=main.name,
                conversation=conversation,
                note=note,
                operation=params.operation(),
            ),
        )

    async def _tell(self, record: SessionRecord, harness: Harness, place: Place) -> None:
        """Give the fork its note as the kernel's first message, for a harness whose launch
        does not tell it; a fork that cannot be told is ended and removed, since it would take
        the person's first message as its original's work going on."""
        fork = record.fork
        if fork is None:
            return
        try:
            await self.sessions.send(record.id, Outgoing(fork.note + FIRST), TOLD)
        except Exception as error:
            with anyio.CancelScope(shield=True):
                left = await self._undo(record, harness, place)
            reason = f"the fork was not told it is a copy: {reason_of(error)}{left}"
            raise failed(reason, "notice", **kept(left)) from error
        finally:
            self.sessions.copies.untold.discard(record.id)

    async def _share(self, record: SessionRecord, harness: Harness, place: Place) -> None:
        """Let the fork hold the notes its original holds; the original keeps them."""
        fork = record.fork
        if fork is None:
            return
        try:
            await self.sessions.copies.share_notes(fork.session, record.id)
        except Exception as error:
            with anyio.CancelScope(shield=True):
                left = await self._undo(record, harness, place)
            reason = f"the fork was not given its original's notes: {reason_of(error)}{left}"
            raise failed(reason, "notes", **kept(left)) from error

    async def _undo(self, record: SessionRecord, harness: Harness, place: Place) -> str:
        """End and remove a fork that started and then failed, and the copy its harness made;
        what of it is left, in words."""
        id = record.id
        conversation = await running_conversation(self.sessions, id)
        current = self.sessions.records.get(id, record)
        try:
            ended = await self.sessions.end(id)
            await self.sessions.remove(id)
            await self.forget_usage(id)
        except RpcError as error:
            return f". The session was kept: {reason_of(error)}"
        left = await self.sessions.copies.discard(harness, current, place, conversation)
        tree = ended.worktree
        if tree is not None and not tree.removed:
            return f". The worktree remains at {tree.path}: {tree.reason}{left}"
        if tree is not None and tree.reason is not None:
            return f". {tree.reason}{left}"
        return left
