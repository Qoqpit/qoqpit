"""Read the fields a Codex rollout writes for the conversation and its tools."""

import json
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qoqpit.plugin_api import FileBoundary, Place, Usage

FIND = Path(__file__).with_name("find.py").read_text()
TOOLS = {"function_call": "arguments", "custom_tool_call": "input", "local_shell_call": "action"}


async def input_source(
    place: Place, pid: int | None, resume: str | None, limit: float
) -> tuple[FileBoundary, bool, int] | None:
    if pid is None:
        return None
    args = [str(pid), "--input-source", *([resume] if resume is not None else [])]
    found = await place.run(["python3", "-I", "-c", FIND, *args], limit)
    if found.exit_code == 0 and not found.timed_out:
        with suppress(ValueError, TypeError):
            source = json.loads(found.stdout)
            if source is None:
                return FileBoundary(None), False, 0
            path, device, inode, size, opened, earlier = source
            return FileBoundary(path, (device, inode), size), bool(opened), int(earlier)
    return None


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


def usage_of(payload: dict[str, Any], at: datetime, effort: str | None = None) -> Usage | None:
    reply, model, usage = payload.get("response_id"), payload.get("model"), payload.get("usage")
    if not (isinstance(reply, str) and isinstance(model, str) and isinstance(usage, dict)):
        return None
    names = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
    given, cached, written, output = (
        value if isinstance(value := usage.get(name), int) else 0 for name in names
    )
    fresh = max(0, given - cached - written)
    return Usage(reply, model, fresh, written, cached, output, at, effort=effort)


class Replies:
    """The usage of each reply, with the reasoning effort of the turn it was written in:
    each turn's `turn_context` names its effort, and each record names its turn."""

    def __init__(self) -> None:
        self.usage: dict[str, Usage] = {}
        self.efforts: dict[str, str] = {}

    def take(self, kind: object, payload: dict[str, Any], at: datetime) -> str | None:
        """The reply a `token_usage_record` counts, once kept."""
        turn, effort = payload.get("turn_id"), payload.get("effort")
        if kind == "turn_context" and isinstance(turn, str) and isinstance(effort, str) and effort:
            self.efforts[turn] = effort
        elif kind == "token_usage_record":
            known = self.efforts.get(turn) if isinstance(turn, str) else None
            if (usage := usage_of(payload, at, known)) is not None:
                self.usage[usage.reply] = usage
                return usage.reply
        return None
