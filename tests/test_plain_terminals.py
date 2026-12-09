"""Plain terminals through the API: a shell with no agent, kept like a session, on the fake
place and on the local place in a private tmux."""

import base64
import shutil
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, PlaceState, TerminalInfo, TerminalSpec
from qoqpit.kernel.plain_terminals import FILE, SHELL
from qoqpit.kernel.terminal_wire import PLACE_UNREACHABLE
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.places import own_tmux, socket_of
from tests.sessions import IN_A_TERMINAL, create, received, refusal, running

pytestmark = pytest.mark.anyio
WAIT = 10
TOPICS = ["kernel.plainTerminals.changed", "kernel.plainTerminals.removed"]


class KeptPlace(FakePlace):
    """The fake place, keeping the terminals it was asked to start."""

    def __init__(self) -> None:
        super().__init__()
        self.started: list[TerminalSpec] = []

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        info = await super().start(spec)
        self.started.append(spec)
        return info


async def plain(kernel: Kernel) -> list[dict[str, Any]]:
    terminals: list[dict[str, Any]] = (await kernel.call("kernel.plainTerminals.list"))["terminals"]
    return terminals


async def alive(kernel: Kernel, entry: dict[str, Any]) -> bool | None:
    listed = (await kernel.call("kernel.terminals.list"))["terminals"]
    found = [t for t in listed if (t["place"], t["name"]) == (entry["place"], entry["terminal"])]
    return found[0]["alive"] if found else None


async def test_a_plain_terminal_runs_a_shell_in_the_folder_and_is_renamed_and_ended() -> None:
    place = KeptPlace()
    async with running(None, FakeHarness(), place) as kernel:
        watcher = Connection()
        kernel.events.subscribe(watcher, TOPICS, None)

        entry = await kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
        renamed = await kernel.call(
            "kernel.plainTerminals.rename", {"id": entry["id"], "name": "Logs"}
        )
        await kernel.call("kernel.plainTerminals.end", {"id": entry["id"]})

        assert entry["name"] == "Terminal 1"
        assert (entry["place"], entry["folder"], entry["beside"]) == ("fake", "/w", None)
        assert [(s.name, tuple(s.command), s.folder) for s in place.started] == [
            (entry["terminal"], SHELL, "/w")
        ]
        assert renamed["name"] == "Logs"
        assert await plain(kernel) == []
        assert place.terminals_by_name == {}
        events = [(event["topic"], event["payload"]) for event in received(watcher)]
        assert events == [
            ("kernel.plainTerminals.changed", entry),
            ("kernel.plainTerminals.changed", renamed),
            ("kernel.plainTerminals.removed", {"id": entry["id"]}),
        ]


async def test_beside_a_session_it_takes_its_place_and_folder_and_messaging_never_lists_it(
    tmp_path: Path,
) -> None:
    place = KeptPlace()
    async with running(tmp_path, FakeHarness(capabilities=IN_A_TERMINAL), place) as kernel:
        session = await create(kernel, folder="/work/tree")
        entry = await kernel.call("kernel.plainTerminals.start", {"beside": session["id"]})
        peers = (await kernel.call("kernel.messages.peers", {}))["peers"]
        sessions = (await kernel.call("kernel.sessions.list"))["sessions"]
        await kernel.call("kernel.sessions.end", {"id": session["id"]})
        ended = await refusal(kernel, "kernel.plainTerminals.start", {"beside": session["id"]})

    where = (entry["place"], entry["folder"], entry["beside"])
    assert where == ("fake", "/work/tree", session["id"])
    assert place.started[-1].folder == "/work/tree"
    assert [peer["id"] for peer in peers] == [session["id"]]
    assert [listed["id"] for listed in sessions] == [session["id"]]
    assert ended.code == REFUSED
    assert ended.data["reason"] == "the session has ended"
    assert entry["id"] in (tmp_path / FILE).read_text()


async def test_refusals_say_why_and_a_place_that_is_gone_holds_nothing_to_end() -> None:
    place = KeptPlace()
    async with running(None, FakeHarness(), place) as kernel:
        container = await refusal(
            kernel, "kernel.plainTerminals.start", {"place": "container", "folder": "/w"}
        )
        nowhere = await refusal(kernel, "kernel.plainTerminals.start", {"folder": "/w"})
        entry = await kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
        place.reachable = PlaceState(reachable=False, reason="the cable is out")
        unreachable = await refusal(kernel, "kernel.plainTerminals.open", {"id": entry["id"]})
        kept = await refusal(kernel, "kernel.plainTerminals.end", {"id": entry["id"]})
        still = await plain(kernel)
        kernel.contributions.remove(PLACES, "fake")
        await kernel.call("kernel.plainTerminals.end", {"id": entry["id"]})

        assert container.code == REFUSED
        assert "container" in container.data["reason"]
        assert nowhere.code == INVALID_PARAMS
        assert unreachable.code == PLACE_UNREACHABLE
        assert kept.code == PLACE_UNREACHABLE
        assert [each["id"] for each in still] == [entry["id"]]
        assert await plain(kernel) == []


async def test_opening_starts_a_shell_again_only_when_it_is_gone_or_ended() -> None:
    place = KeptPlace()
    async with running(None, FakeHarness(), place) as kernel:
        entry = await kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
        await kernel.call("kernel.plainTerminals.open", {"id": entry["id"]})
        running_still = len(place.started)
        del place.terminals_by_name[entry["terminal"]]
        await kernel.call("kernel.plainTerminals.open", {"id": entry["id"]})

        assert running_still == 1
        assert [s.folder for s in place.started] == ["/w", "/w"]
        assert await alive(kernel, entry)


