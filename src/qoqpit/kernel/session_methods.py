"""The public API of sessions: `kernel.sessions.*` and their events."""

from functools import partial

from qoqpit.kernel import answer_lengths, worktrees
from qoqpit.kernel.answer_lengths import AnswerLength, LengthOptions
from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.command_methods import declare as declare_commands
from qoqpit.kernel.fork_methods import declare as declare_forks
from qoqpit.kernel.full_folders import full_folder
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.plain_terminals import PlainTerminals
from qoqpit.kernel.session_groups import SessionGroupStore, declare_groups
from qoqpit.kernel.session_peeks import declare as declare_peeks
from qoqpit.kernel.session_placement import worktree_host
from qoqpit.kernel.session_records import (
    Name,
    NewSession,
    SessionInfo,
    SessionInstructions,
    SessionRemoved,
    refused,
)
from qoqpit.kernel.session_switch import declare as declare_switch
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.side_chat_methods import declare as declare_side_chats
from qoqpit.kernel.usage import UsageBook


class SessionId(ApiModel):
    id: str


class SessionName(ApiModel):
    id: str
    name: Name


class SessionFolder(ApiModel):
    place: str
    folder: str


class WorkspaceOptions(ApiModel):
    worktree: bool
    folder: str | None = None
    """The full path a session started with the folder works in, taken from the place's
    home folder when the folder is relative or starts with `~`; None when the place cannot
    tell it now."""


class SessionList(ApiModel):
    sessions: list[SessionInfo]


class SessionLength(ApiModel):
    id: str
    length: AnswerLength | None
    """None to follow the default, `kernel.sessions.answerLength`, again."""


def declare_workspace(kernel: Namespace, sessions: Sessions) -> None:
    @kernel.method("sessions.workspaceOptions")
    async def workspace_options(params: SessionFolder) -> WorkspaceOptions:
        """Whether the folder in this place can be used to start a Git worktree, and the
        full path a session started with it works in."""
        place = sessions.sources.place(params.place)
        sessions.sources.require_place_running(place.id)
        host = worktree_host(place)
        try:
            folder = await full_folder(host, params.folder)
        except PlaceError:
            return WorkspaceOptions(worktree=False)
        return WorkspaceOptions(worktree=await worktrees.available(host, folder), folder=folder)


def declare_lengths(kernel: Namespace, sessions: Sessions) -> None:
    """Declare the answer length of typed messages: the default and each session's own."""
    settings = sessions.sources.settings
    default = settings.declare("kernel", answer_lengths.DEFAULT)

    @kernel.method("answerLengths.list")
    async def list_lengths(_params: NoParams) -> LengthOptions:
        """The answer lengths a typed message may ask for, each with the note it gives the
        agent after the message, and the default of a session without its own choice."""
        return answer_lengths.options(answer_lengths.chosen(settings.value(default)))

    @kernel.method("sessions.setAnswerLength", finish_on_disconnect=True)
    async def set_length(params: SessionLength) -> SessionInfo:
        """Choose the length of answers a session's typed messages ask for, the same on
        every page and after a restart; null follows the default again. A client asks for
        it with each message (`kernel.sessions.send`'s `answerLength`)."""
        sessions.record(params.id)
        await sessions.update(params.id, answer_length=params.length)
        sessions.changed(params.id)
        return sessions.info(params.id)


def declare(
    kernel: Namespace, sessions: Sessions, usage: UsageBook, terminals: PlainTerminals
) -> SessionGroupStore:
    """Declare `kernel.sessions.*`, `kernel.sessions.commands`, forks and peeks among them,
    `kernel.sideChats.*`, and `kernel.sessionGroups.*`, whose store it returns."""
    declare_workspace(kernel, sessions)
    declare_lengths(kernel, sessions)
    declare_commands(kernel, sessions)
    declare_side_chats(kernel, sessions, usage)
    declare_switch(kernel, sessions.switches)
    declare_peeks(kernel, sessions)
    usage.copied = sessions.copies.copied
    groups = declare_groups(kernel, sessions, terminals)
    declare_forks(kernel, sessions, usage, groups)
    kernel.topic(
        "sessions.changed",
        SessionInfo,
        "A session was created, renamed, resumed or ended, or its state changed.",
    )
    kernel.topic("sessions.removed", SessionRemoved, "An ended session's record was removed.")

    @kernel.method("sessions.create", finish_on_disconnect=True)
    async def create(params: NewSession) -> SessionInfo:
        """Start a session: launch the harness's agent in the place and open it.

        With `kind`, the agent starts with the kind's instructions, and the kind's files
        are handed to the place; without `harness`, the kind's own harness is used. With
        `message`, the agent is given it once it runs. The workspace defaults to the named
        folder. Choose `worktree` for a new Git checkout and branch of the folder's repository.
        With `group`, the session goes to the end of that group of the list.
        """
        return await groups.start(params.group, partial(sessions.create, params))

    @kernel.method("sessions.list")
    async def list_sessions(_params: NoParams) -> SessionList:
        """Every session, the oldest first, ended ones too until they are removed; the
        person's order and groups are `kernel.sessionGroups.list`. Side chats are
        `kernel.sideChats.list`."""
        records = sorted(sessions.records.values(), key=lambda record: record.created)
        listed = [record for record in records if record.side is None]
        return SessionList(sessions=[sessions.info(record.id) for record in listed])

    @kernel.method("sessions.get")
    async def get(params: SessionId) -> SessionInfo:
        """One session."""
        return sessions.info(params.id)

    @kernel.method("sessions.instructions")
    async def instructions(params: SessionId) -> SessionInstructions:
        """The instructions a session started with, which a resume keeps, even when its
        kind changed since."""
        try:
            return await sessions.kinds.instructions(sessions.record(params.id))
        except LookupError as error:
            raise refused(str(error), id=params.id) from error

    @kernel.method("sessions.rename", finish_on_disconnect=True)
    async def rename(params: SessionName) -> SessionInfo:
        """Give a session the person's name for it."""
        return await sessions.rename(params.id, params.name)

    @kernel.method("sessions.resume", finish_on_disconnect=True)
    async def resume(params: SessionId) -> SessionInfo:
        """Start an interrupted session's agent again, in its own conversation, or
        follow it again when it is found to run after all.

        Refused while its state is unknown, and while another session's agent runs
        that conversation or may still run it.
        """
        return await sessions.resume(params.id)

    @kernel.method("sessions.end", finish_on_disconnect=True)
    async def end(params: SessionId) -> SessionInfo:
        """Stop a session's agent and keep its record, as ended; its side chat is closed."""
        ended = await sessions.end(params.id)
        await sessions.side_chats.ended(params.id)
        return ended

    @kernel.method("sessions.remove", finish_on_disconnect=True)
    async def remove(params: SessionId) -> None:
        """Remove an ended session's record and its token use, and its side chats'."""
        await sessions.remove(params.id)
        await usage.forget(params.id)
        await sessions.side_chats.removed(params.id)

    return groups
