"""One question to Claude Code's smallest model, asked in print mode under the account's
own login: the model named `haiku`, no tool, MCP server, skill, command, hook, memory or
CLAUDE.md file, and no session kept. The answer is the `result` of Claude Code's JSON
output, its tokens those of `usage`, its model the one `modelUsage` names and its cost
`total_cost_usd`.
"""

import json
from pathlib import Path

from qoqpit.plugin_api import OneShot, OneShotAnswer, Usage

ASKER = Path(__file__).with_name("one_shot_asker.py").read_text(encoding="utf-8")
UNREADABLE = "Claude Code's answer could not be read"


def count(usage: dict[str, object], key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) else 0


def answered(output: bytes) -> OneShotAnswer:
    try:
        result = json.loads(output)
    except ValueError:
        raise ValueError(UNREADABLE) from None
    match result:
        case {"result": str(text)}:
            pass
        case _:
            raise ValueError(UNREADABLE)
    if result.get("is_error") or result.get("subtype") != "success":
        raise ValueError(f"Claude Code refused to answer: {' '.join(text.split())[:200]}")
    models = result.get("modelUsage")
    usage = result.get("usage")
    cost = result.get("total_cost_usd")
    cost = float(cost) if isinstance(cost, int | float) else None
    if not isinstance(models, dict) or not models or not isinstance(usage, dict):
        return OneShotAnswer(text, cost=cost)
    tokens = Usage(
        str(result.get("session_id") or "one-shot"),
        str(next(iter(models))),
        fresh_input=count(usage, "input_tokens"),
        cache_write=count(usage, "cache_creation_input_tokens"),
        cache_read=count(usage, "cache_read_input_tokens"),
        output=count(usage, "output_tokens"),
    )
    return OneShotAnswer(text, tokens, cost)


ONE_SHOT = OneShot(("python3", "-I", "-c", ASKER), answered)
