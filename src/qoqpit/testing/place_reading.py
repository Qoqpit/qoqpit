"""What the place contract suite and tests of real places read from a terminal and a file:
Polish letters, the time a reading waits, and the readings themselves."""

import asyncio
from collections.abc import AsyncIterator

from qoqpit.kernel.places import Attachment, TerminalInfo

POLISH = "Zażółć gęślą jaźń, ŻÓŁW 🙂"
STOPPED_WITHIN = 3
"""Seconds in which a command past its time limit is stopped."""
WAIT = 5.0


async def read_until(attachment: Attachment, wanted: str, seen: bytes = b"") -> bytes:
    """Read until the output, decoded, holds `wanted`; return all that was read."""
    async with asyncio.timeout(WAIT):
        while wanted not in seen.decode("utf-8", "replace"):
            chunk = await attachment.read()
            if not chunk:
                raise AssertionError(f"the terminal ended before showing {wanted!r}")
            seen += chunk
    return seen


def shape(terminal: TerminalInfo) -> tuple[str, bool, int, int]:
    return terminal.name, terminal.alive, terminal.width, terminal.height


async def next_line(lines: AsyncIterator[bytes], within: float = 1.0) -> bytes:
    async with asyncio.timeout(within):
        return await anext(lines)
