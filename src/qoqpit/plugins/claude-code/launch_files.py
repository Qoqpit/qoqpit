"""Files prepared and read for a Claude Code launch."""

import json
import shlex
from contextlib import suppress
from pathlib import Path
from typing import Any

from qoqpit.plugin_api import Place

HOOK, SETTINGS, STATE = "hook.py", "settings.json", "state.jsonl"
HOOK_SOURCE = (Path(__file__).parent / HOOK).read_bytes()
HOOKED = "SessionStart UserPromptSubmit PreToolUse PermissionRequest Stop StopFailure SessionEnd"


def settings(folder: str, reference: str | None) -> bytes:
    command = f"python3 -I {shlex.quote(f'{folder}/{HOOK}')}"
    hook = [{"hooks": [{"type": "command", "command": command}]}]
    written: dict[str, Any] = {"hooks": dict.fromkeys(HOOKED.split(), hook)}
    if reference is not None:
        written["permissions"] = {"allow": [f"Read(/{reference}/**)"]}
    return json.dumps(written, indent=2).encode()


async def read(place: Place, path: str) -> bytes:
    with suppress(FileNotFoundError):
        return await place.read_file(path)
    return b""
