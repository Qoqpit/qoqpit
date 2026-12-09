"""The page command of agents in each place a session can run in on stand-ins: the local
place, whose agent reaches the kernel at its served address, a place over SSH on the
private test computer and an Ona machine of the Ona stand-in, whose agents reach it through
the place's message channel. Every place carries the same moves, listing and refusals, and
says in one line when it cannot carry the command."""

import io
import json
import os
import subprocess
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    redirect_stderr,
    redirect_stdout,
)
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import anyio
import anyio.to_thread
import pytest
import uvicorn

from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE, IDENTITY
from qoqpit.remote import page_command as command
from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.messages import answering
from tests.ona_place import configured
from tests.places import own_tmux
from tests.sessions import create
from tests.ssh_place import ALIAS, SETTING, Computer, computer
from tests.test_ona_preparation import blank_machine, new_machine
from tests.test_page_command import program
from tests.test_pages import FakePage

pytestmark = pytest.mark.anyio

WAIT = 20.0
"""Seconds an agent waits for the kernel through its place's connection while it runs."""
AWAY = 2.0
"""Seconds it waits once the kernel has stopped."""


@dataclass
class Where:
    kernel: Kernel
    place: str
    """The place of the agent the test speaks for."""
    folder: str
    """Its working folder there."""
    near: str
    """A working folder in the local place."""


Up = Callable[[], AbstractAsyncContextManager[Where]]


def agent(folder: str, *arguments: str, wait: float = WAIT) -> subprocess.CompletedProcess[str]:
    """The installed command run as the agent of the session whose folder it is, in the
    test's process, so that its coverage is measured."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.dict(os.environ, {FOLDER_VARIABLE: folder}),
        mock.patch.object(command, "WAIT", wait),
        mock.patch.object(command, "RETRIES", ()),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = command.main(list(arguments))
    key = json.loads(Path(folder, IDENTITY).read_text())["key"]
    assert key not in out.getvalue() + err.getvalue()
    return subprocess.CompletedProcess(arguments, code, out.getvalue(), err.getvalue())


async def ran(folder: str, *arguments: str, wait: float = WAIT) -> subprocess.CompletedProcess[str]:
    return await anyio.to_thread.run_sync(lambda: agent(folder, *arguments, wait=wait))


def claiming(far: str, near: str, folder: Path) -> str:
    """The far session's folder with the near session's key: another session's secret."""
    identity = json.loads(Path(far, IDENTITY).read_text())
    identity["key"] = json.loads(Path(near, IDENTITY).read_text())["key"]
    folder.mkdir()
    (folder / IDENTITY).write_text(json.dumps(identity))
    return str(folder)


def left(far: str) -> list[str]:
    """The methods of the requests left in the session's outbox."""
    outbox = Path(json.loads(Path(far, IDENTITY).read_text())["outbox"], "outbox.jsonl")
    lines = outbox.read_text().splitlines() if outbox.exists() else []
    return [json.loads(line)["method"] for line in lines]


@asynccontextmanager
async def serving(kernel: Kernel) -> AsyncIterator[None]:
    """The kernel's API at a free address of this computer while the context lasts."""
    port = free_port()
    app = create_app(kernel, port)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(server.serve)
        with anyio.fail_after(10):
            while not server.started:  # noqa: ASYNC110 - the server says so by a flag alone
                await anyio.sleep(0.02)
        yield
        server.should_exit = True


@asynccontextmanager
async def page_of(kernel: Kernel, session: str) -> AsyncIterator[FakePage]:
    """A page that shows the session and takes every move, saying which."""
    page = FakePage(kernel, lambda move: (True, f"Moved {move['op']}."))
    await page.show(session)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(page.serve)
        yield page
        tasks.cancel_scope.cancel()


async def drive(up: Up, harness: FakeHarness, tmp_path: Path) -> None:
    """List the operations, as a program too; move the page, a view of another session
    included; be refused as the kernel words it; rename the session; refuse another
    session's key; and say in one line, once the kernel has stopped, that nothing carried
    the move."""
    async with up() as where:
        kernel = where.kernel
        planner = await create(kernel, place="local", name="Planner", folder=where.near)
        worker = await create(kernel, place=where.place, name="Remote", folder=where.folder)
        far = harness.launches[worker["id"]].environment[FOLDER_VARIABLE]
        near = harness.launches[planner["id"]].environment[FOLDER_VARIABLE]
        relayed = "api" not in json.loads(await anyio.Path(far, IDENTITY).read_text())
        async with page_of(kernel, worker["id"]) as page:
            listed = await ran(far)
            installed = await anyio.to_thread.run_sync(program, Path(far))
            shown = await ran(far, "view", "terminal")
            other = await ran(far, "view", "chat", "Planner")
            refused = await ran(far, "theme", "blue")
            renamed = await ran(far, "rename", "Remote", "build")
            foreign = claiming(far, near, tmp_path / "claiming")
            claimed = await ran(foreign, "theme", "dark")
        sessions = (await kernel.call("kernel.sessions.list"))["sessions"]
    names = {session["id"]: session["name"] for session in sessions}

    away = await ran(far, "view", "terminal", wait=AWAY)
    kept = await anyio.to_thread.run_sync(left, far)

    async with up() as where:
        await where.kernel.call("kernel.sessions.end", {"id": worker["id"]})

    assert listed.returncode == 0, listed.stderr
    assert "session <session>" in listed.stdout.splitlines()
    assert "    Values: Planner, Remote" in listed.stdout.splitlines()
    assert (installed.returncode, installed.stdout) == (0, listed.stdout), installed.stderr
    assert (shown.returncode, shown.stdout, shown.stderr) == (0, "Moved view.\n", "")
    assert (other.returncode, other.stdout) == (0, "Moved view.\n"), other.stderr
    assert [(m["op"], m["args"]["view"], m["args"]["session"]) for m in page.moves] == [
        ("view", "terminal", worker["id"]),
        ("view", "chat", planner["id"]),
    ]
    assert (refused.returncode, refused.stderr) == (
        command.REFUSED,
        "'blue' is not one of: system, light, dark\n",
    )
    assert renamed.stdout == "This session is now called 'Remote build'.\n", renamed.stderr
    assert names[worker["id"]] == "Remote build"
    if relayed:
        assert (claimed.returncode, claimed.stderr) == (
            command.REFUSED,
            "the message key is not this session's\n",
        )
        assert away.stderr.startswith(
            "this place cannot carry qoqpit-page now: the kernel did not answer through this "
            "machine's connection in 2s; the move may or may not have been made"
        )
    else:
        assert claimed.returncode == 0, claimed.stderr
        assert away.stderr.startswith("the kernel did not answer at http://127.0.0.1:")
    assert away.returncode == command.UNREACHABLE
    assert away.stdout == ""
    assert away.stderr.count("\n") == 1
    assert "kernel.pages.command" not in kept


async def test_an_agent_in_the_local_place_drives_its_page_at_the_kernels_address(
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
        async with kernel.running(), serving(kernel):
            yield Where(kernel, "local", str(work), str(near))

    with own_tmux(data):
        await drive(up, harness, tmp_path)


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


async def test_an_agent_over_ssh_drives_its_page_through_the_places_connection(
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
        async with kernel.running(), serving(kernel):
            yield Where(kernel, "ssh-test", str(remote.home), str(near))

    with own_tmux(data):
        await drive(up, harness, tmp_path)


async def test_an_agent_on_an_ona_machine_drives_its_page_through_the_places_connection(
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
        async with kernel.running(), serving(kernel):
            yield Where(kernel, place, str(home), str(near))

    with own_tmux(data):
        await drive(up, harness, tmp_path)
