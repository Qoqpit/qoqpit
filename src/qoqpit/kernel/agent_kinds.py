"""Kinds of agents: the contract, and the declarative way to give one, a Markdown file.

A Markdown agent kind is a file `<id>.md`: a front matter with `name` and an
optional `description`, then the instructions a session of that kind starts with.

    ---
    name: Reviewer
    description: Reviews a pull request.
    ---
    You review pull requests...
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from qoqpit.kernel.kinds import Kind

ID = re.compile(r"[a-z][a-z0-9-]*")


@runtime_checkable
class AgentKind(Protocol):
    """A kind of agent, defined by its instructions.

    `id` is lowercase letters, digits and dashes, starting with a letter. `name` is a
    single non-empty line and `description` a single line, possibly empty.
    `instructions` returns the same non-empty text every time it is asked.
    """

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    async def instructions(self) -> str: ...


@dataclass(frozen=True)
class MarkdownAgentKind:
    id: str
    name: str
    description: str
    text: str

    async def instructions(self) -> str:
        return self.text

    @classmethod
    def read(cls, path: Path) -> "MarkdownAgentKind":
        """Read `path`; raise ValueError, naming the file, when it is not a valid agent kind."""
        lines = path.read_text(encoding="utf-8").splitlines()
        if not ID.fullmatch(path.stem):
            raise ValueError(f"{path}: the file name is not an agent kind id")
        if (
            not lines
            or lines[0].strip() != "---"
            or "---" not in (line.strip() for line in lines[1:])
        ):
            raise ValueError(f"{path}: no front matter between --- lines")
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
        fields: dict[str, str] = {}
        for line in lines[1:end]:
            key, colon, value = line.partition(":")
            if not colon or key.strip() not in ("name", "description"):
                raise ValueError(f"{path}: front matter takes only name and description")
            fields[key.strip()] = value.strip()
        text = "\n".join(lines[end + 1 :]).strip()
        if not fields.get("name"):
            raise ValueError(f"{path}: the front matter has no name")
        if not text:
            raise ValueError(f"{path}: no instructions after the front matter")
        return cls(path.stem, fields["name"], fields.get("description", ""), text + "\n")


AGENT_KINDS: Kind[AgentKind] = Kind(
    "agent-kinds", AgentKind, lambda kind: kind.id, MarkdownAgentKind.read
)
