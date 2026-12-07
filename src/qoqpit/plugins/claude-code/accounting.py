"""Keep the best usage figures for each Claude Code message, wherever it was logged."""

import json
import runpy
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qoqpit.plugin_api import Place, Usage

SOURCE = Path(__file__).with_name("usage_source.py")
READ_SUBAGENTS = SOURCE.read_text()
EARLIEST = datetime.min.replace(tzinfo=UTC)
type Figures = tuple[str, str, int, int, int, int, int]
figures: Callable[[dict[str, Any]], Figures | None] = runpy.run_path(str(SOURCE))["figures"]


def remember(replies: dict[str, Usage], new: Usage) -> None:
    previous = replies.get(new.reply)
    if previous is not None:
        # A streamed reply (or a copy in another transcript) can carry earlier counts.
        reply = previous if new.is_subagent and not previous.is_subagent else new
        new = replace(
            reply,
            at=max((at for at in (previous.at, new.at) if at is not None), default=None),
            fresh_input=max(previous.fresh_input, new.fresh_input),
            cache_write=max(previous.cache_write, new.cache_write),
            cache_write_1h=max(previous.cache_write_1h, new.cache_write_1h),
            cache_read=max(previous.cache_read, new.cache_read),
            output=max(previous.output, new.output),
        )
    replies[new.reply] = new


def usage(
    used: Figures, at: datetime | None, *, is_subagent: bool, effort: str | None = None
) -> Usage:
    reply, model, fresh, written, cached, output, one_hour = used
    return Usage(
        reply,
        model,
        fresh,
        written,
        cached,
        output,
        at,
        cache_write_1h=one_hour,
        is_subagent=is_subagent,
        effort=effort,
    )


def written_at(at: str | None) -> datetime | None:
    if at is not None:
        with suppress(ValueError):
            instant = datetime.fromisoformat(at)
            return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant
    return None


def main_reply(replies: dict[str, Usage], entry: dict[str, Any], at: datetime) -> None:
    """Count an assistant entry, with the reasoning effort Claude Code records beside it."""
    message, effort = entry.get("message"), entry.get("effort")
    if isinstance(message, dict) and (used := figures(message)) is not None:
        effort = effort if isinstance(effort, str) and effort else None
        remember(replies, usage(used, at, is_subagent=False, effort=effort))


def collector(
    place: Place, replies: dict[str, Usage]
) -> Callable[[set[str]], Awaitable[list[Usage]]]:
    positions: dict[str, list[int]] = {}

    async def collect(transcripts: set[str]) -> list[Usage]:
        nonlocal positions
        if transcripts:
            result = await place.run(
                [
                    "python3",
                    "-I",
                    "-c",
                    READ_SUBAGENTS,
                    json.dumps(positions),
                    *sorted(transcripts),
                ],
                5,
            )
            if result.exit_code == 0:
                positions, rows = json.loads(result.stdout)
                for at, used in rows:
                    remember(replies, usage(used, written_at(at), is_subagent=True))
        return sorted(replies.values(), key=lambda reply: reply.at or EARLIEST)

    return collect
