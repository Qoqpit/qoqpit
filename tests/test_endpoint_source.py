"""The endpoint source: its check, and its key on the way to a harness's process in the
local place, shown nowhere else. A test proves where the key is by comparisons only."""

import json
import logging
import shutil
import subprocess
import sys
import time
from contextlib import _AsyncGeneratorContextManager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TextIO

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Capabilities, Running
from qoqpit.kernel.model_sources import MODEL_SOURCES, ModelSource
from qoqpit.kernel.places import (
    PLACES,
    Place,
    TerminalExistsError,
    TerminalNotFoundError,
    TerminalSpec,
)
from qoqpit.kernel.session_records import SESSIONS_FILE
from qoqpit.kernel.settings import SECRETS_FILE, SETTINGS_FILE
from qoqpit.testing.fake_harness import FakeHarness, FakeSession
from tests.model_sources import (
    KEY,
    answering_endpoint,
    closed_address,
    configure_endpoint,
    silent_endpoint,
)
from tests.places import own_tmux, socket_of
from tests.sessions import CHANGED, listed, received, refusal

pytestmark = pytest.mark.anyio

IN_A_TERMINAL = Capabilities(terminal=True, resume=True, reports_state=True)
STAND_IN = (
    'printf "%s\\n%s\\n%s\\n" "$QOQPIT_TEST_ADDRESS" "$QOQPIT_TEST_KEY" "$*" > received; exec cat'
)
"""A harness's program that writes what it received into its folder and waits."""


def stand_in() -> FakeHarness:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", STAND_IN, "stand-in"]
    return harness


def tmux_state(data: Path) -> str:
    """Everything tmux keeps of the environment of its sessions, and their commands."""
    socket = socket_of(data)
    names = tmux(socket, ["list-sessions", "-F", "#{session_name}"]).split()
    shown = [tmux(socket, ["show-environment", "-g"])]
    for name in names:
        shown.append(tmux(socket, ["show-environment", "-t", f"={name}"]))
        shown.append(tmux(socket, ["list-panes", "-t", f"={name}", "-F", "#{pane_start_command}"]))
    return "\n".join(shown)


