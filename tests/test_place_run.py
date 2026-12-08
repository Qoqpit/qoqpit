"""A short command run in a place through the public API (`kernel.places.run`): its output
and exit, its time limit, and a refusal for a machine that does not run, which is never
started for it, and for a place that cannot be reached."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_lifecycle import FakeManagedPlace
from qoqpit.testing.places import FakePlace
from tests.sessions import refusal, running

pytestmark = pytest.mark.anyio


async def test_a_command_runs_in_the_place_and_gives_its_output_within_its_limit(
    tmp_path: Path,
) -> None:
    place = FakePlace()
    async with running(tmp_path, FakeHarness(), place) as kernel:
        said = await kernel.call(
            "kernel.places.run", {"place": "fake", "command": ["echo", "hello"], "folder": "/w"}
        )
        failed = await kernel.call("kernel.places.run", {"place": "fake", "command": ["false"]})
        late = await kernel.call(
            "kernel.places.run", {"place": "fake", "command": ["sleep", "5"], "timeLimit": 0.1}
        )
        long = await kernel.call(
            "kernel.places.run", {"place": "fake", "command": ["echo", "x" * 70000]}
        )
        too_long = await refusal(
            kernel, "kernel.places.run", {"place": "fake", "command": ["true"], "timeLimit": 31}
        )
        unknown = await refusal(
            kernel, "kernel.places.run", {"place": "nowhere", "command": ["true"]}
        )

    assert said == {"exitCode": 0, "timedOut": False, "stdout": "hello\n", "stderr": ""}
    assert place.runs[0] == (("echo", "hello"), "/w")
    assert (failed["exitCode"], failed["timedOut"]) == (1, False)
    assert (late["exitCode"], late["timedOut"]) == (None, True)
    assert len(long["stdout"]) == 65536
    assert too_long.code == INVALID_PARAMS
    assert unknown.code == INVALID_PARAMS


async def test_a_machine_that_does_not_run_or_a_place_out_of_reach_is_refused(
    tmp_path: Path,
) -> None:
    lost = FakePlace()
    lost.reachable = PlaceState(reachable=False, reason="the network is down")
    spare = FakeManagedPlace("spare", "Spare", lambda _place: None)
    async with running(tmp_path, FakeHarness(), lost) as kernel:
        kernel.contributions.add(PLACES, "test", spare)
        await spare.settle("stopped")
        asleep = await refusal(kernel, "kernel.places.run", {"place": "spare", "command": ["true"]})
        away = await refusal(kernel, "kernel.places.run", {"place": "fake", "command": ["true"]})

    assert (asleep.code, asleep.data) == (
        REFUSED,
        {"reason": "the machine is stopped", "place": "spare"},
    )
    assert spare.runs == []
    assert spare.machine.phase == "stopped"
    assert spare.machine.since <= datetime.now(UTC)
    assert (away.code, away.data) == (REFUSED, {"reason": "the network is down", "place": "fake"})
