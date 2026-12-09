"""Files prepared and read for a Claude Code launch: its settings, with the hooks that record
its state and the start of a compaction, and the status line command that records its context
figures (`status.py`)."""

import json
import shlex
from contextlib import suppress
from inspect import getfile
from pathlib import Path
from typing import Any

from qoqpit.plugin_api import Place, asks

HOOK, STATUS, SETTINGS, STATE = "hook.py", "status.py", "settings.json", "state.jsonl"
STATUS_FILE = "status.json"
HOOK_SOURCES = {
    HOOK: Path(__file__).with_name(HOOK).read_bytes(),
    STATUS: Path(__file__).with_name(STATUS).read_bytes(),
    "agent_text.py": Path(getfile(asks)).read_bytes(),
}
HOOKED = (
    "SessionStart UserPromptSubmit PreToolUse PermissionRequest PreCompact"
    " Stop StopFailure SessionEnd"
)


def settings(folder: str, reference: str | None) -> bytes:
    command = f"python3 -I {shlex.quote(f'{folder}/{HOOK}')}"
    hook = [{"hooks": [{"type": "command", "command": command}]}]
    status = f"python3 -I {shlex.quote(f'{folder}/{STATUS}')}"
    written: dict[str, Any] = {
        "hooks": dict.fromkeys(HOOKED.split(), hook),
        "statusLine": {"type": "command", "command": status},
    }
    if reference is not None:
        written["permissions"] = {"allow": [f"Read(/{reference}/**)"]}
    return json.dumps(written, indent=2).encode()


async def reference_of(place: Place, kind_folder: str | None) -> str | None:
    """The kind's folder of reference material, when it has one on `place`."""
    reference = None if kind_folder is None else f"{kind_folder}/reference"
    if reference is not None and (await place.run(["test", "-d", reference], 10)).exit_code:
        return None
    return reference


async def read(place: Place, path: str) -> bytes:
    with suppress(FileNotFoundError):
        return await place.read_file(path)
    return b""