def tmux(socket: Path, arguments: list[str]) -> str:
    program = shutil.which("tmux")
    assert program is not None
    done = subprocess.run(
        [program, "-u", "-S", socket.name, *arguments],
        cwd=socket.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout + done.stderr


def in_any_file(data: Path, text: str) -> bool:
    """Whether a file of the data directory but the settings' store of secrets holds `text`."""
    files = [path for path in data.rglob("*") if path.is_file() and path != data / SECRETS_FILE]
    return any(text.encode() in path.read_bytes() for path in files)


def in_any_command_line(text: str) -> bool:
    """Whether a process of this computer has `text` in its command line."""
    found = False
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            found = found or text.encode() in cmdline.read_bytes()
        except OSError:
            continue
    return found


def received_by(path: Path) -> list[str]:
    """The lines the stand-in wrote, once it has written them."""
    deadline = time.monotonic() + 5
    while not path.is_file() or path.read_text().count("\n") < 3:
        assert time.monotonic() < deadline, "the stand-in wrote nothing"
        time.sleep(0.05)
    return path.read_text().splitlines()


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="reads /proc")
async def test_the_key_reaches_only_the_harness_s_process(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    data, work = tmp_path / "data", tmp_path / "work"
    work.mkdir()
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", stand_in())
    with own_tmux(data), answering_endpoint() as address:
        async with kernel.running():
            await configure_endpoint(kernel, address, models="gateway-large=Gateway large")
            await kernel.settings.write("kernel.carryCredentials", value=False)
            watcher = Connection()
            kernel.events.subscribe(watcher, [CHANGED], None)
            params = {"harness": "fake", "place": "local", "folder": str(work)}
            params |= {"source": "endpoint", "model": "gateway-large"}
            session = await kernel.call("kernel.sessions.create", params)
            got = await anyio.to_thread.run_sync(received_by, work / "received")
            shown = [session, await listed(kernel), received(watcher)]
            shown += [await kernel.call("kernel.settings.list"), await kernel.call("rpc.discover")]
            in_tmux = KEY in tmux_state(data)
            in_files = in_any_file(data, KEY)
            in_command_lines = in_any_command_line(KEY)
            await kernel.call("kernel.sessions.end", {"id": session["id"]})

    kept = (data / SESSIONS_FILE).read_text()
    assert (got[0] == address, got[1] == KEY, "--model gateway-large" in got[2]) == (
        True,
        True,
        True,
    )
    assert (session["source"], session["model"]) == ("endpoint", "gateway-large")
    assert address in kept
    assert (in_tmux, in_files, in_command_lines) == (False, False, False)
    assert (KEY in json.dumps(shown), KEY in kept, KEY in caplog.text) == (False, False, False)


class FailingOnce(FakeHarness):
    """A harness whose first opening fails, after its terminal started."""

    def __init__(self) -> None:
        super().__init__(capabilities=IN_A_TERMINAL)
        self.program = ["sh", "-c", STAND_IN, "stand-in"]
        self.failures = 1

    def open(self, running: Running, place: Place) -> _AsyncGeneratorContextManager[FakeSession]:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("the harness could not open the session")
        return super().open(running, place)


async def test_a_start_that_fails_after_its_terminal_leaves_no_key_and_a_retry_works(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    data, work = tmp_path / "data", tmp_path / "work"
    work.mkdir()
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", FailingOnce())
    params = {"harness": "fake", "place": "local", "folder": str(work), "source": "endpoint"}
    with own_tmux(data), answering_endpoint() as address:
        async with kernel.running():
            await configure_endpoint(kernel, address)
            failed = await refusal(kernel, "kernel.sessions.create", params)
            after_failure = (KEY in tmux_state(data), in_any_file(data, KEY))
            (work / "received").unlink(missing_ok=True)
            session = await kernel.call("kernel.sessions.create", params)
            got = await anyio.to_thread.run_sync(received_by, work / "received")
            after_retry = (KEY in tmux_state(data), in_any_file(data, KEY))
            await kernel.call("kernel.sessions.end", {"id": session["id"]})

    assert failed.code == REFUSED
    assert (after_failure, after_retry) == ((False, False), (False, False))
    assert got[1] == KEY
    assert KEY not in caplog.text + json.dumps(failed.data)


def local_place(kernel: Kernel) -> Place:
    place: Place = kernel.contributions.of(PLACES)["local"].implementation
    return place


def pending(data: Path) -> list[Path]:
    """The files of secrets that wait for a terminal's command."""
    return sorted((socket_of(data).parent / "secrets").glob("*"))


async def test_the_local_place_removes_secrets_its_command_never_took(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with own_tmux(data):
        kernel = Kernel(data)
        await kernel.start()
        place = local_place(kernel)
        await place.start(TerminalSpec("taken", ["sh", "-c", "exec cat"]))
        with pytest.raises(TerminalExistsError):
            await place.start(TerminalSpec("taken", ["cat"], secrets={"QOQPIT_TEST_KEY": KEY}))
        after_refusal = in_any_file(data, KEY)
        hand_over = sys.modules[type(place).__module__]._hand_over  # noqa: SLF001 - the file a start writes
        await anyio.to_thread.run_sync(
            hand_over, socket_of(data).parent, "taken", {"QOQPIT_TEST_KEY": KEY}
        )
        await place.end("taken")

    assert (after_refusal, in_any_file(data, KEY)) == (False, False)


async def test_two_terminals_whose_names_begin_alike_keep_their_own_secrets(
    tmp_path: Path,
) -> None:
    data, work = tmp_path / "data", tmp_path / "work"
    work.mkdir()
    other = "synthetic-other-key-9876543210"
    writes = 'printf "%s\\n%s\\n%s\\n" "$QOQPIT_TEST_KEY" - - > received; exec cat'
    with own_tmux(data):
        kernel = Kernel(data)
        await kernel.start()
        place = local_place(kernel)
        spec = TerminalSpec("task", ["sh", "-c", writes], str(work))
        await place.start(replace(spec, secrets={"QOQPIT_TEST_KEY": KEY}))
        got = await anyio.to_thread.run_sync(received_by, work / "received")
        hand_over = sys.modules[type(place).__module__]._hand_over  # noqa: SLF001 - the file a start writes
        waiting = await anyio.to_thread.run_sync(
            hand_over, socket_of(data).parent, "task-2", {"QOQPIT_TEST_KEY": other}
        )
        await place.end("task")
        kept_after_the_other_end = waiting.is_file()
        with pytest.raises(TerminalNotFoundError):
            await place.end("task-2")

    assert (got[0] == KEY, kept_after_the_other_end, waiting.exists()) == (True, True, False)


async def test_a_start_that_fails_to_write_or_run_leaves_no_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"

    def half_written(secrets: dict[str, str], file: TextIO) -> None:
        file.write(json.dumps(secrets)[:12])
        raise OSError("no space left on the device")

    async def no_tmux(*_arguments: str) -> str:
        raise FileNotFoundError("tmux")

    with own_tmux(data):
        kernel = Kernel(data)
        await kernel.start()
        place = local_place(kernel)
        module = sys.modules[type(place).__module__]
        spec = TerminalSpec("task", ["cat"], secrets={"QOQPIT_TEST_KEY": KEY})
        with monkeypatch.context() as patched:
            patched.setattr(module, "json", SimpleNamespace(dump=half_written))
            with pytest.raises(OSError, match="no space"):
                await place.start(spec)
        after_writing = pending(data)
        with monkeypatch.context() as patched:
            patched.setattr(place, "_tmux", no_tmux)
            with pytest.raises(FileNotFoundError):
                await place.start(spec)
        after_running = pending(data)

    assert (after_writing, after_running) == ([], [])


async def endpoint_kernel(tmp_path: Path, address: str) -> tuple[Kernel, ModelSource]:
    kernel = Kernel(tmp_path)
    kernel.contributions.add(HARNESSES, "test", FakeHarness())
    await kernel.start()
    await configure_endpoint(kernel, address)
    return kernel, kernel.contributions.of(MODEL_SOURCES)["endpoint"].implementation


async def test_the_endpoint_package_keeps_existing_settings_across_restart(tmp_path: Path) -> None:
    address = "http://127.0.0.1:12345/v1"
    (tmp_path / SETTINGS_FILE).write_text(
        json.dumps(
            {"shared": {"endpoint-source.enabled": False, "endpoint-source.address": address}}
        )
    )
    (tmp_path / SECRETS_FILE).write_text(json.dumps({"endpoint-source.key": KEY}))
    kernel = Kernel(tmp_path)
    await kernel.start()
    id = {"id": "endpoint-source"}
    enabled = {"key": "endpoint-source.enabled"}
    assert (await kernel.call("kernel.settings.get", enabled))["value"] is False
    assert "endpoint" not in kernel.contributions.of(MODEL_SOURCES)

    assert (await kernel.call("kernel.plugins.enable", id))["state"] == "enabled"
    restarted = Kernel(tmp_path)
    await restarted.start()
    assert "endpoint" in restarted.contributions.of(MODEL_SOURCES)
    assert (await restarted.call("kernel.settings.get", enabled))["value"] is True
    kept = await restarted.call("kernel.settings.get", {"key": "endpoint-source.address"})
    assert kept["value"] == address
    secret = await restarted.call("kernel.settings.get", {"key": "endpoint-source.key"})
    assert secret["isSet"] is True
    assert secret["value"] is None


async def test_the_check_says_the_endpoint_is_reachable_only_when_it_answers(
    tmp_path: Path,
) -> None:
    with answering_endpoint() as address:
        kernel, source = await endpoint_kernel(tmp_path, address)
        answering = await source.check("fake", "local")
    await configure_endpoint(kernel, closed_address())
    closed = await source.check("fake", "local")
    refused = await refusal(kernel, "kernel.sessions.create", endpoint_session())

    assert (answering.usable, answering.reason) == (True, None)
    assert not closed.usable
    assert closed.reason is not None
    assert closed.reason.startswith("the endpoint cannot be reached: ")
    assert refused.code == REFUSED
    assert refused.data["reason"] == f"An endpoint with a key cannot be used: {closed.reason}"
    assert refused.data["source"] == "endpoint"


def endpoint_session() -> dict[str, str]:
    return {"harness": "fake", "place": "local", "folder": "/work", "source": "endpoint"}


async def test_a_silent_endpoint_is_given_up_in_time_while_the_kernel_answers_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with silent_endpoint() as address:
        kernel, source = await endpoint_kernel(tmp_path, address)
        monkeypatch.setattr(sys.modules[type(source).__module__], "TIMEOUT", 0.5)
        query = {"harness": "fake", "place": "local"}
        pinged: list[float] = []
        listing: dict[str, Any] = {}

        async def list_sources() -> None:
            listing.update(await kernel.call("kernel.modelSources.list", query))

        started = time.monotonic()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(list_sources)
            await anyio.sleep(0.1)
            await kernel.call("kernel.ping")
            pinged.append(time.monotonic() - started)
        finished = time.monotonic() - started

    endpoint = next(s for s in listing["sources"] if s["id"] == "endpoint")
    assert pinged[0] < 0.4
    assert 0.4 < finished < 3
    assert endpoint["usable"] is False
    assert "timed out" in endpoint["reason"]


async def test_the_endpoint_source_says_why_it_cannot_be_used(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    kernel.contributions.add(HARNESSES, "test", FakeHarness())
    await kernel.start()
    source = kernel.contributions.of(MODEL_SOURCES)["endpoint"].implementation

    async def setting(name: str, value: str) -> str | None:
        await kernel.call("kernel.settings.set", {"key": f"endpoint-source.{name}", "value": value})
        return (await source.check("fake", "local")).reason

    reasons = [(await source.check("fake", "local")).reason]
    reasons.append(await setting("address", "ftp://example.invalid"))
    reasons.append(await setting("address", "http://127.0.0.1:9/v1"))
    reasons.append(await setting("key", KEY))
    with answering_endpoint() as address:
        await configure_endpoint(kernel, address)
        elsewhere = await kernel.call(
            "kernel.modelSources.list", {"harness": "fake", "place": "elsewhere"}
        )
        reasons.append(next(s["reason"] for s in elsewhere["sources"] if s["id"] == "endpoint"))
        listed = await kernel.call(
            "kernel.modelSources.list", {"harness": "fake", "place": "local"}
        )

    assert reasons == [
        "no http or https address is set",
        "no http or https address is set",
        "no key is set",
        "the variables for the address and the key are not named",
        "the place cannot pass secrets only to the harness process",
    ]
    endpoint = next(s for s in listed["sources"] if s["id"] == "endpoint")
    assert endpoint["usable"] is True
    assert endpoint["models"] == [
        {"id": "fake-small", "name": "Fake small"},
        {"id": "fake-large", "name": "Fake large"},
    ]
