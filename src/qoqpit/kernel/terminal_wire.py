"""What the terminal methods take and give on the wire, and their errors."""

import base64
import binascii
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, PlainSerializer, WithJsonSchema

from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.place_lifecycle import MachineState, PlaceAbout
from qoqpit.kernel.places import (
    MAX_SIZE,
    TERMINAL_NAME,
    PlaceUnreachableError,
    TerminalExistsError,
    TerminalInfo,
    TerminalNotFoundError,
)

PLACE_UNREACHABLE = -32001
TERMINAL_EXISTS = -32002
TERMINAL_NOT_FOUND = -32003


def _decode(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return base64.b64decode(value, validate=True)
        except binascii.Error:
            raise ValueError("not standard base64") from None
    return value


Bytes = Annotated[
    bytes,
    BeforeValidator(_decode),
    PlainSerializer(lambda data: base64.b64encode(data).decode("ascii"), return_type=str),
    WithJsonSchema({"type": "string", "contentEncoding": "base64"}),
]
"""Bytes on the wire: standard base64 (RFC 4648) without line breaks."""

TerminalName = Annotated[str, Field(pattern=f"^{TERMINAL_NAME.pattern}$")]
Size = Annotated[int, Field(ge=1, le=MAX_SIZE)]


class TerminalRef(ApiModel):
    place: str
    name: TerminalName


class TerminalEntry(ApiModel):
    place: str
    name: str
    alive: bool
    width: int
    height: int

    @classmethod
    def from_info(cls, place: str, info: TerminalInfo) -> "TerminalEntry":
        return cls(
            place=place, name=info.name, alive=info.alive, width=info.width, height=info.height
        )


class PlaceEntry(ApiModel):
    id: str
    name: str
    reachable: bool
    reason: str | None = None
    unavailable: bool = Field(default=False, exclude_if=lambda value: not value)
    """The place cannot work on this computer as it stands (`reason` says why), rather than
    being out of reach for a while."""
    machine: MachineState | None = None
    worktree_only: bool = Field(default=False, exclude_if=lambda value: not value)
    plugin: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The plugin that gives the place."""
    about: PlaceAbout | None = Field(default=None, exclude_if=lambda value: value is None)
    """What the place says of itself for people, when it says it."""


class TerminalList(ApiModel):
    terminals: list[TerminalEntry]
    places: list[PlaceEntry]


class StartTerminal(ApiModel):
    place: str
    name: TerminalName
    command: list[str] = Field(min_length=1)
    """The program and its arguments, not a shell line."""
    folder: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    width: Size = 80
    height: Size = 24


class TerminalInput(ApiModel):
    place: str
    name: TerminalName
    data: Bytes


class TerminalResize(ApiModel):
    place: str
    name: TerminalName
    width: Size
    height: Size


class TerminalChanged(ApiModel):
    place: str
    name: str
    change: Literal["started", "ended"]


class TerminalSize(ApiModel):
    width: int
    height: int


class TerminalResized(TerminalRef):
    width: int
    height: int


class TerminalOutput(ApiModel):
    place: str
    name: str
    data: Bytes
    screen: bool = False
    """The data is the whole current screen, which replaces what the client shows."""
    screen_too_large: bool = False
    """The current screen is larger than the kernel sends; output follows from here."""
    ended: bool = False
    """The terminal is gone; this is the watch's last notification."""
    tmux: TerminalSize | None = Field(default=None, exclude_if=lambda size: size is None)
    """Capture dimensions. tmux answers standard DSR 5/6 and DA1/DA2 for this watch."""


Key = tuple[str, str]


@contextmanager
def place_errors(place: str, name: str | None = None) -> Iterator[None]:
    data = {"place": place} | ({} if name is None else {"name": name})
    try:
        yield
    except PlaceUnreachableError as failure:
        reason = {"reason": str(failure)}
        raise RpcError(PLACE_UNREACHABLE, "Place unreachable", data | reason) from None
    except TerminalExistsError:
        raise RpcError(TERMINAL_EXISTS, "Terminal exists", data) from None
    except TerminalNotFoundError:
        raise RpcError(TERMINAL_NOT_FOUND, "Terminal not found", data) from None
