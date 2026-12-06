"""Bounded observations of a harness in the contract and harness tests."""

from collections.abc import AsyncIterator

import anyio
import pytest

from qoqpit.kernel.harnesses import (
    Activity,
    AgentState,
    ConversationEvent,
    Delivery,
    HarnessSession,
    TerminalInputSession,
    WaitingFor,
)
from qoqpit.kernel.input_confirmation import WaitingInput

TIMEOUT = 5
"""Seconds a harness has to deliver what its source produced."""


async def take(events: AsyncIterator[ConversationEvent], count: int) -> list[ConversationEvent]:
    with anyio.fail_after(TIMEOUT):
        return [await anext(events) for _ in range(count)]


async def offer(session: HarnessSession, text: str) -> Delivery | None:
    if isinstance(session, TerminalInputSession):
        return await session.try_input(WaitingInput(text))
    return await session.send(text)


async def until_text(
    events: AsyncIterator[ConversationEvent], text: str
) -> list[ConversationEvent]:
    """Every event up to and including the first with `text`."""
    taken = []
    with anyio.fail_after(TIMEOUT):
        async for event in events:
            taken.append(event)
            if event.text == text:
                return taken
    pytest.fail(f"the events ended before {text!r}")


async def until(
    session: HarnessSession, activity: Activity, waiting_for: WaitingFor | None = None
) -> AgentState:
    with anyio.fail_after(TIMEOUT):
        async for state in session.states():
            if (state.activity, state.waiting_for) == (activity, waiting_for):
                return state
    pytest.fail(f"the states ended before {activity}")


async def to_the_end[T](items: AsyncIterator[T]) -> list[T]:
    with anyio.fail_after(TIMEOUT):
        return [item async for item in items]
