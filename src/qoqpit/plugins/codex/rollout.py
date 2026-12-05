"""Read the fields a Codex rollout writes for the conversation and its tools."""

import json
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

TOOLS = {"function_call": "arguments", "custom_tool_call": "input", "local_shell_call": "action"}


def parse(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return value if isinstance(value := json.loads(line), dict) else {}
    return {}


def moment(value: object) -> datetime:
    with suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(value))
    return datetime.now(UTC)


def words(content: object) -> str:
    parts = content if isinstance(content, list) else []
    texts = [p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
    return "\n".join(texts)


def asks(last: object) -> bool:
    """Whether the agent's last words are a question to the person."""
    return isinstance(last, str) and last.rstrip().rstrip("*_`)\"'»").endswith("?")


def tool_input(kind: str, payload: dict[str, Any]) -> str:
    value = payload.get(TOOLS[kind])
    if isinstance(value, str):
        with suppress(ValueError):
            json.loads(value)
            return value
        return json.dumps({"input": value}, ensure_ascii=False)
    return json.dumps(value if isinstance(value, dict) else {}, ensure_ascii=False)


def output_of(output: object) -> str:
    output = output.get("content") if isinstance(output, dict) else output
    return output if isinstance(output, str) else words(output)
