"""An uncertain message stops holding the queue once the input box is sent without it."""

from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Delivery
from qoqpit.kernel.input_confirmation import (
    FileBoundary,
    InputConfirmation,
    InputPosition,
    WaitingInput,
    WaitingState,
    file_boundary,
)
from qoqpit.kernel.places import InputUncertainError
from qoqpit.testing.fake_harness import FakeHarness, Takes
from qoqpit.testing.places import FakePlace
from tests.messages import place
from tests.sessions import create, running
from tests.test_codex_local import call
from tests.test_waiting_boundaries import BEFORE, TRANSCRIPT

pytestmark = pytest.mark.anyio
WORDS, NOTE = "Find why the session is blocked", "Answer briefly."
LINE = b"The words alone\n"


def terminal(
    local: FakePlace, seen: list[WaitingInput], sent: list[bool]
) -> Callable[[WaitingInput], Awaitable[Delivery | None]]:
    """The first paste is not confirmed and stays in the box, which holds every later
    message back until the box is sent."""

    async def try_input(pending: WaitingInput) -> Delivery | None:
        if seen and not sent:
            return None
        boundary = await file_boundary(local, TRANSCRIPT, 1)
        assert boundary is not None
        assert await pending.begin_paste(boundary)
        seen.append(pending)
        if len(seen) == 1:
            await pending.unconfirmed()
            raise InputUncertainError("synthetic loss of the Enter acknowledgement")
        pending.state = "accepted"
        return "delivered"

    return try_input


async def uncertain_send(kernel: Kernel, id: str) -> None:
    with pytest.raises(RpcError) as lost:
        await call(kernel, "kernel.sessions.send", id=id, text=WORDS, instruction=NOTE)
    assert lost.value.code == INPUT_UNCERTAIN
    [waiting] = (await call(kernel, "kernel.sessions.chat", id=id))["waiting"]
    assert waiting["uncertain"]


async def settled_page(kernel: Kernel, id: str, *, settled: bool) -> dict[str, Any]:
    """The chat once the agent's turn is shown, and, when it settles the message, once the
    message no longer waits."""
    with anyio.move_on_after(2):
        while True:
            page: dict[str, Any] = await call(kernel, "kernel.sessions.chat", id=id)
            shown = any(
                e["text"] == WORDS and not e.get("notDeliveredReason") for e in page["events"]
            )
            if shown and (not settled or not page["waiting"]):
                return page
            await anyio.sleep(0.01)
    last: dict[str, Any] = await call(kernel, "kernel.sessions.chat", id=id)
    return last


@pytest.mark.parametrize("offset", [len(BEFORE), 0])
async def test_a_turn_without_the_note_after_typing_began_settles_the_uncertain_message(
    monkeypatch: pytest.MonkeyPatch, offset: int
) -> None:
    harness, local, seen, sent = FakeHarness(), place(), list[WaitingInput](), list[bool]()
    local.write_file(TRANSCRIPT, BEFORE)
    async with running(None, harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        monkeypatch.setattr(agent, "try_input", terminal(local, seen, sent))
        await uncertain_send(kernel, id)
        local.append_file(TRANSCRIPT, LINE)
        agent.play(Takes(WORDS, InputPosition(TRANSCRIPT, offset)))
        page = await settled_page(kernel, id, settled=offset == len(BEFORE))

    settled = offset == len(BEFORE)
    assert [row["text"] for row in page["waiting"]] == ([] if settled else [WORDS])
    not_delivered = [e["text"] for e in page["events"] if e.get("notDeliveredReason")]
    assert not_delivered == ([WORDS] if settled else [])


@pytest.mark.parametrize(
    ("state", "offset", "text", "awaited"),
    [
        ("uncertain", 20, WORDS, False),
        ("uncertain", 20, f"{WORDS}\n\n{NOTE}", True),
        ("uncertain", 5, WORDS, True),
        ("accepted", 20, WORDS, True),
    ],
)
async def test_the_box_sent_with_other_text_ends_the_wait_for_an_uncertain_attempt(
    state: WaitingState, offset: int, text: str, *, awaited: bool
) -> None:
    """The harness types the next message only once the last attempt is witnessed; another
    text sent from the box after the paste while its Enter is uncertain ends that wait."""
    confirmation = InputConfirmation()
    assert confirmation.mark(FileBoundary(TRANSCRIPT, None, 10), f"{WORDS}\n\n{NOTE}")
    confirmation.attempt = WaitingInput(f"{WORDS}\n\n{NOTE}", state=state)
    confirmation.read(TRANSCRIPT, LINE, offset=offset)
    confirmation.observe(text)
    assert (confirmation.boundary is not None) is awaited


async def test_a_later_message_the_agent_takes_settles_an_uncertain_one_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, local, seen, sent = FakeHarness(), place(), list[WaitingInput](), list[bool]()
    local.write_file(TRANSCRIPT, BEFORE)
    async with running(None, harness, local) as kernel:
        id = (await create(kernel, place="local"))["id"]
        agent = harness.session(id)
        monkeypatch.setattr(agent, "try_input", terminal(local, seen, sent))
        await uncertain_send(kernel, id)
        later = await call(kernel, "kernel.sessions.send", id=id, text="Then this.")
        assert later["delivery"] == "queued"
        local.append_file(TRANSCRIPT, LINE)
        agent.play(Takes("Then this.", InputPosition(TRANSCRIPT, len(BEFORE))))
        with anyio.move_on_after(2):
            while True:
                page: dict[str, Any] = await call(kernel, "kernel.sessions.chat", id=id)
                if any(e.get("notDeliveredReason") for e in page["events"]):
                    break
                await anyio.sleep(0.01)

    assert [e["text"] for e in page["events"] if e.get("notDeliveredReason")] == [WORDS]
    assert WORDS not in [e["text"] for e in page["waiting"]]
