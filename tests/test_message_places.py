"""The message command in each kind of place the repository can test: the local place,
a place over SSH on the private test computer, an Ona machine of the Ona stand-in and a
container of the Podman stand-in. The command runs as an agent there runs it, in the
session's folders in the place, which are on the test's own disk; the kernel is not
served, so that every session, the local ones too, reaches it through its outbox."""

import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    redirect_stderr,
    redirect_stdout,
)
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest import mock

import anyio
import anyio.to_thread
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE, IDENTITY
from qoqpit.remote import message_command as command
from qoqpit.testing.fake_harness import FakeHarness
from tests.container_fixture import new_repo, run_podman
from tests.messages import answering
from tests.ona_place import configured
from tests.places import own_tmux
from tests.sessions import create
from tests.ssh_place import ALIAS, SETTING, Computer, computer
from tests.test_ona_preparation import blank_machine, new_machine

pytestmark = pytest.mark.anyio

podman = pytest.fixture(run_podman, name="podman")
KEPT_ID = "kept-message-1"


@dataclass
class Where:
    kernel: Kernel
    place: str
    """The place of the agent the test speaks for."""
    folder: str
    """Its working folder there."""
    near: str
    """A working folder in the local place."""
    options: dict[str, str] | None = None
    """What else a session in the place is created with."""


Up = Callable[[], AbstractAsyncContextManager[Where]]


