"""The stand-in's status line, run as Claude Code 2.1.339 runs it: at the start, after each
reply and after `/compact`, with the session's state as JSON on its input, its output drawn
under the input box and kept in `$HOME/status-line.txt`. From 2.1.336 on `used_percentage` is
the tokens' share of the auto-compact window (`--autocompact`, the model's `modelSettings`, or
on auto `$HOME/.fixture-auto-window`, else 400k), before that of the model's whole window; it
is null before the first reply and after `/compact`. `$HOME/.fixture-claude-version` names
another version."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

WINDOW, AUTO, SHARE_OF_COMPACTION = 1_000_000, 400_000, (2, 1, 336)
VERSION, AUTO_WINDOW, PRINTED = ".fixture-claude-version", ".fixture-auto-window", "status-line.txt"


def option(name: str) -> str | None:
    arguments = sys.argv[1:]
    return arguments[arguments.index(name) + 1] if name in arguments else None


def compacts_at(model: str) -> int:
    given = option("--autocompact")
    if given is not None and given != "auto":
        return int(given)
    settings = Path.home() / ".claude" / "settings.json"
    kept = json.loads(settings.read_text()) if settings.exists() else {}
    by_model = kept.get("modelSettings", {}).get(model.removesuffix("[1m]"), {})
    if "autoCompactWindow" in by_model:
        return int(by_model["autoCompactWindow"])
    auto = Path.home() / AUTO_WINDOW
    return int(auto.read_text()) if auto.exists() else AUTO


def run(stand_in: Any, tokens: int | None) -> None:
    named = Path.home() / VERSION
    version = named.read_text().strip() if named.exists() else "2.1.339"
    newer = tuple(int(part) for part in version.split(".")) >= SHARE_OF_COMPACTION
    share = tokens * 100 // (compacts_at(stand_in.model) if newer else WINDOW) if tokens else None
    folder = stand_in.folder
    state = {
        "session_id": stand_in.conversation,
        "transcript_path": str(stand_in.transcript),
        "cwd": folder,
        "workspace": {"current_dir": folder, "project_dir": folder, "added_dirs": []},
        "model": {"id": stand_in.model, "display_name": stand_in.model},
        "version": version,
        "context_window": {
            "total_input_tokens": tokens or 0,
            "total_output_tokens": 0,
            "context_window_size": WINDOW,
            "used_percentage": share,
            "remaining_percentage": None if share is None else 100 - share,
            "current_usage": None,
        },
    }
    settings = option("--settings")
    line = json.loads(Path(settings).read_text()).get("statusLine") if settings else None
    if not isinstance(line, dict):
        return
    ran = subprocess.run(  # noqa: S602 - a status line is a shell line, as Claude Code runs it
        line["command"],
        shell=True,
        input=json.dumps(state).encode(),
        capture_output=True,
        check=False,
    )
    printed = ran.stdout.decode(errors="replace").splitlines()
    (Path.home() / PRINTED).write_text("".join(f"{row}\n" for row in printed))
    if printed:
        sys.stdout.write("".join(f"\r\n\x1b[2K{row}" for row in printed) + "\r\n")
        sys.stdout.flush()
