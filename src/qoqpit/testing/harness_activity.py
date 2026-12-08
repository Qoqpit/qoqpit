"""The shared checks of what the chat's activity line reads of a turn under way: the message
that began it and a tool call shown before it returns, the same when the session is opened
again, as after a restart of the kernel, and a working state near that message throughout,
which the page falls back on when the message is not among the events it read."""

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Protocol

import pytest

from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running, Usage
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import Calls, Finishes, Returns, Says, Step, Takes
from qoqpit.testing.harness_events import take, until, until_text

TURN = "Run the tests, please."
NEAR = timedelta(seconds=10)
"""How near the moment the agent began working the page looks for the message that began
the turn (`chat-activity.js`)."""


class Player(Protocol):
    async def play(self, *steps: Step) -> None: ...


async def launched(harness: Harness, place: Place) -> Running:
    request = LaunchRequest("contract", "/work/contract")
    launch = await harness.launch(request, place)
    spec = launch.terminal(request.session)
    terminal = await place.start(spec) if harness.capabilities.terminal else None
    return Running(request.session, launch, terminal.name if terminal else None)


class HarnessActivityContract:
    @pytest.mark.anyio
    async def test_a_turn_under_way_reads_the_same_when_opened_again(
        self, harness: Harness, place: Place, drive: Callable[[Running], Player]
    ) -> None:
        used = Usage("r1", "contract-model", fresh_input=10, output=5)
        running = await launched(harness, place)
        async with harness.open(running, place) as session:
            player = drive(running)
            assert await session.send(TURN) == "delivered"
            await player.play(Takes(TURN))
            await until(session, "working")
            await player.play(Calls("bash", json.dumps({"command": "npm test"}), "c1", used))
            first = await take(session.events(), 2)
            state = await session.state()

        assert [(event.kind, event.tool) for event in first] == [
            ("person", None),
            ("tool-call", "bash"),
        ]
        assert state.activity == "working"
        assert abs(first[0].at - state.since) <= NEAR
        async with harness.open(running, place) as again:
            assert await take(again.events(), 2) == first
            reread = await again.state()
            await player.play(Returns("c1", "2 passed"))
            await until_text(again.events(), "2 passed")
            thinking = await again.state()
            await player.play(Says("All tests pass.", used), Finishes())
            await until(again, "idle")

        for each in (reread, thinking):
            assert each.activity == "working"
            assert abs(first[0].at - each.since) <= NEAR
