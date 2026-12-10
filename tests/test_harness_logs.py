"""The HarnessHistory contract: a state published reaches a waiting consumer without loss.

The Codex plugin publishes state changes through HarnessHistory._items, read by the
kernel's _follow. A second call to wake() between _items' item-length check and its
await must not orphan the consumer: the captured event object stays set even after
wake() replaces self._changed, so the consumer does not block on an unset event."""

from datetime import UTC, datetime

import anyio
import pytest

from qoqpit.kernel.harness_logs import HarnessHistory


def never_done() -> bool:
    return False


@pytest.mark.anyio
async def test_states_does_not_lose_transitions_after_concurrent_wake() -> None:
    """Every published state reaches the iterator, even with extra wake() calls between
    consumption and the next await in _items."""
    history = HarnessHistory()
    history.start(datetime(2026, 1, 1, tzinfo=UTC))

    state_iter = history.states(never_done)

    # First published state — "idle" from start().
    assert (await state_iter.__anext__()).activity == "idle"

    # Drain remaining items so the iterator reaches its await event.wait().
    # Then publish a state and wake again before the next __anext__.
    # The extra wake() is what happens in Codex._take (line 274) right after
    # _publish (line 292).

    history.publish("working", datetime(2026, 1, 1, 1, tzinfo=UTC))
    # Simulate the Codex._take double-wake: _publish already called wake(),
    # now _take calls wake() again.
    history.wake()

    assert (await state_iter.__anext__()).activity == "working"

    # Drain again, then publish with the same double-wake pattern.
    history.publish("idle", datetime(2026, 1, 1, 2, tzinfo=UTC))
    history.wake()

    assert (await state_iter.__anext__()).activity == "idle"

    # Publish then wake again before consuming — must not lose the state.
    history.publish("working", datetime(2026, 1, 1, 3, tzinfo=UTC))
    history.publish("idle", datetime(2026, 1, 1, 4, tzinfo=UTC))
    history.wake()

    assert (await state_iter.__anext__()).activity == "working"
    assert (await state_iter.__anext__()).activity == "idle"


@pytest.mark.anyio
async def test_concurrent_wake_does_not_orphan_wait() -> None:
    """A wait() that captured the event before wake() replaced it returns at once."""
    history = HarnessHistory()
    history.start(datetime(2026, 1, 1, tzinfo=UTC))

    # Capture the event before wake() replaces it.
    event = history._changed  # noqa: SLF001 - test of the internal mechanism
    # Wake: set old event, replace with new unset one.
    history.wake()
    # The old captured event is still set, so this returns immediately.
    with anyio.fail_after(1):
        await event.wait()


@pytest.mark.anyio
async def test_until_sees_change_after_concurrent_wake() -> None:
    """until() exits once done() is true, even when wake() fires between checks."""
    history = HarnessHistory()
    history.start(datetime(2026, 1, 1, tzinfo=UTC))
    seen: list[str] = []

    async def check() -> None:
        await history.until(lambda: bool(seen), 5)

    async def publish_later() -> None:
        await anyio.sleep(0.01)
        history.publish("idle", datetime(2026, 1, 1, 1, tzinfo=UTC))
        history.wake()
        seen.append("done")

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tg:
            tg.start_soon(publish_later)
            tg.start_soon(check)
