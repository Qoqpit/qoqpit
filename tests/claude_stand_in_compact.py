"""The stand-in's `/compact`, written as Claude Code 2.1.339 writes it: the command, the
boundary with the tokens before and after, the summary that now begins the conversation and
the line it shows, then its status line; before any reply, the error it gives instead."""

import json
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any

STATUS = runpy.run_path(str(Path(__file__).with_name("claude_stand_in_status.py")))

BEFORE, LEFT = 60, 12
"""The tokens of the stand-in's reply, and those its summary holds."""


def replied(stand_in: Any) -> bool:
    if not stand_in.transcript.exists():
        return False
    lines = stand_in.transcript.read_text().splitlines()
    return any(json.loads(line).get("type") == "assistant" for line in lines)


def compact(stand_in: Any, show: Callable[..., None]) -> None:
    given = "<command-name>/compact</command-name>\n<command-args></command-args>"
    stand_in.entry("user", message={"role": "user", "content": given})
    if not replied(stand_in):
        error = "<local-command-stderr>Error: No messages to compact</local-command-stderr>"
        stand_in.entry("user", message={"role": "user", "content": error})
        show("Error: No messages to compact")
        return
    sizes = {"trigger": "manual", "preTokens": BEFORE, "postTokens": LEFT}
    stand_in.entry(
        "system",
        subtype="compact_boundary",
        content="Conversation compacted",
        compactMetadata=sizes,
        level="info",
    )
    summary = "This session is being continued from a previous conversation."
    stand_in.entry("user", message={"role": "user", "content": summary}, isCompactSummary=True)
    show("Compacted (ctrl+o to see full summary)")
    STATUS["run"](stand_in, None)
