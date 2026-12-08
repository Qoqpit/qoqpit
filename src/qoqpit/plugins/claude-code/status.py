"""Claude Code's status line command for one launch of the claude-code plugin.

Claude Code runs it at the start, after each reply and after `/compact`, with the session's
state as JSON on its input. It keeps the context figures and Claude Code's version in
`status.json` beside itself, then runs the person's own status line command, the first one
their local, project or user settings name, with the same input, and prints what it prints,
so that their line looks as before; without one it prints nothing. It always exits 0.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

KEPT = ("total_input_tokens", "context_window_size", "used_percentage")
LONGEST = 10.0
"""Seconds the person's command may take."""


def keep(state: dict[str, Any]) -> None:
    window = state.get("context_window")
    figures = {key: window.get(key) for key in KEPT} if isinstance(window, dict) else {}
    kept = {"at": time.time(), "session": state.get("session_id"), "version": state.get("version")}
    folder = Path(__file__).parent
    written = folder / f"status.{os.getpid()}.json"
    written.write_text(json.dumps(kept | {"context": figures}), encoding="utf-8")
    written.replace(folder / "status.json")


def own_command(state: dict[str, Any]) -> str | None:
    """The person's status line command: their local, project and user settings, in that order."""
    workspace = state.get("workspace")
    project = workspace.get("project_dir") if isinstance(workspace, dict) else None
    project = project or state.get("cwd") or Path.cwd()
    config = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    scopes = [Path(project, ".claude", name) for name in ("settings.local.json", "settings.json")]
    for path in [*scopes, Path(config, "settings.json")]:
        with suppress(OSError, ValueError, AttributeError):
            line = json.loads(path.read_text(encoding="utf-8")).get("statusLine")
            if isinstance(line, dict) and line.get("type", "command") == "command":
                command = line.get("command")
                return command if isinstance(command, str) and command.strip() else None
    return None


def main() -> None:
    given = sys.stdin.buffer.read()
    state: dict[str, Any] = {}
    with suppress(ValueError, OSError, AttributeError, TypeError):
        read = json.loads(given)
        state = read if isinstance(read, dict) else {}
        keep(state)
    with suppress(OSError, ValueError, subprocess.SubprocessError):
        command = own_command(state)
        if command is not None:
            shell = shutil.which("bash") or "/bin/sh"
            ran = subprocess.run(  # noqa: S603 - the person's own command, as Claude Code runs it
                [shell, "-c", command],
                input=given,
                capture_output=True,
                timeout=LONGEST,
                check=False,
            )
            sys.stdout.buffer.write(ran.stdout)
            sys.stdout.flush()


if __name__ == "__main__":
    with suppress(Exception):
        main()
    sys.exit(0)
