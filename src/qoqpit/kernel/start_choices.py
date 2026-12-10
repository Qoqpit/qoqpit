"""What a session can start with besides its model: a reasoning effort, a permission mode
and an auto-compact size, each given through the harness's own start options and for that
session only (`Capabilities.start`)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from qoqpit.kernel.harnesses import LaunchRequest


@dataclass(frozen=True)
class PermissionMode:
    id: str
    """As the harness names it, such as `acceptEdits`."""
    name: str
    """One or two words for people."""
    note: str = ""
    """What the agent may do in it, in plain words."""
    unattended: bool = False
    """Whether the agent acts in it without asking the person first."""


@dataclass(frozen=True)
class Start:
    """A session's start choices, each None for the harness's own."""

    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    compact: str | None = None

    @classmethod
    def of(cls, request: "LaunchRequest") -> "Start":
        return cls(request.model, request.effort, request.permission_mode, request.compact)


@dataclass(frozen=True)
class StartChoices:
    """What a new session of the harness can start with, and how its program is told.

    `options` gives the program's own start options for the choices, the model's too,
    and nothing for a choice that is None. They apply to that session only: none of them
    writes the program's own configuration or saves a default for its later sessions.
    """

    program: str
    """The program's name, as the command that starts a session begins."""
    options: Callable[[Start], Sequence[str]]
    efforts: Sequence[str] = ()
    """The efforts offered while the model is the harness's own default, lowest first; a
    model's own (`Model.efforts`) are offered for it."""
    permission_modes: Sequence[PermissionMode] = ()
    compact: Sequence[str] = ()
    """The auto-compact sizes it starts with (`auto`, `200k`, `1m`)."""
    permission_default: str | None = None
    """The permission mode a new session starts in until the person picks another in
    Settings → Default sessions, one in which the agent acts without asking; a session kept
    with none resumes in it."""
    compact_default: str | None = None
    """The one of `compact` a new session starts with where neither the person nor the
    settings name one; None leaves it to the program."""

    def __post_init__(self) -> None:
        modes = [mode.id for mode in self.permission_modes]
        if self.permission_default is not None and self.permission_default not in modes:
            raise ValueError(f"{self.permission_default!r} is not one of the permission modes")
