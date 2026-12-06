"""Read Claude Code subagent usage on the place without returning transcript text."""

import json
import os
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple


class Figures(NamedTuple):
    reply: str
    model: str
    fresh: int
    written: int
    cached: int
    output: int
    one_hour: int


def count(values: dict[str, Any], key: str) -> int:
    value = values.get(key)
    return max(0, value) if isinstance(value, int) else 0


def figures(message: dict[str, Any]) -> Figures | None:
    reply, model, usage = message.get("id"), message.get("model"), message.get("usage")
    if not isinstance(reply, str) or not isinstance(model, str) or model == "<synthetic>":
        return None
    if not isinstance(usage, dict):
        return None
    ttl = usage.get("cache_creation")
    split = ttl if isinstance(ttl, dict) else {}
    one_hour = count(split, "ephemeral_1h_input_tokens")
    written = max(
        count(usage, "cache_creation_input_tokens"),
        one_hour + count(split, "ephemeral_5m_input_tokens"),
    )
    return Figures(
        reply,
        model,
        count(usage, "input_tokens"),
        written,
        count(usage, "cache_read_input_tokens"),
        count(usage, "output_tokens"),
        one_hour,
    )


def row(raw: bytes) -> tuple[str | None, Figures] | None:
    with suppress(ValueError):
        entry = json.loads(raw)
        if isinstance(entry, dict) and entry.get("type") == "assistant":
            message, at = entry.get("message"), entry.get("timestamp")
            if isinstance(message, dict) and (used := figures(message)) is not None:
                return at if isinstance(at, str) else None, used
    return None


def read_new(path: Path, previous: list[int], rows: list[tuple[str | None, Figures]]) -> list[int]:
    with path.open("rb") as file:
        info = os.fstat(file.fileno())
        identity = [info.st_dev, info.st_ino]
        offset = previous[2] if previous[:2] == identity and previous[2] <= info.st_size else 0
        file.seek(offset)
        for line in file:
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            if (used := row(line)) is not None:
                rows.append(used)
    return [*identity, offset]


def read_subagents(
    transcripts: list[str], previous: dict[str, list[int]]
) -> tuple[dict[str, list[int]], list[tuple[str | None, Figures]]]:
    positions: dict[str, list[int]] = {}
    rows: list[tuple[str | None, Figures]] = []
    for transcript in map(Path, transcripts):
        session = transcript.with_suffix("")
        folder = session / "subagents"
        if session.is_symlink() or folder.is_symlink():
            continue
        for path in sorted(folder.glob("*.jsonl")):
            with suppress(OSError):
                if not path.is_symlink() and path.is_file():
                    key = str(path)
                    positions[key] = read_new(path, previous.get(key, []), rows)
    return positions, rows


if __name__ == "__main__":
    json.dump(read_subagents(sys.argv[2:], json.loads(sys.argv[1])), sys.stdout)
