"""A message between agents that is not taken within its lifetime is refused as expired."""

from datetime import UTC, datetime, timedelta

import anyio
import pytest

from qoqpit.kernel.chat_records import PERSON, ChatEvent, Sender
from qoqpit.kernel.chat_state import removable
from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness, Takes
from qoqpit.testing.places import FakePlace
from tests.messages import answering, key, message, place, reached
from tests.sessions import create, running
from tests.test_waiting_boundaries import BEFORE, TRANSCRIPT, lose_one_enter

pytestmark = pytest.mark.anyio


async def offered(
    kernel: Kernel,
    harness: FakeHarness,
    local: FakePlace,
    monkeypatch: pytest.MonkeyPatch,
    *,
    uncertain: bool,
) -> tuple[str, str]:
    """A message from a planner offered to a worker: typed with its Enter unconfirmed, or
    held by the harness while the worker's agent is busy."""
    planner = await create(kernel, place="local")
    worker = await create(kernel, place="local")
    agent = harness.session(worker["id"])
    if uncertain:
        monkeypatch.setattr(agent, "try_input", lose_one_enter(local, []))
    else:
        agent.play(Takes("I am busy."))
    await anyio.wait_all_tasks_blocked()
    sent = await message(kernel, "send", key=key(local, planner["id"]), to=worker["id"], text="Hi.")
    await reached(kernel, worker["id"], "offered")
    await anyio.wait_all_tasks_blocked()
    return sent["id"], worker["id"]


@pytest.mark.parametrize(
    ("age", "uncertain", "expires"), [(16, True, True), (14, True, False), (16, False, False)]
)
async def test_an_uncertain_offer_past_its_lifetime_is_refused_and_leaves_the_queue(
    monkeypatch: pytest.MonkeyPatch, age: int, *, uncertain: bool, expires: bool
) -> None:
    harness, local = answering(), place()
    local.write_file(TRANSCRIPT, BEFORE)
    async with running(None, harness, local) as kernel:
        id, worker = await offered(kernel, harness, local, monkeypatch, uncertain=uncertain)
        sent = kernel.messages.messages[id]
        assert sent.offered is not None
        older = sent.model_copy(update={"offered": sent.offered - timedelta(minutes=age)})
        kernel.messages.messages[id] = older
        await kernel.messages.expire()
        await anyio.wait_all_tasks_blocked()
        found = kernel.messages.messages[id]
        page = await kernel.call("kernel.sessions.chat", {"id": worker})

    assert found.state == ("refused" if expires else "offered")
    reason = "it was not taken within 15 minutes of being given to the agent"
    assert found.reason == (reason if expires else None)
    assert [row["text"].endswith("Hi.") for row in page["waiting"]] == ([] if expires else [True])


@pytest.mark.parametrize(
    ("sender", "uncertain", "allowed"),
    [("person", False, True), ("session", True, True), ("session", False, False)],
)
def test_the_person_may_take_back_an_uncertain_message_of_another_session(
    sender: str, *, uncertain: bool, allowed: bool
) -> None:
    row = ChatEvent(
        id="message-1",
        kind="message",
        at=datetime.now(UTC),
        sender=PERSON if sender == "person" else Sender(kind="session", session="other"),
        text="Hi.",
        uncertain=uncertain,
    )
    assert removable(row) is allowed
