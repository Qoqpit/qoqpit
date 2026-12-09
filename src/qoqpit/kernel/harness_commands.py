"""The commands and skills a session's agent takes in its message box, as its harness knows
them: the program's own commands, which no record of the session lists, and the skills its
conversation was told of, a plugin's among them.

A harness that knows them offers `CommandSession`. The page lists them when the person types
`/` (or the sign a skill is taken after, such as `$`) in the message field
(`kernel.sessions.commands`); a session whose harness offers none lists nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel

CommandKind = Literal["command", "skill"]
Sign = Literal["/", "$"]
DESCRIPTION = 300
"""The longest description kept, in characters."""


@dataclass(frozen=True)
class Command:
    """One thing the agent takes after a sign at the start of a word of its message box."""

    name: str
    """As typed after the sign, without it; a plugin's as `<plugin>:<name>` where the
    program names it so."""
    description: str = ""
    """What it does, in one line; empty where the program lists the name alone."""
    kind: CommandKind = "command"
    sign: Sign = "/"
    built_in: bool = False
    """One of the program's own commands, rather than one the conversation lists."""
    plugin: str | None = None
    """The plugin that brought it, where the program says so."""
    menu: bool = False
    """It opens a menu in the program's terminal rather than doing its work at once."""


@runtime_checkable
class CommandSession(Protocol):
    """A session whose harness knows the commands and skills its agent takes."""

    async def commands(self) -> Sequence[Command]:
        """What the agent takes now: the program's own commands, then the skills its
        conversation lists, each name once per sign. Quick: what the harness read so far,
        never a wait for the program."""
        ...


class CommandInfo(ApiModel):
    """A command or skill as the page lists it."""

    name: str = Field(min_length=1)
    """As typed after `sign`, without it."""
    description: str
    kind: CommandKind
    """`command`: the program's own or a command it lists; `skill`: a skill."""
    sign: Sign
    built_in: bool
    plugin: str | None = None
    menu: bool
    """It opens a menu in the agent's terminal."""


class CommandList(ApiModel):
    commands: list[CommandInfo]
    """The program's own commands first, then the skills, each name once per sign; empty
    while the agent does not run or its harness knows none."""
    known: bool
    """Whether the session's harness told them: false while its agent does not run, for a
    harness that tells none and for one that did not answer in time."""


def listed(commands: Sequence[Command]) -> list[CommandInfo]:
    """`commands` as the API gives them: each name once per sign, the later one winning,
    in the order first given; one without a name, or with a space in it, left out."""
    kept: dict[tuple[str, str], CommandInfo] = {}
    for command in commands:
        name = command.name.strip()
        if not name or any(character.isspace() for character in name):
            continue
        kept[command.sign, name] = CommandInfo(
            name=name,
            description=" ".join(command.description.split())[:DESCRIPTION],
            kind=command.kind,
            sign=command.sign,
            built_in=command.built_in,
            plugin=command.plugin,
            menu=command.menu,
        )
    return list(kept.values())
