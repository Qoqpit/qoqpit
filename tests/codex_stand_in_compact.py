"""The stand-in's token counts, which name the window, and its `/compact`, written as Codex
0.174 writes it: the turn, the `compacted` record and the count that follows it, which has no
request, only what the compaction left."""

from typing import Any
from uuid import uuid4

WINDOW, LEFT = 475_000, 14
"""The window Codex names with each count, and the tokens the stand-in's summary holds."""


def counted(usage: dict[str, int]) -> dict[str, object]:
    """A count's `info`, with the window Codex names in it."""
    return {"last_token_usage": usage, "model_context_window": WINDOW}


def count(stand_in: Any, usage: dict[str, int]) -> None:
    """A reply's count, which Codex logs twice."""
    for _ in range(2):
        stand_in.event("token_count", info=counted(usage))


def compact(stand_in: Any) -> None:
    stand_in.turn = str(uuid4())
    stand_in.event("task_started", turn_id=stand_in.turn)
    summary = "Summary of the conversation so far."
    stand_in.write("compacted", {"message": summary})
    left = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "total_tokens": LEFT}
    stand_in.event("token_count", info=counted(left))
    stand_in.event("task_complete", last_agent_message=None)
    stand_in.composer("• Context compacted")
