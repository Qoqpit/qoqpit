"""Whether Claude Code went quiet in a working state that no hook ended, as its status says."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

import qoqpit.plugin_api as api


async def went_quiet(
    plugin: Any, pid: int | None, read: Callable[[api.Place, str], Awaitable[bytes]]
) -> bool:
    """Whether `plugin`'s Claude Code, process `pid`, works by the hooks but is idle by its
    status file, the hooks having said nothing for the quiet time."""
    if plugin.base != ("working", None) or pid is None or plugin.transcript is None:
        return False
    if (datetime.now(UTC) - plugin.reported).total_seconds() < plugin.timing.quiet:
        return False
    status = PurePosixPath(plugin.transcript).parents[2] / "sessions" / f"{pid}.json"
    data = await read(plugin.place, str(status))
    try:
        found = json.loads(data)
    except ValueError:
        return False
    return isinstance(found, dict) and found.get("status") == "idle"
