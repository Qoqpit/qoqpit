"""One question to Codex's smallest model, asked by `codex exec` under the account's own login
(`one_shot_asker.py`): of the models Codex lists, the first whose name marks a small one, else
the first, at its lowest reasoning effort, in a read-only sandbox without the shell tool, web
search, hooks, rules, the person's `config.toml` or AGENTS.md files, and with no session kept
(`--ephemeral`). The answer is the last agent message of Codex's JSON events, its tokens those
of `turn.completed`, whose input includes the cached part; Codex reports no cost.
"""

import json
import re
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from typing import Any

from qoqpit.plugin_api import Model, OneShot, OneShotAnswer, Usage

ASKER = Path(__file__).with_name("one_shot_asker.py").read_text(encoding="utf-8")
SMALL = frozenset({"nano", "mini", "luna", "lite", "flash", "small"})
"""The words of a model's id that mark it as one of Codex's small models."""
UNREADABLE = "Codex's answer could not be read"


def smallest(models: Sequence[Model]) -> Model | None:
    """The first model whose id marks it small, else the first; None without any."""
    small = (model for model in models if SMALL & set(re.split(r"[^a-z0-9]+", model.id.lower())))
    return next(small, models[0] if models else None)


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


Turn = tuple[str | None, str | None, dict[str, Any] | None, str]


def turn(output: bytes) -> Turn:
    """The last agent message, the last error, the tokens and the thread of Codex's events."""
    text: str | None = None
    failure: str | None = None
    usage: dict[str, Any] | None = None
    thread = "one-shot"
    for event in events(output):
        item, error = event.get("item"), event.get("error")
        match event.get("type"):
            case "thread.started" if isinstance(event.get("thread_id"), str):
                thread = event["thread_id"]
            case "item.completed" if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text") if isinstance(item.get("text"), str) else text
            case "turn.completed" if isinstance(event.get("usage"), dict):
                usage = event["usage"]
            case "turn.failed" if isinstance(error, dict) and isinstance(error.get("message"), str):
                failure = error["message"]
            case "error" if isinstance(event.get("message"), str):
                failure = event["message"]
    return text, failure, usage, thread


def answered(model: str | None, output: bytes) -> OneShotAnswer:
    text, failure, usage, thread = turn(output)
    if text is None:
        if failure:
            raise ValueError(f"Codex could not answer: {' '.join(failure.split())[:200]}")
        raise ValueError(UNREADABLE)
    if model is None or usage is None:
        return OneShotAnswer(text)
    given, cached, written = (
        count(usage, key)
        for key in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens")
    )
    fresh = max(0, given - cached - written)
    return OneShotAnswer(
        text, Usage(thread, model, fresh, written, cached, count(usage, "output_tokens"))
    )


def one_shot(models: Sequence[Model]) -> OneShot:
    """How Codex's smallest model of `models` is asked, or Codex's own model without any."""
    model = smallest(models)
    effort = model.efforts[0] if model is not None and model.efforts else ""
    command = ("python3", "-I", "-c", ASKER, model.id if model else "", effort)
    return OneShot(command, partial(answered, model.id if model else None))
