"""Stop Copilot's turn: Ctrl+C while it works, or Escape on the one permission request its
box shows. Each key is sent at most once for its turn or request, and the stop holds only
once the event log says the turn was aborted, and the request cancelled."""

from typing import Protocol

import anyio

from qoqpit.plugin_api import Attachment, HarnessHistory, RpcError, WaitingFor

STOP, CANCEL = b"\x03", b"\x1b"
STOP_REFUSED = "GitHub Copilot did not confirm the interruption. Check its terminal."


class Screen(Protocol):
    @property
    def draft(self) -> str | None: ...

    @property
    def working(self) -> bool: ...

    @property
    def waiting(self) -> WaitingFor | None: ...

    @property
    def tool_permission(self) -> bool: ...


class Log(Protocol):
    turn: str
    abort: str
    working: bool
    permissions: dict[str, tuple[str, str]]
    cancelled: set[str]


class Harness(Protocol):
    confirm: float


class Session(Protocol):
    ended: bool
    attempted: set[str]
    history: HarnessHistory
    log: Log
    harness: Harness

    async def look(self, terminal: Attachment, *, confirm_paste: bool = False) -> Screen: ...


def stop_refused(reason: str = STOP_REFUSED) -> RpcError:
    return RpcError(-32004, "Refused", {"reason": reason})


async def stop_in(session: Session, terminal: Attachment) -> None:
    screen, log = await session.look(terminal), session.log
    if log.permissions and not screen.tool_permission:
        if session.attempted.isdisjoint(log.permissions):
            raise stop_refused(
                "No key was sent. Press Stop again when Copilot shows the permission prompt "
                "for this request."
            )
        raise stop_refused()
    if screen.tool_permission:
        if len(log.permissions) != 1:
            raise stop_refused()
        (request,) = log.permissions
        await interrupt(session, terminal, CANCEL, request)
    elif screen.working and screen.draft == "" and log.working:
        await interrupt(session, terminal, STOP, log.turn)
    elif (log.working or screen.working) and not screen.waiting:
        raise stop_refused()


async def interrupt(session: Session, terminal: Attachment, key: bytes, id: str) -> None:
    if not id or id in session.attempted:
        raise stop_refused()
    turn = session.log.turn
    if not turn or session.log.abort == turn:
        raise stop_refused()
    session.attempted.add(id)
    await terminal.send(key)
    with anyio.move_on_after(session.harness.confirm):
        while not session.ended and not confirmed(session.log, key, id, turn):
            await session.history.wait()
    if not confirmed(session.log, key, id, turn):
        raise stop_refused()


def confirmed(log: Log, key: bytes, id: str, turn: str) -> bool:
    return log.abort == turn and (key != CANCEL or id in log.cancelled)
