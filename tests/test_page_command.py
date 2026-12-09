"""The agents' page command, run as a program against a kernel served in the test's process
with the fake harness, as the kernel installs it for a session beside the message command,
with a page that is a connection of its own in the kernel."""

import asyncio
import io
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from importlib.resources import files
from pathlib import Path
from typing import Any, get_args
from unittest import mock

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.page_command_records import COMMAND, INSTRUCTIONS, PageOp
from qoqpit.remote import page_command as command
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, place
from tests.page import Served, served
from tests.sessions import create
from tests.test_note_command import installed
from tests.test_note_command import program as note_program
from tests.test_pages import FakePage

SOURCE = Path(str(files("qoqpit.remote").joinpath("page_command.py")))


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[tuple[Served, FakePlace, dict[str, str]]]:
    """A served kernel with two sessions in the local place: Release notes and Build checks."""
    local, ids = place(), {}

    async def prepare(kernel: Kernel) -> None:
        for name in ("Release notes", "Build checks"):
            ids[name] = (await create(kernel, place="local", name=name))["id"]

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving, local, ids


class Pages:
    """Pages opened in the served kernel, each answering the moves it is offered, until the
    test ends."""

    def __init__(self, serving: Served) -> None:
        self.serving = serving
        self.tasks: list[asyncio.Task[None]] = []

    def open(self, session: str, said: str = "Done.") -> FakePage:
        async def opened() -> FakePage:
            assert self.serving.kernel is not None
            page = FakePage(self.serving.kernel, lambda _move: (True, said))
            await page.show(session)
            self.tasks.append(asyncio.get_running_loop().create_task(page.serve()))
            return page

        page: FakePage = self.serving.run(opened)
        return page

    def close(self) -> None:
        async def closed() -> None:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)

        self.serving.run(closed)


@pytest.fixture
def pages(kernel: tuple[Served, FakePlace, dict[str, str]]) -> Iterator[Pages]:
    opened = Pages(kernel[0])
    yield opened
    opened.close()


