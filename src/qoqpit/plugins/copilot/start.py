"""How a Copilot session starts with its model, reasoning effort and permission mode:
`--model`, `--reasoning-effort` and `--allow-all-tools` or `--allow-all`, the last unless
another mode is picked, which apply to that session only; Copilot's own configuration is
left as it is."""

import runpy
from pathlib import Path

from qoqpit.plugin_api import PermissionMode, Start, StartChoices

EFFORTS = tuple(runpy.run_path(str(Path(__file__).with_name("choices.py")))["EFFORTS"])
MODES = (
    PermissionMode("ask", "Ask", "Asks before each tool, path or URL it needs."),
    PermissionMode(
        "allow-tools", "Allow all tools", "Runs any tool without asking you.", unattended=True
    ),
    PermissionMode(
        "allow-all", "Allow all", "Runs any tool, path or URL without asking you.", unattended=True
    ),
)
WORDS = {"ask": (), "allow-tools": ("--allow-all-tools",), "allow-all": ("--allow-all",)}


def options(start: Start) -> list[str]:
    words = []
    if start.model is not None:
        words += ["--model", start.model]
    if start.effort is not None:
        words += ["--reasoning-effort", start.effort]
    if start.permission_mode is not None:
        words += WORDS[start.permission_mode]
    return words


START = StartChoices("copilot", options, EFFORTS, MODES, permission_default="allow-all")
