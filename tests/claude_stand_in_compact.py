"""The stand-in's `/compact`, written as Claude Code 2.1.339 writes it: the command, its
`PreCompact` hook, the boundary with the tokens before and after, the summary that now begins
the conversation and the line it shows, then its status line; before any reply, the error it
gives instead. And `compact by yourself`, which it answers after compacting by itself, as
Claude Code does when a message would fill the context: the hook with the trigger `auto`, a
two seconds and a half of compacting, then the same boundary with how long it took."""

import json
import runpy
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

STATUS = runpy.run_path(str(Path(__file__).with_name("claude_stand_in_status.py")))

BEFORE, LEFT = 60, 12
"""The tokens of the stand-in's reply, and those its summary holds."""
COMPACTING = 2.5
"""Seconds the stand-in compacts by itself."""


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
    stand_in.hook("PreCompact", trigger="manual", custom_instructions="")
    boundary(stand_in, {"trigger": "manual", "preTokens": BEFORE, "postTokens": LEFT})
    show("Compacted (ctrl+o to see full summary)")
    STATUS["run"](stand_in, None)


def boundary(stand_in: Any, sizes: dict[str, object]) -> None:
    stand_in.entry(
        "system",
        subtype="compact_boundary",
        content="Conversation compacted",
        compactMetadata=sizes,
        level="info",
    )
    summary = "This session is being continued from a previous conversation."
    stand_in.entry("user", message={"role": "user", "content": summary}, isCompactSummary=True)
    stand_in.hook("SessionStart", source="compact")


def by_itself(stand_in: Any, text: str, show: Callable[..., None]) -> None:
    stand_in.hook("UserPromptSubmit", prompt=text)
    stand_in.state("busy")
    stand_in.entry("user", message={"role": "user", "content": text})
    stand_in.hook("PreCompact", trigger="auto", custom_instructions="")
    began = time.monotonic()
    time.sleep(COMPACTING)
    took = round((time.monotonic() - began) * 1000)
    sizes = {"trigger": "auto", "preTokens": BEFORE, "postTokens": LEFT, "durationMs": took}
    boundary(stand_in, sizes)
    words = f"Echo: {text}"
    message = {"id": "msg_compacted", "model": stand_in.replies_as, "role": "assistant"}
    usage = {"input_tokens": LEFT, "output_tokens": 5}
    content = [{"type": "text", "text": words}]
    stand_in.entry("assistant", message=message | {"content": content, "usage": usage})
    show(words)
    stand_in.hook("Stop", last_assistant_message=words, stop_hook_active=False)
    stand_in.state("idle")
