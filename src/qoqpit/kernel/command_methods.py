"""The public API of the commands a session's agent takes: `kernel.sessions.commands`."""

import logging

import anyio

from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.harness_commands import CommandList, CommandSession, listed
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)
WAIT = 5.0
"""Seconds a harness has to tell its commands."""


class SessionCommands(ApiModel):
    id: str


def declare(kernel: Namespace, sessions: Sessions) -> None:
    @kernel.method("sessions.commands")
    async def commands(params: SessionCommands) -> CommandList:
        """The commands and skills the session's agent takes in its message box.

        The program's own commands, which its harness knows, then the skills its
        conversation lists, a plugin's among them, each with what it does, the sign it is
        typed after (`/`, or `$` where the program takes skills so), whether it is one of
        the program's own and whether it opens a menu in the agent's terminal. Empty while
        the agent does not run, and for a harness that tells none (`known` false).
        """
        sessions.record(params.id)
        live = sessions.live.get(params.id)
        if live is None or not isinstance(live.session, CommandSession):
            return CommandList(commands=[], known=False)
        found = None
        with anyio.move_on_after(WAIT):
            try:
                found = await live.session.commands()
            except Exception as error:  # noqa: BLE001 - a harness that fails lists nothing
                log.warning("session %s could not tell its commands: %s", params.id, error)
        return CommandList(commands=listed(found or ()), known=found is not None)
