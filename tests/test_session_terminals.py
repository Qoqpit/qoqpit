"""A session's terminals, as its terminal view shows them in tabs: the agent's own, then the
plain terminals opened beside it, in the kernel's order, after a restart, on a remote place,
and whether closing one has to ask because something still runs in its shell."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PlaceState
from qoqpit.kernel.terminal_wire import PLACE_UNREACHABLE
from qoqpit.testing.fake_harness import FakeHarness
from tests.places import own_tmux
from tests.sessions import IN_A_TERMINAL, create, refusal, running
from tests.ssh_place import Computer, computer, connected
from tests.test_plain_terminals import KeptPlace, plain, type_into, written

pytestmark = pytest.mark.anyio
WAIT = 10


async def busy(kernel: Kernel, entry: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.plainTerminals.busy", {"id": entry["id"]})
    return found


async def busy_becomes(kernel: Kernel, entry: dict[str, Any], *, wanted: bool) -> dict[str, Any]:
    with anyio.fail_after(WAIT):
        while True:
            if (found := await busy(kernel, entry))["busy"] is wanted:
                return found
            await anyio.sleep(0.1)


async def test_the_terminals_beside_a_session_keep_their_order_and_names_after_a_restart(
    tmp_path: Path,
) -> None:
    place, harness = KeptPlace(), FakeHarness(capabilities=IN_A_TERMINAL)
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel, folder="/work/tree")
        other = await create(kernel, folder="/elsewhere")
        first = await kernel.call("kernel.plainTerminals.start", {"beside": session["id"]})
        await kernel.call("kernel.plainTerminals.start", {"beside": other["id"]})
        second = await kernel.call("kernel.plainTerminals.start", {"beside": session["id"]})
        second = await kernel.call(
            "kernel.plainTerminals.rename", {"id": second["id"], "name": "Logs"}
        )
        before = await plain(kernel)

    async with running(tmp_path, harness, place) as restarted:
        after = await plain(restarted)
        beside = [each for each in after if each["beside"] == session["id"]]
        await restarted.call("kernel.plainTerminals.end", {"id": first["id"]})
        left = [each["id"] for each in await plain(restarted) if each["beside"] == session["id"]]

    assert after == before
    assert [(each["id"], each["name"]) for each in beside] == [
        (first["id"], "Terminal 1"),
        (second["id"], "Logs"),
    ]
    assert left == [second["id"]]


async def test_closing_asks_only_while_its_shell_runs_something_or_cannot_say() -> None:
    place = KeptPlace()
    async with running(None, FakeHarness(), place) as kernel:
        entry = await kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
        terminal = place.terminals_by_name[entry["terminal"]]
        idle = await busy(kernel, entry)
        terminal.programs = ["vim", "make"]
        working = await busy(kernel, entry)
        terminal.programs = None
        unknown = await busy(kernel, entry)
        place.reachable = PlaceState(reachable=False, reason="the cable is out")
        unreachable = await refusal(kernel, "kernel.plainTerminals.busy", {"id": entry["id"]})
        place.reachable = PlaceState(reachable=True)
        del place.terminals_by_name[entry["terminal"]]
        gone = await busy(kernel, entry)
        await kernel.call("kernel.plainTerminals.end", {"id": entry["id"]})
        ended = await refusal(kernel, "kernel.plainTerminals.busy", {"id": entry["id"]})

    assert idle == {"busy": False, "programs": []}
    assert working == {"busy": True, "programs": ["make", "vim"]}
    assert unknown == {"busy": None, "programs": []}
    assert unreachable.code == PLACE_UNREACHABLE
    assert gone == {"busy": False, "programs": []}
    assert ended.code == INVALID_PARAMS


async def test_on_the_local_place_a_running_program_is_seen_and_its_end_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data, work = tmp_path / "data", tmp_path / "work"
    work.mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHELL", "/bin/sh")
    with own_tmux(data):
        kernel = Kernel(data)
        async with kernel.running():
            entry = await kernel.call(
                "kernel.plainTerminals.start", {"place": "local", "folder": str(work)}
            )
            await kernel.call("kernel.terminals.send", type_into(entry, "pwd > here\r"))
            assert await written(work / "here") == str(work)
            idle = await busy(kernel, entry)
            await kernel.call("kernel.terminals.send", type_into(entry, "sleep 60\r"))
            working = await busy_becomes(kernel, entry, wanted=True)
            await kernel.call("kernel.terminals.send", type_into(entry, "\x03"))
            await busy_becomes(kernel, entry, wanted=False)
            await kernel.call("kernel.plainTerminals.end", {"id": entry["id"]})

    assert idle == {"busy": False, "programs": []}
    assert working == {"busy": True, "programs": ["sleep"]}


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


async def test_on_a_remote_place_a_running_program_is_seen_after_a_restart_and_closed(
    remote: Computer, tmp_path: Path
) -> None:
    folder, work = tmp_path / "kernel", remote.home / "work"
    work.mkdir()
    async with connected(folder, remote) as (kernel, _):
        entry = await kernel.call(
            "kernel.plainTerminals.start", {"place": "ssh-test", "folder": str(work)}
        )
        await kernel.call("kernel.terminals.send", type_into(entry, "pwd > here\r"))
        assert await written(work / "here") == str(work)
        idle = await busy(kernel, entry)
        await kernel.call("kernel.terminals.send", type_into(entry, "sleep 60\r"))
        await busy_becomes(kernel, entry, wanted=True)

    async with connected(folder, remote) as (restarted, _):
        working = await busy_becomes(restarted, entry, wanted=True)
        await restarted.call("kernel.plainTerminals.end", {"id": entry["id"]})
        assert await plain(restarted) == []
        assert entry["terminal"] not in remote.tmux("list-sessions", "-F", "#{session_name}")

    assert idle == {"busy": False, "programs": []}
    assert working == {"busy": True, "programs": ["sleep"]}
