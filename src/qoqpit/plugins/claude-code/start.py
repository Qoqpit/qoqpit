"""How a Claude Code session starts with its model, reasoning effort, permission mode (bypass
permissions unless another is picked) and auto-compact window: `--model`, `--effort`,
`--permission-mode` and `--autocompact`, which apply to that session only. `/model`, `/effort`
and `/autocompact` typed with a value would save a default, so they are never used at the
start. A session whose window nobody names starts at 400k, as the Ona cockpit's Claude Code
sessions do."""

import runpy
from pathlib import Path

from qoqpit.plugin_api import PermissionMode, Start, StartChoices

CHOICES = runpy.run_path(str(Path(__file__).with_name("choices.py")))
EFFORTS: tuple[str, ...] = CHOICES["EFFORTS"]
COMPACT: tuple[str, ...] = CHOICES["COMPACT"]
MODES = (
    PermissionMode("manual", "Manual", "Asks before each action that needs permission."),
    PermissionMode("acceptEdits", "Accept edits", "Edits files without asking; asks for the rest."),
    PermissionMode("plan", "Plan", "Reads and plans; changes nothing until you approve a plan."),
    PermissionMode("dontAsk", "Don't ask", "Never asks; refuses what is not allowed."),
    PermissionMode(
        "auto",
        "Auto",
        "Acts without asking you; a safety check stops risky actions.",
        unattended=True,
    ),
    PermissionMode(
        "bypassPermissions",
        "Bypass permissions",
        "Acts without asking you, with no permission checks.",
        unattended=True,
    ),
)
"""Claude Code asks at the start whether to accept `bypassPermissions`; the plugin accepts it
for the session that was started in it (`bypass.py`)."""


def tokens(size: str) -> str:
    """An auto-compact size as `--autocompact` takes it: `auto`, or a number of tokens."""
    if size == "auto":
        return size
    return str(int(size[:-1]) * (1_000_000 if size.endswith("m") else 1_000))


def options(start: Start) -> list[str]:
    words = []
    if start.model is not None:
        words += ["--model", start.model]
    if start.effort is not None:
        words += ["--effort", start.effort]
    if start.permission_mode is not None:
        words += ["--permission-mode", start.permission_mode]
    if start.compact is not None:
        words += ["--autocompact", tokens(start.compact)]
    return words


START = StartChoices(
    "claude",
    options,
    EFFORTS,
    MODES,
    COMPACT,
    permission_default="bypassPermissions",
    compact_default="400k",
)
