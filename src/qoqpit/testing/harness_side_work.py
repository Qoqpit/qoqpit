"""The shared checks of what a harness tells of its agent's side work (`SideWorkSession`): a
compaction the agent begins by itself, shown under way and then how it ended, with the same
id when the session is opened again; and a command and a subagent left running in the
background, each with its own start, after the answer, while the agent itself is idle, until
the program says it ended. What a harness does not tell (`side_work_told`) it never reports:
the page shows nothing rather than a guess. A harness without side work is not asked."""

from collections.abc import Callable
from typing import Protocol

import anyio
import pytest

from qoqpit.kernel.harness_side_work import SideWork, SideWorkSession
from qoqpit.kernel.harnesses import Harness, Running, Usage
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import Finishes, Says, Step, Takes
from qoqpit.testing.harness_activity import launched
from qoqpit.testing.harness_events import TIMEOUT, until
from qoqpit.testing.side_work_steps import (
    BeginsCompacting,
    Compacts,
    EndsInBackground,
    StartsInBackground,
)

TURN = "Add the build times to the notes as a table."
COMMAND = "npm run compare-builds"
SUBAGENT = "Check the build times against main"
BEFORE, AFTER = 150_000, 20_500
SETTLED = 0.5
"""Seconds a harness is given to report what it does not tell, before the check that it
reported nothing."""
LOOK = 0.02


class Player(Protocol):
    async def play(self, *steps: Step) -> None: ...


def usage(reply: str) -> Usage:
    return Usage(reply, "contract-model", fresh_input=10, output=5)


async def tells(harness: Harness, running: Running, place: Place) -> bool:
    """Whether the harness's session tells its side work, asked apart from the check, so that
    a skip does not end the session's own tasks."""
    async with harness.open(running, place) as session:
        return isinstance(session, SideWorkSession)


async def until_work(session: SideWorkSession, check: Callable[[SideWork], bool]) -> SideWork:
    """The side work, once it passes `check`."""
    with anyio.fail_after(TIMEOUT):
        while not check(work := await session.side_work() or SideWork()):  # noqa: ASYNC110 - poll the harness
            await anyio.sleep(LOOK)
    return work


async def settled(session: SideWorkSession) -> SideWork:
    await anyio.sleep(SETTLED)
    return await session.side_work() or SideWork()


def ended(work: SideWork) -> bool:
    return work.compaction is not None and work.compaction.ended is not None


def running(work: SideWork, kind: str) -> list[str]:
    return [task.label for task in work.background if task.kind == kind]


class HarnessSideWorkContract:
    @pytest.fixture
    def side_work_told(self) -> frozenset[str]:
        """What the harness tells: a `compaction`, a background `command`, a `subagent`."""
        return frozenset({"compaction", "command", "subagent"})

    @pytest.mark.anyio
    async def test_a_compaction_by_itself_shows_under_way_then_how_it_ended(
        self,
        harness: Harness,
        place: Place,
        drive: Callable[[Running], Player],
        side_work_told: frozenset[str],
    ) -> None:
        running_session = await launched(harness, place)
        if not await tells(harness, running_session, place):
            pytest.skip("the harness tells no side work")
        async with harness.open(running_session, place) as session:
            assert isinstance(session, SideWorkSession)
            player = drive(running_session)
            assert await session.send(TURN) == "delivered"
            await player.play(Takes(TURN))
            await until(session, "working")
            await player.play(BeginsCompacting("auto"))
            if "compaction" not in side_work_told:
                await player.play(Compacts(BEFORE, AFTER))
                assert (await settled(session)).compaction is None
                return
            under = await until_work(session, lambda work: work.compaction is not None)
            await player.play(Compacts(BEFORE, AFTER))
            done = await until_work(session, ended)
            await player.play(Says("Added the table.", usage("r1")), Finishes())
            await until(session, "idle")

        assert under.compaction is not None
        assert done.compaction is not None
        assert under.compaction.ended is None
        assert under.compaction.trigger == done.compaction.trigger == "auto"
        assert done.compaction.id == under.compaction.id
        assert (done.compaction.before, done.compaction.after) == (BEFORE, AFTER)
        end, began = done.compaction.ended, under.compaction.began
        assert end is not None
        assert began is None or began <= end
        assert done.compaction.took is None or done.compaction.took.total_seconds() >= 0
        async with harness.open(running_session, place) as again:
            assert isinstance(again, SideWorkSession)
            reread = await until_work(again, lambda work: work.compaction is not None)
        assert reread.compaction is not None
        assert reread.compaction.id == done.compaction.id
        assert reread.compaction.ended is not None

    @pytest.mark.anyio
    async def test_a_command_and_a_subagent_in_the_background_outlive_the_answer(
        self,
        harness: Harness,
        place: Place,
        drive: Callable[[Running], Player],
        side_work_told: frozenset[str],
    ) -> None:
        running_session = await launched(harness, place)
        if not await tells(harness, running_session, place):
            pytest.skip("the harness tells no side work")
        async with harness.open(running_session, place) as session:
            assert isinstance(session, SideWorkSession)
            player = drive(running_session)
            assert await session.send(TURN) == "delivered"
            await player.play(
                Takes(TURN),
                StartsInBackground("command", COMMAND, "b1", usage("r1")),
                StartsInBackground("subagent", SUBAGENT, "b2", usage("r2")),
                Says("Started the comparison in the background.", usage("r3")),
                Finishes(),
            )
            await until(session, "idle")
            told = [kind for kind in ("command", "subagent") if kind in side_work_told]
            both = await until_work(session, lambda work: all(running(work, kind) for kind in told))
            state = await session.state()
            await player.play(EndsInBackground("b1"))
            one = await until_work(session, lambda work: not running(work, "command"))
            await player.play(EndsInBackground("b2"))
            none = await until_work(session, lambda work: not work.background)
            left = await settled(session)

        assert state.activity == "idle"
        for kind, label in (("command", COMMAND), ("subagent", SUBAGENT)):
            shown = running(both, kind)
            assert all(label in each for each in shown)
            assert len(shown) <= 1
            assert bool(shown) == (kind in side_work_told)
        assert running(one, "subagent") == running(both, "subagent")
        assert none.background == left.background == ()
        assert len({task.id for task in both.background}) == len(both.background)
