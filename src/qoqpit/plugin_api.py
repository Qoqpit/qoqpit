"""What a plugin imports: everything it needs, and nothing of the kernel's insides."""

from qoqpit.kernel.agent_kinds import AGENT_KINDS, AgentKind
from qoqpit.kernel.api.table import ApiModel, Caller, NoParams, RpcError
from qoqpit.kernel.places import (
    PLACES,
    Attachment,
    CommandResult,
    Place,
    PlaceError,
    PlaceState,
    PlaceUnreachableError,
    TerminalExistsError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
    launch_files,
)
from qoqpit.kernel.plugins import Plugin
from qoqpit.kernel.settings import Setting

__all__ = [
    "AGENT_KINDS",
    "PLACES",
    "AgentKind",
    "ApiModel",
    "Attachment",
    "Caller",
    "CommandResult",
    "NoParams",
    "Place",
    "PlaceError",
    "PlaceState",
    "PlaceUnreachableError",
    "Plugin",
    "RpcError",
    "Setting",
    "TerminalExistsError",
    "TerminalInfo",
    "TerminalNotFoundError",
    "TerminalSpec",
    "launch_files",
]
