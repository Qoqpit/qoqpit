"""The public API of sessions: `kernel.sessions.*` and their events."""

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.session_records import Name, NewSession, SessionInfo, SessionRemoved
from qoqpit.kernel.sessions import Sessions


class SessionId(ApiModel):
    id: str


class SessionName(ApiModel):
    id: str
    name: Name


class SessionList(ApiModel):
    sessions: list[SessionInfo]


def declare(kernel: Namespace, sessions: Sessions) -> None:
    kernel.topic(
        "sessions.changed",
        SessionInfo,
        "A session was created, renamed, resumed or ended, or its state changed.",
    )
    kernel.topic("sessions.removed", SessionRemoved, "An ended session's record was removed.")

    @kernel.method("sessions.create")
    async def create(params: NewSession) -> SessionInfo:
        """Start a session: launch the harness's agent in the place and open it.

        With `message`, the agent is given it once it runs.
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

    @kernel.method("sessions.rename")
    async def rename(params: SessionName) -> SessionInfo:
        """Give a session the person's name for it."""
        return await sessions.rename(params.id, params.name)

    @kernel.method("sessions.resume")
    async def resume(params: SessionId) -> SessionInfo:
        """Start an interrupted session's agent again, in its own conversation, or
        follow it again when it is found to run after all.

        Refused while its state is unknown, and while another session's agent runs
        that conversation or may still run it.
        """
        return await sessions.resume(params.id)

    @kernel.method("sessions.end")
    async def end(params: SessionId) -> SessionInfo:
        """Stop a session's agent and keep its record, as ended."""
        return await sessions.end(params.id)

    @kernel.method("sessions.remove")
    async def remove(params: SessionId) -> None:
        """Remove an ended session's record."""
        await sessions.remove(params.id)
