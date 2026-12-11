"""A start whose terminal harness failed before its place was asked for the terminal launched
nothing: it is refused and forgotten, and a record such a start left behind is ended."""

import json
from pathlib import Path

import pytest

from qoqpit.kernel.harnesses import HarnessError, Launch, LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import FakeHarness
from tests.places import own_tmux
from tests.sessions import IN_A_TERMINAL, refusal
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio
START = "kernel.sessions.create"
REFUSAL = "cannot be followed on this computer"


class Unfollowable(FakeHarness):
    """A terminal harness that refuses the place before it gives a launch, as Codex does where
    it cannot find its transcript."""

    def __init__(self) -> None:
        super().__init__(capabilities=IN_A_TERMINAL)
        self.program = ["sh", "-c", "exec sleep 60"]
        self.refusing = True

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        if self.refusing:
            raise HarnessError(f"the agent {REFUSAL}")
        return await super().launch(request, place)


def left_behind(data: Path, folder: Path) -> str:
    """A record as such a start left it before this fix: unfinished, with no launch and no
    pending terminal."""
    moment = "2026-12-11T16:21:00Z"
    record = {
        "id": "left-behind",
        "name": "Left behind",
        "harness": "fake",
        "place": "local",
        "folder": str(folder),
        "created": moment,
        "active": moment,
        "startOperation": {"key": "earlier", "intent": "earlier-intent", "finished": False},
    }
    data.mkdir()
    (data / "sessions.json").write_text(json.dumps({"sessions": [record]}))
    return "left-behind"


async def test_a_start_refused_before_the_terminal_is_forgotten_and_can_be_retried(
    tmp_path: Path,
) -> None:
    data, harness = tmp_path / "data", Unfollowable()
    params = {"harness": "fake", "place": "local", "folder": str(tmp_path)}
    start = params | {"operationKey": "refused-before-the-terminal"}
    with own_tmux(data):
        async with running(data, harness) as (kernel, place):
            failed = await refusal(kernel, START, start)
            assert REFUSAL in failed.data["reason"]
            assert "operation" not in failed.data
            assert (await kernel.call("kernel.sessions.list"))["sessions"] == []
            assert await place.terminals() == []

            harness.refusing = False
            session = await kernel.call(START, start)
            assert session["state"] != "unknown"
            await kernel.call("kernel.sessions.end", {"id": session["id"]})


async def test_a_record_left_by_a_start_that_placed_no_terminal_is_ended(tmp_path: Path) -> None:
    data = tmp_path / "data"
    id = left_behind(data, tmp_path)
    with own_tmux(data):
        async with running(data, Unfollowable()) as (kernel, _):
            before = await kernel.call("kernel.sessions.get", {"id": id})
            assert (before["state"], before["reason"]) == (
                "unknown",
                "the result of starting the session is uncertain",
            )
            ended = await kernel.call("kernel.sessions.end", {"id": id})
            assert ended["state"] == "ended"


async def test_a_terminal_with_the_sessions_name_keeps_such_a_record_from_ending(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    id = left_behind(data, tmp_path)
    with own_tmux(data):
        async with running(data, Unfollowable()) as (kernel, _):
            same_name = {"place": "local", "name": id}
            await kernel.call("kernel.terminals.start", {**same_name, "command": ["sleep", "60"]})
            failed = await refusal(kernel, "kernel.sessions.end", {"id": id})
            assert "no verified terminal identity" in failed.data["reason"]
            assert (await kernel.call("kernel.sessions.get", {"id": id}))["state"] == "unknown"
            await kernel.call("kernel.terminals.end", same_name)