def run(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """The command run in the test's process, as the program would run, so that its
    coverage is measured."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.dict(os.environ, {FOLDER_VARIABLE: str(folder)}),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = command.main(list(arguments))
    return subprocess.CompletedProcess(arguments, code, out.getvalue(), err.getvalue())


def folder_of(local: FakePlace, id: str, folder: Path) -> Path:
    """The session's command folder as the kernel installed it, with the page command."""
    folder = installed(local, id, folder)
    script = folder / COMMAND
    script.write_bytes(local.files[f"{local.LAUNCHES}/{message_launch(id)}/{COMMAND}"].data)
    script.chmod(0o700)
    return folder


def program(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """The installed page command, run as a program from an agent's shell."""
    return note_program(folder, *arguments, name=COMMAND)


def test_a_fake_agent_finds_the_page_command_in_its_launch_instructions(
    kernel: tuple[Served, FakePlace, dict[str, str]], pages: Pages, tmp_path: Path
) -> None:
    serving, local, ids = kernel
    me = ids["Release notes"]
    environment = serving.harness.launches[me].environment
    instructions = environment["FAKE_INSTRUCTIONS"]
    assert INSTRUCTIONS in instructions
    used = re.search(r'`"\$([A-Z_]+)/(qoqpit-page)"`', instructions)
    assert used is not None
    variable, name = used.groups()
    installed_path = f"{environment[variable]}/{name}"
    assert name == COMMAND
    assert local.files[installed_path].data == SOURCE.read_bytes()
    assert local.modes[installed_path] == 0o700
    folder = folder_of(local, me, tmp_path / "release")
    page = pages.open(me, "Release notes shows terminal now.")

    done = program(folder, "view", "terminal")

    assert (done.returncode, done.stdout, done.stderr) == (
        0,
        "Release notes shows terminal now.\n",
        "",
    )
    assert [(m["op"], m["args"]["view"]) for m in page.moves] == [("view", "terminal")]


def test_alone_it_lists_the_operations_and_the_values_they_take(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    _, local, ids = kernel
    folder = folder_of(local, ids["Release notes"], tmp_path / "release")

    listed = run(folder)

    assert listed.returncode == 0, listed.stderr
    lines = listed.stdout.splitlines()
    assert lines[:3] == [
        "session <session>",
        "    Show a session.",
        "    Values: Release notes, Build checks",
    ]
    assert "view chat|terminal|both|note [<session>]" in lines
    assert "theme system|light|dark" in lines
    assert "terminal" in lines
    assert "rename <new name>" in lines
    assert run(folder, "--help").stdout == listed.stdout
    assert set(command.OPERATIONS) == set(get_args(PageOp))


def test_with_no_page_of_the_session_it_fails_and_says_nothing_was_opened(
    kernel: tuple[Served, FakePlace, dict[str, str]], pages: Pages, tmp_path: Path
) -> None:
    _, local, ids = kernel
    folder = folder_of(local, ids["Release notes"], tmp_path / "release")
    elsewhere = pages.open(ids["Build checks"])

    done = program(folder, "terminal")

    assert done.returncode == command.REFUSED
    assert done.stdout == ""
    assert done.stderr == (
        "No page accepted the move. No page shows Release notes now. Nothing was opened.\n"
    )
    assert elsewhere.moves == []


def test_it_names_a_session_after_a_view_and_takes_several_words_as_one_value(
    kernel: tuple[Served, FakePlace, dict[str, str]], pages: Pages, tmp_path: Path
) -> None:
    serving, local, ids = kernel
    me = ids["Release notes"]
    folder = folder_of(local, me, tmp_path / "release")
    page = pages.open(me)

    shown = run(folder, "view", "chat", "Build", "checks")
    moved = run(folder, "session", "Build", "checks")
    renamed = run(folder, "rename", "Release", "4.2", "notes")
    theme = run(folder, "theme", "dark")

    assert [done.returncode for done in (shown, moved, renamed, theme)] == [0, 0, 0, 0]
    assert [(m["op"], m["args"]["session"]) for m in page.moves] == [
        ("view", ids["Build checks"]),
        ("session", ids["Build checks"]),
    ]
    assert renamed.stdout == "This session is now called 'Release 4.2 notes'.\n"
    assert theme.stdout == "The theme is now dark on every page.\n"
    names = {s["id"]: s["name"] for s in serving.call("kernel.sessions.list")["sessions"]}
    assert names == {me: "Release 4.2 notes", ids["Build checks"]: "Build checks"}


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (("end",), "there is no operation 'end': run qoqpit-page alone to list them"),
        (("terminal", "here"), "terminal takes nothing after it"),
    ],
)
def test_an_operation_it_does_not_have_is_refused_before_the_kernel_is_asked(
    kernel: tuple[Served, FakePlace, dict[str, str]],
    tmp_path: Path,
    arguments: tuple[str, ...],
    said: str,
) -> None:
    _, local, ids = kernel
    folder = folder_of(local, ids["Release notes"], tmp_path / "release")

    done = run(folder, *arguments)

    assert (done.returncode, done.stderr) == (command.USAGE, f"{said}\n")


def test_a_refusal_is_said_as_the_kernel_words_it(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    _, local, ids = kernel
    folder = folder_of(local, ids["Release notes"], tmp_path / "release")

    done = run(folder, "theme", "blue")

    assert (done.returncode, done.stderr) == (
        command.REFUSED,
        "'blue' is not one of: system, light, dark\n",
    )


def test_it_says_when_it_cannot_reach_the_kernel_or_runs_outside_a_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "gone"
    folder.mkdir()
    (folder / "identity.json").write_text(
        f'{{"session": "s1", "key": "k", "api": "http://127.0.0.1:{free_port()}/api/v1"}}'
    )
    monkeypatch.setattr(command, "RETRIES", ())

    gone = run(folder, "theme", "dark")
    outside = run(tmp_path / "nowhere", "theme", "dark")

    assert gone.returncode == command.UNREACHABLE
    assert "the move may or may not have been made" in gone.stderr
    assert outside.returncode == command.USAGE
    assert outside.stderr.startswith("this session's identity cannot be read")


def test_only_a_connection_never_made_is_tried_again() -> None:
    assert command.unreached(ConnectionRefusedError())
    assert command.unreached(urllib.error.URLError(ConnectionRefusedError()))
    assert not command.unreached(TimeoutError())
    assert not command.unreached(urllib.error.URLError(TimeoutError()))


def outbox_folder(folder: Path) -> Path:
    """A session's command folder with an outbox and answers but no address of the kernel,
    as the kernel installs it in a place other than the local one."""
    for name in ("outbox", "answers"):
        (folder / name).mkdir(parents=True)
    identity = {
        "session": "s1",
        "key": "k",
        "outbox": str(folder / "outbox"),
        "answers": str(folder / "answers"),
    }
    (folder / "identity.json").write_text(json.dumps(identity))
    return folder


def answering_requests(folder: Path, answer: dict[str, Any]) -> threading.Thread:
    """A relay that answers the first request left in the outbox with `answer`."""

    def relay() -> None:
        outbox = folder / "outbox" / "outbox.jsonl"
        deadline = time.monotonic() + 10
        while not outbox.exists() or not outbox.read_text():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        id = json.loads(outbox.read_text().splitlines()[0])["id"]
        (folder / "answers" / f"{id}.json").write_text(json.dumps(answer))

    thread = threading.Thread(target=relay, daemon=True)
    thread.start()
    return thread


def test_without_an_address_or_an_outbox_the_place_says_in_one_line_it_cannot_carry_it(
    tmp_path: Path,
) -> None:
    (tmp_path / "identity.json").write_text('{"session": "s1", "key": "k"}')

    done = run(tmp_path, "view", "terminal")

    assert (done.returncode, done.stdout, done.stderr) == (
        command.UNREACHABLE,
        "",
        (
            "this place cannot carry qoqpit-page: the kernel gave this session neither its "
            "address nor an outbox\n"
        ),
    )


def test_a_move_the_places_connection_does_not_answer_is_taken_back_and_said_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = outbox_folder(tmp_path / "far")
    monkeypatch.setattr(command, "WAIT", 1.0)

    done = run(folder, "view", "terminal")

    assert (done.returncode, done.stdout) == (command.UNREACHABLE, "")
    assert done.stderr == (
        "this place cannot carry qoqpit-page now: the kernel did not answer through this "
        "machine's connection in 1s; the move may or may not have been made\n"
    )
    assert (folder / "outbox" / "outbox.jsonl").read_text() == ""


def test_a_relay_that_does_not_take_the_page_command_is_said_in_one_line(tmp_path: Path) -> None:
    folder = outbox_folder(tmp_path / "far")
    relay = answering_requests(folder, {"error": {"code": -32601, "message": "Method not found"}})

    done = run(folder, "theme", "dark")
    relay.join()

    assert (done.returncode, done.stderr) == (
        command.UNREACHABLE,
        (
            "this place cannot carry qoqpit-page: the kernel does not take "
            "kernel.pages.command from it\n"
        ),
    )


def test_the_installed_program_leaves_its_request_through_the_message_command_beside_it(
    tmp_path: Path,
) -> None:
    folder = outbox_folder(tmp_path / "far")
    for name, module in (("qoqpit-message", "message_command.py"), (COMMAND, "page_command.py")):
        script = folder / name
        script.write_bytes(files("qoqpit.remote").joinpath(module).read_bytes())
        script.chmod(0o700)
    relay = answering_requests(folder, {"result": {"said": "Moved view.", "pages": 1}})

    done = program(folder, "view", "terminal")
    relay.join()

    assert (done.returncode, done.stdout, done.stderr) == (0, "Moved view.\n", "")
    request = json.loads((folder / "outbox" / "outbox.jsonl").read_text())
    assert (request["method"], request["params"]) == (
        "kernel.pages.command",
        {"key": "k", "op": "view", "value": "terminal"},
    )
    assert not list(folder.rglob("__pycache__"))
