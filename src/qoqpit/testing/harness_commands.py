"""The shared checks of the commands and skills a harness tells (`CommandSession`): told at
once, right after the session opens, each name once per sign and typed as one word, a
description of one line, and the program's own commands before the skills. A harness that
tells none is not asked."""

from collections.abc import Callable

import anyio
import pytest

from qoqpit.kernel.harness_commands import DESCRIPTION, CommandSession, listed
from qoqpit.kernel.harnesses import Harness, Running
from qoqpit.kernel.places import Place
from qoqpit.testing.harness_activity import launched

AT_ONCE = 1.0
"""Seconds the commands may take: what the harness read so far, never a wait for the program."""


class HarnessCommandsContract:
    @pytest.mark.anyio
    async def test_the_commands_are_told_at_once_each_once_as_one_word(
        self, harness: Harness, place: Place, drive: Callable[[Running], object]
    ) -> None:
        running = await launched(harness, place)
        async with harness.open(running, place) as session:
            drive(running)
            if not isinstance(session, CommandSession):
                pytest.skip("the harness tells no commands")
            with anyio.fail_after(AT_ONCE):
                commands = list(await session.commands())

        assert len(listed(commands)) == len(commands)
        for command in commands:
            assert command.name == command.name.strip()
            assert command.sign in ("/", "$")
            assert not command.name.startswith(command.sign)
            assert "\n" not in command.description
            assert len(command.description) <= DESCRIPTION
        own = [command.built_in for command in commands]
        assert own == sorted(own, reverse=True)