def agent(folder: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """The installed command run as the agent of the session whose folder it is, in the
    test's process, so that its coverage is measured."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.dict(os.environ, {FOLDER_VARIABLE: folder}),
        mock.patch.object(command, "WAIT", 1.5),
        mock.patch.object(sys, "stdin", io.StringIO("")),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = command.main(list(arguments))
    key = json.loads(Path(folder, IDENTITY).read_text())["key"]
    assert key not in out.getvalue() + err.getvalue()
    return subprocess.CompletedProcess(arguments, code, out.getvalue(), err.getvalue())


def keys_kept(data: Path, *folders: str) -> list[Path]:
    """The kernel's own files that hold a key of the sessions whose folders are given,
    leaving out the local place's own folders, which it keeps in the data directory."""
    keys = [json.loads(Path(folder, IDENTITY).read_bytes())["key"].encode() for folder in folders]
    return [
        path
        for path in data.rglob("*")
        if path.is_file()
        and "plugin-data" not in path.relative_to(data).parts
        and any(key in path.read_bytes() for key in keys)
    ]


async def said(folder: str, *arguments: str) -> Any:
    done = await anyio.to_thread.run_sync(agent, folder, *arguments)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def folder_of(harness: FakeHarness, session: str) -> str:
    return harness.launches[session].environment[FOLDER_VARIABLE]


def claiming(far: str, near: str, folder: Path) -> str:
    """The far session's folder with the near session's key: another session's secret."""
    identity = json.loads(Path(far, IDENTITY).read_text())
    identity["key"] = json.loads(Path(near, IDENTITY).read_text())["key"]
    folder.mkdir()
    (folder / IDENTITY).write_text(json.dumps(identity))
    return str(folder)


def outbox_of(far: str) -> tuple[Path, list[str]]:
    """The session's outbox, and the methods of the requests left in it."""
    outbox = Path(json.loads(Path(far, IDENTITY).read_text())["outbox"], command.OUTBOX)
    return outbox, [json.loads(line)["method"] for line in outbox.read_text().splitlines()]


async def messages_to(kernel: Kernel, session: str, count: int) -> list[dict[str, Any]]:
    """The session's messages, once `count` were given to its agent."""
    with anyio.fail_after(20):
        while True:
            found: list[dict[str, Any]] = (
                await kernel.call("kernel.messages.list", {"session": session})
            )["messages"]
            given = [m for m in found if m["recipient"] == session]
            if sum(m["state"] in ("delivered", "read") for m in given) >= count:
                return found
            await anyio.sleep(0.05)


async def exchange(up: Up, harness: FakeHarness, tmp_path: Path, data: Path) -> None:
    """Send, reply, read and list; refuse another session's key; keep a send while the
    kernel is away and give it once when it is back, also when the agent sends it again."""
    async with up() as where:
        kernel = where.kernel
        planner = await create(kernel, place="local", name="Planner", folder=where.near)
        options = {"place": where.place, "name": "Remote", "folder": where.folder}
        worker = await create(kernel, **options, **(where.options or {}))
        far, near = folder_of(harness, worker["id"]), folder_of(harness, planner["id"])
        peers = await said(far, "peers")
        sent = await said(far, "send", "Planner", "The remote build is green.")
        await messages_to(kernel, planner["id"], 1)
        inbox = await said(near, "inbox")
        reply = await said(near, "reply", sent["id"], "Merge it.")
        await messages_to(kernel, worker["id"], 1)
        read = await said(far, "read", reply["id"])
        history = await said(far, "history")
        foreign = claiming(far, near, tmp_path / "claiming")
        claimed = await anyio.to_thread.run_sync(agent, foreign, "send", planner["id"], "Me.")
        holding = await anyio.to_thread.run_sync(keys_kept, data, far, near)

    kept = await said(far, "send", planner["id"], "While away.", "--id", KEPT_ID)
    unanswered = await anyio.to_thread.run_sync(agent, far, "peers")
    outbox, left = await anyio.to_thread.run_sync(outbox_of, far)

    async with up() as where:
        kernel = where.kernel
        given = await messages_to(kernel, planner["id"], 2)
        again = await said(far, "send", planner["id"], "While away.", "--id", KEPT_ID)
        after = await messages_to(kernel, planner["id"], 2)
        await kernel.call("kernel.sessions.end", {"id": worker["id"]})

    assert holding == []
    assert [peer["name"] for peer in peers] == ["Planner"]
    assert (sent["sender"], sent["recipient"]) == (worker["id"], planner["id"])
    assert [m["id"] for m in inbox] == [sent["id"]]
    assert (reply["recipient"], reply["replyTo"]) == (worker["id"], sent["id"])
    assert read["state"] == "read"
    assert [m["id"] for m in history] == [sent["id"], reply["id"]]
    assert claimed.returncode == command.REFUSED
    assert claimed.stderr == "qoqpit-message: refused: the message key is not this session's\n"
    assert (kept["id"], kept["state"]) == (KEPT_ID, "kept")
    assert kept["note"].startswith("Connection unavailable. Message kept on ")
    assert f"(id {KEPT_ID}). It is sent once when the connection is back." in kept["note"]
    assert unanswered.returncode == command.UNREACHABLE
    assert "did not answer through this machine's connection" in unanswered.stderr
    assert "kernel.messages.send" in left
    assert "kernel.messages.peers" not in left
    to_planner = [m for m in given if m["recipient"] == planner["id"]]
    assert [(m["text"], m["sender"]) for m in to_planner][-1] == ("While away.", worker["id"])
    assert again["id"] == KEPT_ID
    assert [m["id"] for m in after].count(KEPT_ID) == 1
    assert not await anyio.Path(far).exists()
    assert not await anyio.Path(outbox).parent.exists()


async def test_an_agent_in_the_local_place_sends_and_answers_through_its_outbox(
    tmp_path: Path,
) -> None:
    data, harness = tmp_path / "data", answering()
    work, near = tmp_path / "work", tmp_path / "near"
    work.mkdir()
    near.mkdir()

    @asynccontextmanager
    async def up() -> AsyncIterator[Where]:
        kernel = Kernel(data)
        kernel.contributions.add(HARNESSES, "test", harness)
        kernel.messages.relays.retry = 0.05
        async with kernel.running():
            yield Where(kernel, "local", str(work), str(near))

    with own_tmux(data):
        await exchange(up, harness, tmp_path, data)


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


async def test_an_agent_over_ssh_sends_and_answers_through_the_places_connection(
    tmp_path: Path, remote: Computer
) -> None:
    data, harness, near = tmp_path / "data", answering(), tmp_path / "near"
    near.mkdir()
    hosts = [{"id": "test", "name": "SSH test", "host": ALIAS, "folder": str(remote.home)}]

    @asynccontextmanager
    async def up() -> AsyncIterator[Where]:
        kernel = Kernel(data)
        kernel.contributions.add(HARNESSES, "test", harness)
        kernel.messages.relays.retry = 0.05
        await kernel.start()
        await kernel.settings.write(SETTING, value=json.dumps(hosts))
        await kernel.plugins.disable("ssh-place")
        await kernel.plugins.enable("ssh-place")
        async with kernel.running():
            yield Where(kernel, "ssh-test", str(remote.home), str(near))

    with own_tmux(data):
        await exchange(up, harness, tmp_path, data)


async def test_an_agent_on_an_ona_machine_sends_and_answers_through_the_places_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, near = answering(), tmp_path / "near"
    near.mkdir()
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home, data = blank_machine(ona.data), ona.data / "qoqpit"
        place = await new_machine(ona)

    @asynccontextmanager
    async def up() -> AsyncIterator[Where]:
        kernel = Kernel(data)
        kernel.contributions.add(HARNESSES, "test", harness)
        kernel.messages.relays.retry = 0.05
        async with kernel.running():
            yield Where(kernel, place, str(home), str(near))

    with own_tmux(data):
        await exchange(up, harness, tmp_path, data)


async def test_an_agent_in_a_container_sends_and_answers_through_the_places_connection(
    tmp_path: Path, podman: Path
) -> None:
    data, harness, near = tmp_path / "data", answering(), tmp_path / "near"
    near.mkdir()
    repo = new_repo(tmp_path)
    assert shutil.which("podman") == str(podman / "podman")

    @asynccontextmanager
    async def up() -> AsyncIterator[Where]:
        kernel = Kernel(data)
        kernel.contributions.add(HARNESSES, "test", harness)
        kernel.messages.relays.retry = 0.05
        async with kernel.running():
            yield Where(kernel, "container", str(repo), str(near), {"workspace": "worktree"})

    with own_tmux(data):
        await exchange(up, harness, tmp_path, data)
