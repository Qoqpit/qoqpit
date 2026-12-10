"""One question to Copilot's smallest model, asked in its prompt mode under the account's own
login (`one_shot_asker.py`): the listed model whose tokens cost least by Copilot's own prices,
at its lowest reasoning effort, with no tool and no process it may start, without custom
instructions, built-in MCP servers, the question form, synced history or an update, in a
conversation of its own that the asker removes afterwards. The answer is the last message of
the main agent in Copilot's JSON events, its tokens those of the conversation's
`session.usage_record`, whose input includes the cache; Copilot reports AI credits, not a cost
in dollars.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from qoqpit.plugin_api import Model, OneShot, OneShotAnswer, Usage

ASKER = Path(__file__).with_name("one_shot_asker.py").read_text(encoding="utf-8")
UNREADABLE = "GitHub Copilot's answer could not be read"


def events(output: bytes) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            found.append(event)
    return found


def count(usage: dict[str, Any], key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) else 0


def usage_of(id: object, tokens: dict[str, Any]) -> Usage | None:
    model = tokens.get("model")
    if not isinstance(model, str) or not model:
        return None
    given, read, written, output = (
        count(tokens, key)
        for key in ("inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens")
    )
    fresh = max(0, given - read - written)
    return Usage(str(id or "one-shot"), model, fresh, written, read, output)


def answered(output: bytes) -> OneShotAnswer:
    text: str | None = None
    failure: str | None = None
    usage: Usage | None = None
    for event in events(output):
        data = event.get("data")
        if not isinstance(data, dict) or event.get("agentId") or data.get("parentToolCallId"):
            continue
        match event.get("type"):
            case "assistant.message" if isinstance(data.get("content"), str):
                text = data["content"] or text
            case "session.error" if isinstance(data.get("message"), str):
                failure = data["message"]
            case "session.usage_record" if isinstance(data.get("usage"), dict):
                usage = usage_of(event.get("id"), data["usage"]) or usage
    if text is None:
        if failure:
            raise ValueError(f"GitHub Copilot could not answer: {' '.join(failure.split())[:200]}")
        raise ValueError(UNREADABLE)
    return OneShotAnswer(text, usage)


def one_shot(models: Sequence[Model], smallest: str | None) -> OneShot:
    """How Copilot's model `smallest` of `models` is asked, or Copilot's own model without it."""
    model = next((model for model in models if model.id == smallest), None)
    effort = model.efforts[0] if model is not None and model.efforts else ""
    return OneShot(("python3", "-I", "-c", ASKER, model.id if model else "", effort), answered)
