"""The agents' message command, run as a program against a kernel served in the test's
process with the fake harness, as the kernel installs it for a session."""

import http.client
import io
import json
import os
import re
import shlex
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from importlib.resources import files
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.message_envelopes import COMMAND, FOLDER_VARIABLE, IDENTITY
from qoqpit.kernel.message_records import message_launch
from qoqpit.remote import message_command as command
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, identity, place
from tests.page import Served, served
from tests.sessions import create

SOURCE = Path(str(files("qoqpit.remote").joinpath("message_command.py")))
KEPT_ID = "kept-message-1"


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[tuple[Served, FakePlace, dict[str, str]]]:
    """A served kernel with three sessions in the local place: Planner, Worker, Reviewer."""
    local, ids = place(), {}

    async def prepare(kernel: Kernel) -> None:
        for name in ("Planner", "Worker", "Reviewer"):
            ids[name] = (await create(kernel, place="local", name=name))["id"]

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving, local, ids


def installed(local: FakePlace, id: str, folder: Path, **changes: Any) -> Path:
    """The session's message folder as the kernel installed it, copied to `folder`, with
    its identity changed by `changes`."""
    prefix = f"{local.LAUNCHES}/{message_launch(id)}"
    assert local.files[f"{prefix}/{COMMAND}"].data == SOURCE.read_bytes()
    assert local.modes[f"{prefix}/{COMMAND}"] == 0o700
    assert local.modes[f"{prefix}/{IDENTITY}"] == 0o600
    identity = {**json.loads(local.files[f"{prefix}/{IDENTITY}"].data), **changes}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / IDENTITY).write_text(json.dumps(identity))
    return folder


def shell(**variables: str) -> dict[str, str]:
    """An agent's shell, with none of the test's own Qoqpit variables."""
    kept = {name: value for name, value in os.environ.items() if not name.startswith("QOQPIT")}
    return {**kept, **variables}


