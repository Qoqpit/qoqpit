"""The public API of sessions: `kernel.sessions.*` and their events."""

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.session_records import (
    Name,
    NewSession,
    SessionInfo,
    SessionInstructions,
    SessionRemoved,
    refused,
)
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.usage import UsageBook


class SessionId(ApiModel):
    id: str


class SessionName(ApiModel):
    id: str
    name: Name


class SessionList(ApiModel):
    sessions: list[SessionInfo]


def declare(kernel: Namespace, sessions: Sessions, usage: UsageBook) -> None:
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
        `message`, the agent is given it once it runs.
        """
        return await sessions.create(params)

    @kernel.method("sessions.list")
    async def list_sessions(_params: NoParams) -> SessionList:
        """Every session, the oldest first, ended ones too until they are removed."""
        records = sorted(sessions.records.values(), key=lambda record: record.created)
        return SessionList(sessions=[sessions.info(record.id) for record in records])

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
        """Stop a session's agent and keep its record, as ended."""
        return await sessions.end(params.id)

    @kernel.method("sessions.remove", finish_on_disconnect=True)
    async def remove(params: SessionId) -> None:
        """Remove an ended session's record and its token use."""
        await sessions.remove(params.id)
        await usage.forget(params.id)
