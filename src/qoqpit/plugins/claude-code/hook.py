"""Claude Code's hook for one launch of the claude-code plugin.

Claude Code runs it on each event the launch's settings name, with the event as JSON on
its input. It appends the state the event reports, with the time and the event's
conversation and transcript, as one JSON line to `state.jsonl` beside itself, and prints
nothing, since Claude Code gives the agent what some hooks print.
"""

import json
import runpy
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ASKING = frozenset({"AskUserQuestion"})
"""Tools that ask the person a question in the terminal."""
GOING_ON = frozenset({"clear", "resume"})
"""Why a conversation ends while the program goes on with another (`/clear`, `/resume`)."""
TOLD = ("trigger", "source")
"""What a compaction began by (`PreCompact`) and why the program started (`SessionStart`)."""


def reported(event: dict[str, Any], asks: Callable[[object], bool]) -> list[str | None] | None:
    """The state an event reports, as its activity and what it waits for, if any."""
    asking = event.get("tool_name") in ASKING
    question: list[str | None] = ["waiting", "question"]
    states: dict[str, list[str | None] | None] = {
        "SessionStart": None if event.get("source") == "compact" else ["idle", None],
        "UserPromptSubmit": ["working", None],
        "PreToolUse": question if asking else ["working", None],
        "PermissionRequest": question if asking else ["waiting", "permission"],
        "Stop": question if asks(event.get("last_assistant_message")) else ["idle", None],
        "StopFailure": ["idle", None],
        "SessionEnd": None if event.get("reason") in GOING_ON else ["ended", None],
    }
    return states.get(event.get("hook_event_name", ""))


def line(event: dict[str, Any], asks: Callable[[object], bool]) -> dict[str, Any]:
    """What the plugin reads of an event: its state, and what began a compaction or a start."""
    return {
        "at": time.time(),
        "event": event.get("hook_event_name"),
        "conversation": event.get("session_id"),
        "transcript": event.get("transcript_path"),
        "state": reported(event, asks),
        **{key: event[key] for key in TOLD if isinstance(event.get(key), str)},
    }


def main() -> None:
    try:
        asks = runpy.run_path(str(Path(__file__).with_name("agent_text.py")))["asks"]
        event = json.load(sys.stdin)
        with (Path(__file__).parent / "state.jsonl").open("a", encoding="utf-8") as state:
            state.write(json.dumps(line(event, asks)) + "\n")
    except (ValueError, AttributeError, OSError):
        return


if __name__ == "__main__":
    main()