def program(
    folder: Path | None,
    *arguments: str,
    executable: Path = SOURCE,
    variable: str = FOLDER_VARIABLE,
) -> subprocess.CompletedProcess[str]:
    """The installed command, run as a program from an agent's shell."""
    assert executable.stat().st_mode & stat.S_IXUSR
    variables = {} if folder is None else {variable: str(folder)}
    return subprocess.run(
        [str(executable), *arguments],
        env=shell(**variables),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def run(folder: Path | None, *arguments: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """The command run in the test's process, as the program would run, so that its
    coverage is measured."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.dict(os.environ, {FOLDER_VARIABLE: str(folder or "")}),
        mock.patch.object(sys, "stdin", io.StringIO(stdin)),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        try:
            code = command.main(list(arguments))
        except SystemExit as stopped:
            code = int(stopped.code or 0)
    return subprocess.CompletedProcess(arguments, code, out.getvalue(), err.getvalue())


def answer(folder: Path, *arguments: str, stdin: str = "") -> Any:
    done = run(folder, *arguments, stdin=stdin)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def messages(serving: Served, session: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = serving.call("kernel.messages.list", {"session": session})[
        "messages"
    ]
    return found


def wait_delivered(serving: Served, session: str, count: int) -> list[dict[str, Any]]:
    deadline = time.monotonic() + 10
    while True:
        found = messages(serving, session)
        if sum(m["state"] in ("delivered", "read") for m in found) >= count:
            return found
        assert time.monotonic() < deadline, found
        time.sleep(0.02)


def test_a_fake_agent_writes_first_from_its_launch_instructions(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = ids["Planner"]
    assert serving.harness.session(planner).received == []
    environment = serving.harness.launches[planner].environment
    examples = [
        shlex.split(span) for span in re.findall(r"`([^`]+)`", environment["FAKE_INSTRUCTIONS"])
    ]
    (peers,) = [example for example in examples if example[1:] == ["peers"]]
    (send,) = [example for example in examples if example[1:] == ["send", "<session>", "<text>"]]
    assert peers[0] == send[0]
    variable, name = send[0].removeprefix("$").split("/")
    command_path = f"{environment[variable]}/{name}"
    folder = installed(local, planner, tmp_path / "planner")
    script = folder / name
    script.write_bytes(local.files[command_path].data)
    script.chmod(local.modes[command_path])

    def follow(action: str, *arguments: str) -> Any:
        done = program(folder, action, *arguments, executable=script, variable=variable)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    worker = next(peer for peer in follow(peers[1]) if peer["name"] == "Worker")
    text = "The synthetic build is ready."
    follow(send[1], worker["id"], text)
    (message,) = wait_delivered(serving, worker["id"], 1)
    (event,) = serving.call("kernel.sessions.chat", {"id": worker["id"]})["events"]
    assert message["sender"] == planner
    assert event["sender"] == {"kind": "session", "session": planner}
    assert event["text"].endswith(f"\n{text}")


def test_the_command_sends_as_its_session_and_its_messages_arrive_from_it(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    worker = installed(local, ids["Worker"], tmp_path / "worker")

    peers = json.loads(program(planner, "peers").stdout)
    sent = answer(planner, "send", "Worker", "Please", "check", "the", "build.")
    (kept,) = wait_delivered(serving, ids["Worker"], 1)
    (event,) = serving.call("kernel.sessions.chat", {"id": ids["Worker"]})["events"]
    inbox = answer(worker, "inbox")
    reply = answer(worker, "reply", sent["id"], "--file", str(_written(tmp_path, "Green.")))
    wait_delivered(serving, ids["Planner"], 2)
    read = answer(planner, "read", reply["id"])
    history = answer(worker, "history", "build")

    assert [peer["name"] for peer in peers] == ["Worker", "Reviewer"]
    assert (sent["sender"], sent["recipient"], sent["text"]) == (
        ids["Planner"],
        ids["Worker"],
        "Please check the build.",
    )
    assert kept["state"] == "delivered"
    assert event["sender"] == {"kind": "session", "session": ids["Planner"]}
    assert event["text"].endswith("\nPlease check the build.")
    assert [m["id"] for m in inbox] == [sent["id"]]
    assert (reply["recipient"], reply["replyTo"], reply["text"]) == (
        ids["Planner"],
        sent["id"],
        "Green.",
    )
    assert read["state"] == "read"
    assert [(m["id"], m["state"]) for m in history] == [(sent["id"], "read")]


def _written(folder: Path, text: str) -> Path:
    path = folder / "reply.txt"
    path.write_text(text)
    return path


def test_the_command_cannot_send_as_another_session(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    claims = installed(local, ids["Planner"], tmp_path / "claims", session=ids["Worker"])
    worker_key = json.loads(
        local.files[f"{local.LAUNCHES}/{message_launch(ids['Worker'])}/{IDENTITY}"].data
    )["key"]
    forged = installed(
        local, ids["Planner"], tmp_path / "forged", key=f"{ids['Worker']}.{'0' * 64}"
    )

    claimed = answer(claims, "send", ids["Reviewer"], "-", stdin="Who am I?")
    option = run(claims, "send", "--from", ids["Worker"], ids["Reviewer"], "Hi.")
    refused = run(forged, "send", ids["Reviewer"], "Hi.")
    (kept,) = messages(serving, ids["Reviewer"])

    assert claimed["sender"] == kept["sender"] == ids["Planner"]
    assert option.returncode == 2
    assert "unrecognized arguments: --from" in option.stderr
    assert refused.returncode == 1
    assert refused.stderr == "qoqpit-message: refused: the message key names no session\n"
    assert worker_key not in refused.stdout + refused.stderr + option.stderr


def test_the_command_tells_why_it_sends_nothing(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    serving.call(
        "kernel.sessions.create",
        {"harness": "fake", "place": "local", "folder": "/work", "name": "Worker"},
    )

    textless = run(planner, "send", ids["Worker"])
    unread = run(planner, "send", ids["Worker"], "--file", str(tmp_path / "none.txt"))
    twice = run(planner, "send", "Worker", "Hi.")

    assert textless.returncode == unread.returncode == twice.returncode == 2
    assert "give the text, - to read it from standard input, or --file" in textless.stderr
    assert "none.txt" in unread.stderr
    assert twice.stderr == "qoqpit-message: 2 sessions are named 'Worker': give its id\n"
    assert messages(serving, ids["Worker"]) == []


def test_the_command_sets_shows_and_turns_off_its_own_sessions_wake(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")

    woken = answer(planner, "wake", "30,0", "Look", "at", "the", "build.")
    info = serving.call("kernel.sessions.get", {"id": ids["Planner"]})
    others = serving.call("kernel.sessions.get", {"id": ids["Worker"]})
    shown = answer(planner, "wake")
    from_file = answer(planner, "wake", "15", "--file", str(_written(tmp_path, "From a file.")))
    off = answer(planner, "wake", "off")
    after = answer(planner, "wake")
    wrong = [run(planner, "wake", minutes, "Hi.") for minutes in ("half", "60", "5,")]
    textless = run(planner, "wake", "5")

    assert woken["session"] == ids["Planner"]
    assert (woken["wake"]["minutes"], woken["wake"]["text"]) == ([0, 30], "Look at the build.")
    assert (info["wake"]["minutes"], info["wake"]["text"]) == ([0, 30], "Look at the build.")
    assert "wake" not in others
    assert shown == woken
    assert (from_file["wake"]["minutes"], from_file["wake"]["text"]) == ([15], "From a file.")
    assert off == after == {"session": ids["Planner"], "wake": None}
    assert [done.returncode for done in wrong] == [2, 2, 2]
    assert all("give minutes of the hour from 0 to 59" in done.stderr for done in wrong)
    assert textless.returncode == 2
    assert "give the text" in textless.stderr


@contextmanager
def losing_answers(port: int, *lost: int) -> Iterator[int]:
    """A proxy to the kernel that passes every request on and loses the answers to the
    requests numbered `lost`, from 1, as a connection that breaks after the kernel took
    the request would."""
    listener = socket.create_server(("127.0.0.1", 0))
    answered = [0]

    def handle(connection: socket.socket) -> None:
        with connection, connection.makefile("rb") as reader:
            head = b"".join(iter(reader.readline, b"\r\n"))
            length = next(
                int(line.split(b":")[1])
                for line in head.split(b"\r\n")
                if line.lower().startswith(b"content-length")
            )
            body = reader.read(length)
            upstream = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                upstream.request("POST", "/api/v1", body, {"Content-Type": "application/json"})
                reply = upstream.getresponse().read()
            finally:
                upstream.close()
            answered[0] += 1
            if answered[0] not in lost:
                connection.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(reply)}\r\nConnection: close\r\n\r\n".encode()
                    + reply
                )

    def serve() -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            handle(connection)

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield listener.getsockname()[1]
    finally:
        listener.close()


def test_a_send_whose_answer_was_lost_is_retried_with_its_id_and_kept_once(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    with losing_answers(serving.port, 2) as port:
        flaky = installed(
            local, ids["Planner"], tmp_path / "flaky", api=f"http://127.0.0.1:{port}/api/v1"
        )
        sent = answer(flaky, "send", ids["Worker"], "Deploy when green.")
    kept = wait_delivered(serving, ids["Worker"], 1)

    assert [(m["id"], m["text"], m["offers"]) for m in kept] == [
        (sent["id"], "Deploy when green.", 1)
    ]
    (event,) = serving.call("kernel.sessions.chat", {"id": ids["Worker"]})["events"]
    assert event["text"].endswith("\nDeploy when green.")


def test_a_send_whose_answers_were_all_lost_is_told_with_the_id_to_send_it_once(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    with losing_answers(serving.port, 2, 3, 4, 5) as port:
        flaky = installed(
            local, ids["Planner"], tmp_path / "flaky", api=f"http://127.0.0.1:{port}/api/v1"
        )
        lost = run(flaky, "send", "Worker", "Hi.", "--id", "lost-message-1")
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    again = answer(planner, "send", "Worker", "Hi.", "--id", "lost-message-1")
    other = run(planner, "send", "Worker", "Bye.", "--id", "lost-message-1")
    kept = wait_delivered(serving, ids["Worker"], 1)

    assert lost.returncode == 3
    assert "the kernel did not answer" in lost.stderr
    assert "run the command again with --id lost-message-1 to send it once" in lost.stderr
    assert again["id"] == "lost-message-1"
    assert [(m["id"], m["text"]) for m in kept] == [("lost-message-1", "Hi.")]
    assert (other.returncode, other.stderr) == (
        1,
        "qoqpit-message: refused: the id names another message\n",
    )


def test_a_kernel_that_is_not_there_is_told_and_nothing_is_sent(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    _serving, local, ids = kernel
    closed = installed(
        local, ids["Planner"], tmp_path / "closed", api=f"http://127.0.0.1:{free_port()}/api/v1"
    )

    gone = run(closed, "peers")
    empty = run(closed, "send", ids["Worker"])

    assert gone.returncode == 3
    assert "the kernel did not answer" in gone.stderr
    assert empty.returncode == 2
    assert "give the text" in empty.stderr


def test_a_send_the_kernel_does_not_answer_is_kept_and_given_once_when_it_is_back(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    found = identity(local, ids["Planner"])
    outbox, answers = tmp_path / "outbox", tmp_path / "answers"
    outbox.mkdir()
    answers.mkdir()
    closed = installed(
        local,
        ids["Planner"],
        tmp_path / "closed",
        api=f"http://127.0.0.1:{free_port()}/api/v1",
        outbox=str(outbox),
        answers=str(answers),
    )

    kept = answer(closed, "send", ids["Worker"], "Deploy when green.", "--id", KEPT_ID)
    left = (outbox / command.OUTBOX).read_bytes()
    local.append_file(f"{found['outbox']}/{command.OUTBOX}", left)
    given = wait_delivered(serving, ids["Worker"], 1)
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    again = answer(planner, "send", ids["Worker"], "Deploy when green.", "--id", KEPT_ID)
    (answers / command.DONE).write_bytes(local.files[f"{found['answers']}/{command.DONE}"].data)
    later = answer(closed, "read", given[0]["id"])

    assert (kept["id"], kept["state"]) == (KEPT_ID, "kept")
    assert kept["note"] == (
        f"Connection unavailable. Message kept on {socket.gethostname()} for delivery "
        f"(id {KEPT_ID}). It is sent once when the connection is back."
    )
    assert stat.S_IMODE((outbox / command.OUTBOX).stat().st_mode) == 0o600
    assert [(m["id"], m["text"]) for m in given] == [(KEPT_ID, "Deploy when green.")]
    assert again["id"] == KEPT_ID
    assert len(messages(serving, ids["Worker"])) == 1
    assert later["state"] == "kept"
    assert later["note"].startswith("Connection unavailable. Request kept on ")
    (line,) = (outbox / command.OUTBOX).read_text().splitlines()
    assert json.loads(line)["method"] == "kernel.messages.read"


def test_the_command_outside_a_session_says_why(tmp_path: Path) -> None:
    unset = program(None, "peers")
    empty = run(None, "peers")
    missing = run(tmp_path / "nowhere", "peers")
    (tmp_path / "early").mkdir()
    (tmp_path / "early" / IDENTITY).write_text(
        json.dumps({"session": "s", "key": "k", "api": None})
    )
    early = run(tmp_path / "early", "inbox")

    assert unset.returncode == empty.returncode == missing.returncode == early.returncode == 2
    assert f"${FOLDER_VARIABLE} is not set" in unset.stderr
    assert empty.stderr == unset.stderr
    assert "this session's identity cannot be read" in missing.stderr
    assert "the kernel's address is not known yet" in early.stderr
