"""A plain terminal on a remote place: the disposable SSH computer on loopback."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.ssh_place import Computer, computer, connected
from tests.test_plain_terminals import exited, plain, type_into, written

pytestmark = pytest.mark.anyio


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


async def test_a_remote_plain_terminal_outlives_the_kernel_and_opens_empty_after_the_place_stops(
    remote: Computer, tmp_path: Path
) -> None:
    folder, work = tmp_path / "kernel", remote.home / "work"
    work.mkdir()
    async with connected(folder, remote) as (kernel, _):
        entry = await kernel.call(
            "kernel.plainTerminals.start", {"place": "ssh-test", "folder": str(work)}
        )
        await kernel.call("kernel.terminals.send", type_into(entry, "X=kept; pwd > here\r"))
        assert await written(work / "here") == str(work)

    async with connected(folder, remote) as (restarted, _):
        assert await plain(restarted) == [entry]
        await restarted.call("kernel.plainTerminals.open", {"id": entry["id"]})
        await restarted.call("kernel.terminals.send", type_into(entry, "echo $X > same\r"))
        assert await written(work / "same") == "kept"

        server = remote.tmux("display-message", "-p", "#{pid}")
        remote.tmux("kill-server")
        exited(server)
        await restarted.call("kernel.plainTerminals.open", {"id": entry["id"]})
        await restarted.call(
            "kernel.terminals.send", type_into(entry, "echo ${X:-empty} $PWD > again\r")
        )
        assert await written(work / "again") == f"empty {work}"

        await restarted.call("kernel.plainTerminals.end", {"id": entry["id"]})
        assert await plain(restarted) == []
        assert entry["terminal"] not in remote.tmux("list-sessions", "-F", "#{session_name}")
