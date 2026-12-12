"""Kinds of agents: the contract, and the declarative way to give one, a Markdown file.

A Markdown agent kind is a file: a front matter between `---` lines, then the
instructions a session of that kind starts with.

    ---
    name: Reviewer
    description: Reviews a pull request.
    use: When a pull request is ready for review.
    harness: my-harness
    icon: review
    ---
    You review pull requests...

`name` is required; `id`, `description`, `use`, `harness`, `start` and `icon`, the name of one of
the icons the page ships, are optional. The id is the file's name without `.md`, unless
the front matter gives one. A file named `AGENT.md` is a kind of its own folder: its id
is the folder's name, and every other file in the folder is the kind's reference
material.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from qoqpit.kernel.kinds import Kind

ID = re.compile(r"[a-z][a-z0-9-]*")
FOLDER_FILE = "AGENT.md"
"""The Markdown file of a kind that is a folder."""
FIELDS = ("id", "name", "description", "use", "harness", "icon", "start")
REFERENCE_LIMIT = 1_000_000
"""The most bytes of reference material a kind of agent has."""


@runtime_checkable
class AgentKind(Protocol):
    """A kind of agent, defined by its instructions.

    `id` is lowercase letters, digits and dashes, starting with a letter. `name` is a
    single non-empty line; `description`, what the kind does, and `use`, when to use it,
    are single lines, possibly empty. `harness` is the harness a session of the kind
    starts in when none is named, or None. `instructions` returns the same non-empty text
    every time it is asked, and `files` the same reference material: file contents by
    paths relative to the kind's folder, made available to the agent.
    """

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def use(self) -> str: ...

    @property
    def harness(self) -> str | None: ...

    async def instructions(self) -> str: ...

    async def files(self) -> Mapping[str, bytes]: ...


@runtime_checkable
class AgentKindIcon(Protocol):
    """A kind of agent that names its icon: one of those the page ships, by name, or None
    for the plain icon. A name the page does not ship is shown as the plain icon."""

    @property
    def icon(self) -> str | None: ...


@runtime_checkable
class AgentKindStart(Protocol):
    """A kind of agent that opens the conversation: the first message a new session of it is
    given when whoever starts it gives none, or None to wait for the person."""

    @property
    def start(self) -> str | None: ...


def version(instructions: str, files: Mapping[str, bytes]) -> str:
    """The version of a kind's instructions and reference material: it changes with them."""
    digests = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    content = json.dumps([instructions, digests], sort_keys=True).encode()
    return hashlib.sha256(content).hexdigest()


def _front_matter(path: Path, lines: list[str]) -> tuple[dict[str, str], str]:
    if not lines or lines[0].strip() != "---" or "---" not in (s.strip() for s in lines[1:]):
        raise ValueError(f"{path}: no front matter between --- lines")
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, colon, value = line.partition(":")
        if not colon or key.strip() not in FIELDS:
            raise ValueError(f"{path}: the front matter takes only {', '.join(FIELDS)}")
        fields[key.strip()] = value.strip()
    return fields, "\n".join(lines[end + 1 :]).strip()


def _reference(path: Path) -> dict[str, bytes]:
    """The files beside a kind's `AGENT.md`, hidden ones left out, by relative path; read
    only up to what is left of `REFERENCE_LIMIT`, and refused as soon as it is passed."""
    folder = path.parent.resolve()
    files: dict[str, bytes] = {}
    left = REFERENCE_LIMIT
    for file in sorted(path.parent.rglob("*")):
        relative = file.relative_to(path.parent)
        if relative == Path(FOLDER_FILE) or any(p.startswith(".") for p in relative.parts):
            continue
        if not file.resolve().is_relative_to(folder):
            raise ValueError(f"{file} leads outside the kind's folder")
        if file.is_file():
            with file.open("rb") as opened:
                data = opened.read(left + 1)
            if len(data) > left:
                limit = f"more than {REFERENCE_LIMIT} bytes of reference files"
                raise ValueError(f"{path.parent}: {limit}")
            files[relative.as_posix()] = data
            left -= len(data)
    return files


@dataclass(frozen=True)
class MarkdownAgentKind:
    id: str
    name: str
    text: str
    description: str = ""
    use: str = ""
    harness: str | None = None
    reference: Mapping[str, bytes] = field(default_factory=dict)
    icon: str | None = None
    start: str | None = None

    async def instructions(self) -> str:
        return self.text

    async def files(self) -> Mapping[str, bytes]:
        return self.reference

    @classmethod
    def read(cls, path: Path) -> "MarkdownAgentKind":
        """Read `path`; raise ValueError, naming the file, when it is not a valid agent kind."""
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as error:
            raise ValueError(f"{path}: {error}") from None
        fields, text = _front_matter(path, lines)
        in_folder = path.name == FOLDER_FILE
        id = fields.get("id") or (path.parent.name if in_folder else path.stem)
        if not ID.fullmatch(id):
            raise ValueError(f"{path}: {id!r} is not an agent kind id; name it with id:")
        if not fields.get("name"):
            raise ValueError(f"{path}: the front matter has no name")
        if not text:
            raise ValueError(f"{path}: no instructions after the front matter")
        harness = fields.get("harness") or None
        if harness is not None and not ID.fullmatch(harness):
            raise ValueError(f"{path}: {harness!r} is not a harness id")
        icon = fields.get("icon") or None
        if icon is not None and not ID.fullmatch(icon):
            raise ValueError(f"{path}: {icon!r} is not an icon name")
        return cls(
            id,
            fields["name"],
            text + "\n",
            fields.get("description", ""),
            fields.get("use", ""),
            harness,
            _reference(path) if in_folder else {},
            icon,
            fields.get("start") or None,
        )


AGENT_KINDS: Kind[AgentKind] = Kind(
    "agent-kinds", AgentKind, lambda kind: kind.id, MarkdownAgentKind.read
)