class HeldPlace(KeptPlace):
    """The fake place, holding the end of a terminal until the test lets it go on."""

    def __init__(self) -> None:
        super().__init__()
        self.ending = anyio.Event()
        self.go_on = anyio.Event()

    async def end(self, name: str) -> None:
        self.ending.set()
        await self.go_on.wait()
        await super().end(name)


async def test_an_end_while_a_tab_opens_the_gone_shell_leaves_no_shell_and_no_lock() -> None:
    place = HeldPlace()
    async with running(None, FakeHarness(), place) as kernel:
        entry = await kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
        del place.terminals_by_name[entry["terminal"]]
        answers: list[object] = []

        async def open_it() -> None:
            try:
                answers.append(await kernel.call("kernel.plainTerminals.open", {"id": entry["id"]}))
            except RpcError as error:
                answers.append(error.code)

        async with anyio.create_task_group() as group:
            group.start_soon(kernel.call, "kernel.plainTerminals.end", {"id": entry["id"]})
            await place.ending.wait()
            group.start_soon(open_it)
            await anyio.wait_all_tasks_blocked()
            place.go_on.set()
        reopened = await refusal(kernel, "kernel.plainTerminals.open", {"id": entry["id"]})

        assert answers == [INVALID_PARAMS]
        assert place.terminals_by_name == {}
        assert [s.folder for s in place.started] == ["/w"]
        assert await plain(kernel) == []
        assert reopened.code == INVALID_PARAMS
        assert kernel.plain_terminals._opening == {}  # noqa: SLF001 - no lock kept for it


async def test_two_ends_at_once_end_it_once() -> None:
    place = HeldPlace()
    async with running(None, FakeHarness(), place) as kernel:
        entry = await kernel.call("kernel.plainTerminals.start", {"place": "fake", "folder": "/w"})
        watcher = Connection()
        kernel.events.subscribe(watcher, TOPICS, None)

        async def end() -> None:
            await kernel.call("kernel.plainTerminals.end", {"id": entry["id"]})

        async with anyio.create_task_group() as group:
            group.start_soon(end)
            await place.ending.wait()
            group.start_soon(end)
            await anyio.wait_all_tasks_blocked()
            place.go_on.set()

        assert place.terminals_by_name == {}
        assert await plain(kernel) == []
        assert [event["topic"] for event in received(watcher)] == [TOPICS[1]]
        assert kernel.plain_terminals._opening == {}  # noqa: SLF001 - no lock kept for it


# The local place: a real shell in a private tmux, its HOME and shell the test's own.


def type_into(entry: dict[str, Any], text: str) -> dict[str, str]:
    data = base64.b64encode(text.encode()).decode()
    return {"place": entry["place"], "name": entry["terminal"], "data": data}


async def written(path: Path) -> str:
    """The line the shell wrote to `path`, once it is whole; the file is removed."""
    file = anyio.Path(path)
    with anyio.fail_after(WAIT):
        while True:
            if await file.exists() and (text := await file.read_text()).endswith("\n"):
                await file.unlink()
                return text.strip()
            await anyio.sleep(0.05)


def exited(server: str) -> None:
    """Wait until the tmux server with the process ID `server` has exited: a connection to a
    server still exiting fails with "server exited unexpectedly"."""
    stat, deadline = Path("/proc", server, "stat"), time.monotonic() + WAIT
    with suppress(FileNotFoundError):
        while not stat.read_text().rsplit(") ", 1)[-1].startswith("Z"):
            assert time.monotonic() < deadline, f"tmux {server} did not exit"
            time.sleep(0.05)


def stop_place(data: Path) -> None:
    """Stop the local place's tmux, as when its computer starts again."""
    socket, tmux = socket_of(data), shutil.which("tmux")
    assert tmux is not None
    command = [tmux, "-S", socket.name]
    server = subprocess.run(
        [*command, "display-message", "-p", "#{pid}"],
        cwd=socket.parent,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    subprocess.run([*command, "kill-server"], cwd=socket.parent, capture_output=True, check=True)
    exited(server)


async def test_on_the_local_place_it_outlives_the_kernel_and_opens_empty_after_the_place_stops(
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
            await kernel.call("kernel.terminals.send", type_into(entry, "X=kept; pwd > here\r"))
            assert await written(work / "here") == str(work)

        restarted = Kernel(data)
        async with restarted.running():
            assert await plain(restarted) == [entry]
            assert await alive(restarted, entry)
            await restarted.call("kernel.plainTerminals.open", {"id": entry["id"]})
            await restarted.call("kernel.terminals.send", type_into(entry, "echo $X > same\r"))
            assert await written(work / "same") == "kept"

            stop_place(data)
            await restarted.call("kernel.plainTerminals.open", {"id": entry["id"]})
            await restarted.call(
                "kernel.terminals.send", type_into(entry, "echo ${X:-empty} $PWD > again\r")
            )
            assert await written(work / "again") == f"empty {work}"

            await restarted.call("kernel.plainTerminals.end", {"id": entry["id"]})
            assert await alive(restarted, entry) is None
            assert await plain(restarted) == []
