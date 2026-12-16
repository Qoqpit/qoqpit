"""A session whose place could not be reached when the kernel started is looked for again
until its place answers, and keeps the reason and its time while it does not."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from qoqpit.kernel import session_retry
from qoqpit.kernel.session_recovery import UNREACHABLE

SINCE = datetime(2026, 12, 16, 5, 39, tzinfo=UTC)


@pytest.mark.anyio
async def test_an_unreachable_place_is_looked_at_again_until_it_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reason = f"{UNREACHABLE}: Podman could not check the session's container."
    changed: list[str] = []
    sessions = SimpleNamespace(
        records={"a": SimpleNamespace(id="a"), "b": SimpleNamespace(id="b")},
        reasons={"a": (reason, SINCE), "b": ("the agent stopped", SINCE)},
        unknown=lambda _record: True,
        changed=changed.append,
    )
    answers, looked = [False, True], []

    async def recover(kept: Any, record: Any) -> None:
        looked.append(record.id)
        if answers.pop(0):
            kept.reasons.pop(record.id)
        else:
            kept.reasons[record.id] = (reason, datetime.now(UTC))

    monkeypatch.setattr(session_retry, "recover", recover)
    await session_retry.look(sessions)  # type: ignore[arg-type]  # a stand-in with only what the look reads
    assert (looked, sessions.reasons["a"], changed) == (["a"], (reason, SINCE), [])
    await session_retry.look(sessions)  # type: ignore[arg-type]  # a stand-in with only what the look reads
    assert (looked, "a" in sessions.reasons, changed) == (["a", "a"], False, ["a"])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
