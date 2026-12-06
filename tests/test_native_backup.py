"""A copied conversation can remember something from its native history after a reset."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.places import PLACES, PlaceUnreachableError, TerminalNotFoundError
from tests import codex, copilot_stand_in
from tests.copy_support import BACKUP, git, repository
from tests.kernel import Kernel, free_port, wait_until_listening
from tests.native_memory import KEPT, RECALL, REMEMBER, remembered
from tests.places import socket_of
from tests.ssh_place import ALIAS, SETTING, computer, connected, force_shell, script

FIXTURE = "native-fixture"
PASSPHRASE = b"synthetic native backup phrase"
CHECKOUT = Path(__file__).parents[1]
MEMORY = Path(__file__).with_name("native_memory.py")
NATIVE_FILES = {
    "claude-code": ".claude/projects/*/{id}.jsonl",
    "codex": ".codex/sessions/*/*/*/rollout-*-{id}.jsonl",
    "copilot": ".copilot/session-state/{id}/events.jsonl",
}


@dataclass(frozen=True)
class NativeRun:
    harness: str = FIXTURE
    ssh: bool = False
    folder: Path | None = None
    wait_ready: bool = True
    native_history: bool = True


@contextmanager
def _serve(
    root: Path,
    restore: Path | None = None,
    *,
    run: NativeRun = NativeRun(),
    passphrase: bytes | None = PASSPHRASE,
) -> Iterator[Kernel]:
    home, data = root / "home", root / "data"
    home.mkdir(parents=True)
    port = free_port()
    environment = {
        name: os.environ[name]
        for name in ("PATH", "LANG", "COVERAGE_PROCESS_CONFIG")
        if name in os.environ
    }
    environment.update(
        HOME=str(home),
        QOQPIT_HOME=str(data),
        PYTHONPATH=f"{CHECKOUT / 'src'}{os.pathsep}{CHECKOUT}",
        QOQPIT_NATIVE_HARNESS=run.harness,
        QOQPIT_NATIVE_PLACE="ssh-place" if run.ssh else "local-place",
        QOQPIT_NATIVE_FIXTURE=str(MEMORY),
        QOQPIT_NATIVE_HISTORY=str(run.native_history),
    )
    if run.harness != FIXTURE:
        programs = _programs(root, run.harness, home, run.folder)
        environment["PATH"] = f"{programs}{os.pathsep}{environment['PATH']}"
    if run.ssh and restore is None:
        data.mkdir()
        hosts = json.dumps([{"id": "test", "name": "Private fixture", "host": ALIAS}])
        (data / "settings.json").write_text(json.dumps({"shared": {SETTING: hosts}}))
    arguments = [sys.executable, "-m", "tests.native_backup_launch", "serve", "--port", str(port)]
    if restore is not None:
        arguments += ["--restore-from", str(restore)]
    if passphrase is not None:
        arguments.append("--copy-passphrase-stdin")
    log = root / "kernel.log"
    with log.open("wb") as stream:
        process = subprocess.Popen(
            arguments,
            cwd=root,
            env=environment,
            stdin=subprocess.PIPE if passphrase is not None else subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
        kernel = Kernel(process, port, home, data, log)
        try:
            if process.stdin is not None and passphrase is not None:
                process.stdin.write(passphrase + b"\n")
                process.stdin.close()
            if run.wait_ready:
                wait_until_listening(kernel)
            yield kernel
        finally:
            if process.poll() is None:
                kernel.stop()
            if run.harness != FIXTURE and not run.ssh:
                _stop_local(data, environment)


def _programs(root: Path, harness: str, home: Path, folder: Path | None) -> Path:
    programs = root / "bin"
    programs.mkdir()
    if harness == "claude-code":
        fixture = Path(__file__).with_name("claude_stand_in.py")
        script(programs / "claude", f'exec {shlex.join([sys.executable, "-I", str(fixture)])} "$@"')
        trust = {"projects": {str(folder): {"hasTrustDialogAccepted": True}}}
        (home / ".claude.json").write_text(json.dumps(trust))
    elif harness == "codex":
        codex.stand_in(programs)
    else:
        copilot_stand_in.stand_in(programs)
    return programs


def _stop_local(data: Path, environment: dict[str, str]) -> None:
    socket = socket_of(data)
    if socket.is_socket():
        pid = _tmux(socket, environment, "display-message", "-p", "#{pid}").strip()
        if pid.isdigit():
            with suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGTERM)


def _tmux(socket: Path, environment: dict[str, str], *arguments: str) -> bytes:
    tmux = shutil.which("tmux", path=environment["PATH"])
    assert tmux is not None
    return subprocess.run(
        [tmux, "-u", "-S", socket.name, *arguments],
        cwd=socket.parent,
        env=environment,
        capture_output=True,
        check=False,
    ).stdout


def _call(kernel: Kernel, name: str, **params: Any) -> Any:
    reply = kernel.call(f"kernel.{name}", params)
    assert "result" in reply, reply
    return reply["result"]


def _ask(kernel: Kernel, session: str, prompt: str, reply: str) -> None:
    _call(kernel, "sessions.send", id=session, text=prompt)
    deadline = time.monotonic() + 10
    while True:
        events = _call(kernel, "sessions.chat", id=session)["events"]
        if any(event["text"] == reply for event in events):
            return
        assert time.monotonic() < deadline, "the answer did not arrive"
        time.sleep(0.03)


async def _saved_files(remote: Path) -> list[str]:
    result = await git(remote, "ls-tree", "-r", "--name-only", BACKUP, check=False)
    return result.stdout.decode().splitlines() if not result.returncode else []


def _save(kernel: Kernel, remote: Path, sessions: list[str]) -> None:
    _call(kernel, "settings.set", key="git-copy.repository", value=str(remote))
    wanted = {"data/settings.json"}
    wanted.update(f"data/private-copy-v1/native-history/{session}.json" for session in sessions)
    deadline = time.monotonic() + 10
    while not wanted <= set(anyio.run(_saved_files, remote)):
        assert time.monotonic() < deadline, "the native histories did not reach Git"
        time.sleep(0.03)


def _record(home: Path, conversation: str) -> dict[str, Any]:
    value: dict[str, Any] = json.loads((home / FIXTURE / f"{conversation}.json").read_bytes())
    return value


def _resume_and_recall(kernel: Kernel, session: dict[str, str], marker: str) -> None:
    resumed = _call(kernel, "sessions.resume", id=session["id"])
    assert resumed["conversation"] == session["conversation"]
    _ask(kernel, session["id"], RECALL, marker)
    native = _record(kernel.home, session["conversation"])
    assert native["conversation"] == session["conversation"]
    assert native["turns"] == [[REMEMBER, KEPT], [RECALL, marker]]


def test_native_context_survives_copy_restore_and_normal_resume(tmp_path: Path) -> None:
    remote = anyio.run(repository, tmp_path)
    with _serve(tmp_path / "before") as source:
        params = {"harness": FIXTURE, "place": FIXTURE, "folder": str(tmp_path)}
        first = _call(source, "sessions.create", **params)
        neighbour = _call(source, "sessions.create", **params)
        missing = _call(source, "sessions.create", **params)
        for session in (first, neighbour):
            _ask(source, session["id"], REMEMBER, KEPT)
        first_marker = _record(source.home, first["conversation"])["marker"]
        neighbour_marker = _record(source.home, neighbour["conversation"])["marker"]
        assert first_marker != neighbour_marker
        _save(source, remote, [first["id"], neighbour["id"]])
        for session, marker in ((first, first_marker), (neighbour, neighbour_marker)):
            chat = f"{BACKUP}:data/chats/{session['id']}.jsonl"
            assert marker.encode() not in anyio.run(git, remote, "show", chat).stdout
    shutil.rmtree(source.home / FIXTURE)

    with _serve(tmp_path / "after", remote) as restored:
        assert restored.home != source.home
        assert not (restored.home / FIXTURE).exists()
        _resume_and_recall(restored, first, first_marker)
        assert not (restored.home / FIXTURE / f"{neighbour['conversation']}.json").exists()
        _resume_and_recall(restored, neighbour, neighbour_marker)

        launches = restored.home / FIXTURE / "launches.jsonl"
        attempts = launches.read_bytes()
        refused = restored.call("kernel.sessions.resume", {"id": missing["id"]})
        assert "native conversation history is missing" in json.dumps(refused["error"])
        assert launches.read_bytes() == attempts
        assert _call(restored, "sessions.get", id=missing["id"])["state"] == "interrupted"


def test_restored_history_can_be_copied_before_the_conversation_is_resumed(tmp_path: Path) -> None:
    remote = anyio.run(repository, tmp_path)
    destination = tmp_path / "destination"
    destination.mkdir()
    other_remote = anyio.run(repository, destination)
    with _serve(tmp_path / "before") as source:
        session = _call(source, "sessions.create", place=FIXTURE, harness=FIXTURE, folder=".")
        _ask(source, session["id"], REMEMBER, KEPT)
        marker = _record(source.home, session["conversation"])["marker"]
        _save(source, remote, [session["id"]])

    with _serve(tmp_path / "intermediate", remote) as restored:
        assert not (restored.home / FIXTURE).exists()
        _save(restored, other_remote, [session["id"]])
        assert not (restored.home / FIXTURE).exists()

    with _serve(tmp_path / "after", other_remote) as restored:
        _call(restored, "settings.set", key="git-copy.repository", value="")
        archive = restored.data / "native-history" / f"{session['id']}.json"
        saved = archive.read_bytes()
        altered = json.loads(saved)
        for contents, message in (
            (
                {**altered, "identity": {**altered["identity"], "conversation": str(uuid4())}},
                "belongs to another conversation",
            ),
            ({**altered, "files": {}}, "contains no conversation files"),
            ({**altered, "files": {"history.json": "!"}}, "could not be read"),
        ):
            archive.write_text(json.dumps(contents))
            refused = restored.call("kernel.sessions.resume", {"id": session["id"]})
            assert message in json.dumps(refused["error"])
            assert not (restored.home / FIXTURE).exists()

        archive.write_bytes(saved)
        _resume_and_recall(restored, session, marker)


def _native_file(home: Path, harness: str, conversation: str) -> Path:
    [path] = home.glob(NATIVE_FILES[harness].replace("{id}", conversation))
    return path


def _real_copy(
    kernel: Kernel, remote: Path, harness: str, place: str, work: Path
) -> tuple[dict[str, str], str, bytes]:
    folder, home = (str(work), kernel.home) if place == "local" else (".", work)
    session = _call(kernel, "sessions.create", place=place, folder=folder, harness=harness)
    _ask(kernel, session["id"], REMEMBER, KEPT)
    session = _call(kernel, "sessions.get", id=session["id"])
    native = _native_file(home, harness, session["conversation"])
    marker = remembered(native)
    earlier = native.read_bytes()
    _save(kernel, remote, [session["id"]])
    chat_path = f"{BACKUP}:data/chats/{session['id']}.jsonl"
    assert marker.encode() not in anyio.run(git, remote, "show", chat_path).stdout
    return session, marker, earlier


def _real_recall(
    kernel: Kernel, harness: str, home: Path, saved: tuple[dict[str, str], str, bytes]
) -> None:
    session, marker, earlier = saved
    restored = _call(kernel, "sessions.resume", id=session["id"])
    assert restored["conversation"] == session["conversation"]
    _ask(kernel, session["id"], RECALL, marker)
    native = _native_file(home, harness, session["conversation"])
    entire = native.read_bytes()
    assert entire.startswith(earlier)
    added = entire[len(earlier) :]
    assert RECALL.encode() in added
    assert marker.encode() in added


@pytest.mark.usefixtures("measure_plugin_launchers")
@pytest.mark.parametrize("harness", sorted(NATIVE_FILES))
def test_local_harness_resumes_using_its_native_log(tmp_path: Path, harness: str) -> None:
    remote = anyio.run(repository, tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    run = NativeRun(harness=harness, folder=work)
    with _serve(tmp_path / "before", run=run) as source:
        saved = _real_copy(source, remote, harness, "local", work)
    shutil.rmtree(source.home / NATIVE_FILES[harness].split("/", 1)[0])
    with _serve(tmp_path / "after", remote, run=run) as restored:
        assert not list(restored.home.glob(NATIVE_FILES[harness].replace("{id}", "*")))
        _real_recall(restored, harness, restored.home, saved)


def test_copilot_resumes_on_a_new_ssh_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remote = anyio.run(repository, tmp_path)
    harness = "copilot"
    run = NativeRun(harness=harness, ssh=True)
    for phase in ("old-machine", "new-machine"):
        (tmp_path / phase).mkdir()

    @contextmanager
    def server(phase: str) -> Iterator[Path]:
        location = tmp_path / phase
        with monkeypatch.context() as patch, computer(location, patch) as machine:
            copilot_stand_in.stand_in(machine.bin)
            force_shell(
                location / "forced",
                machine.home,
                f"{machine.bin}:{os.defpath}",
                f"QOQPIT_NATIVE_FIXTURE={MEMORY}",
            )
            yield machine.home

    with (
        server("old-machine") as home,
        _serve(tmp_path / "before", run=run) as source,
    ):
        saved = _real_copy(source, remote, harness, "ssh-test", home)
    shutil.rmtree(home / ".copilot")
    with (
        server("new-machine") as fresh,
        _serve(tmp_path / "after", remote, run=run) as restored,
    ):
        assert fresh != home
        assert not (fresh / ".copilot" / "session-state").exists()
        _real_recall(restored, harness, fresh, saved)


@pytest.mark.anyio
async def test_ssh_end_distinguishes_a_missing_terminal_from_an_unreachable_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with computer(tmp_path, monkeypatch) as machine:
        async with connected(tmp_path / "kernel", machine, refused=True) as (kernel, place):
            assert await place.terminals() == []
            with pytest.raises(TerminalNotFoundError, match="previous-terminal"):
                await place.end("previous-terminal")

            unreachable = kernel.contributions.of(PLACES)["ssh-refused"].implementation
            with pytest.raises(PlaceUnreachableError, match="Permission denied"):
                await unreachable.end("previous-terminal")


@contextmanager
def _model_endpoint(key: str) -> Iterator[tuple[str, list[bool]]]:
    requests: list[bool] = []

    class Model(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(204)
            self.end_headers()

        def do_POST(self) -> None:
            accepted = self.headers.get("Authorization") == f"Bearer {key}"
            requests.append(accepted)
            self.send_response(204 if accepted else 401)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the HTTP handler's signature
            del format, args

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}/synthetic", requests
        finally:
            server.shutdown()
            thread.join()


def _configure_model(kernel: Kernel, address: str, key: str) -> None:
    values = {
        "address": address,
        "key": key,
        "harnesses": "claude-code",
        "addressVariable": "QOQPIT_TEST_ADDRESS",
        "keyVariable": "QOQPIT_TEST_KEY",
    }
    for name, value in values.items():
        response = _call(kernel, "settings.set", key=f"endpoint-source.{name}", value=value)
        if name == "key":
            assert response["value"] is None
    _call(kernel, "settings.set", key="kernel.sessions.source", value="endpoint")


def _visible(kernel: Kernel) -> bytes:
    socket = socket_of(kernel.data)
    environment = {"HOME": str(kernel.home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
    panes = _tmux(socket, environment, "list-panes", "-a", "-F", "#{pane_pid}").splitlines()
    arguments = [json.dumps(kernel.process.args).encode()]
    if Path("/proc/self/cmdline").is_file():
        args = [Path(f"/proc/{int(pid)}/cmdline").read_bytes() for pid in panes]
        assert args
        assert all(args)
        arguments.extend(args)
        arguments.append(Path(f"/proc/{kernel.process.pid}/cmdline").read_bytes())
    public = [_call(kernel, "settings.list"), _call(kernel, "sessions.list")]
    return b"\n".join([json.dumps(public).encode(), kernel.log.read_bytes(), *arguments])


def _no_plaintext(remote: Path, *values: bytes) -> None:
    objects = anyio.run(git, remote, "cat-file", "--batch-all-objects", "--batch").stdout
    assert all(value not in objects for value in values)


def test_backup_passphrase_keeps_the_model_key_private_and_restores_it(tmp_path: Path) -> None:
    remote = anyio.run(repository, tmp_path)
    key = f"synthetic-model-key-{uuid4().hex}"
    work = tmp_path / "work"
    work.mkdir()
    run = NativeRun(harness="claude-code", folder=work)
    with _model_endpoint(key) as (address, requests):
        with _serve(tmp_path / "before", run=run) as source:
            _configure_model(source, address, key)
            saved = _real_copy(source, remote, run.harness, "local", work)
            signing_key = (source.data / "message-key").read_bytes().strip()
            assert len(signing_key) == 64
            shown = _visible(source)
        assert requests == [True]
        marker = saved[1].encode()
        _no_plaintext(remote, key.encode(), PASSPHRASE, signing_key, marker)
        with _serve(tmp_path / "after", remote, run=run) as restored:
            assert _call(restored, "copies.status")["secretsIncluded"] is True
            _real_recall(restored, run.harness, restored.home, saved)
            assert _call(restored, "settings.get", key="endpoint-source.key")["value"] is None
            shown += _visible(restored)
        assert requests == [True, True]
    assert all(value not in shown for value in (key.encode(), PASSPHRASE, signing_key))


def test_no_passphrase_omits_private_files(tmp_path: Path) -> None:
    remote = anyio.run(repository, tmp_path)
    key = f"synthetic-unprotected-key-{uuid4().hex}"
    with _serve(tmp_path / "before", passphrase=None) as source:
        response = _call(source, "settings.set", key="endpoint-source.key", value=key)
        assert response["value"] is None
        session = _call(source, "sessions.create", place=FIXTURE, harness=FIXTURE, folder=".")
        _ask(source, session["id"], REMEMBER, KEPT)
        marker = _record(source.home, session["conversation"])["marker"].encode()
        _save(source, remote, [])
    paths = anyio.run(_saved_files, remote)
    assert all("private-copy" not in name and "native-history" not in name for name in paths)
    _no_plaintext(remote, key.encode(), marker)
    with _serve(tmp_path / "after", remote, passphrase=None) as restored:
        assert _call(restored, "settings.get", key="endpoint-source.key")["value"] is None
        assert not (restored.data / "secrets.json").exists()
        response = restored.call("kernel.sessions.resume", {"id": session["id"]})
        assert "native conversation history is missing" in json.dumps(response["error"])


def test_encrypted_restore_refuses_a_wrong_passphrase_and_can_skip_secrets(tmp_path: Path) -> None:
    remote = anyio.run(repository, tmp_path)
    key = f"synthetic-protected-key-{uuid4().hex}"
    with _serve(tmp_path / "before") as source:
        _call(source, "settings.set", key="endpoint-source.key", value=key)
        _call(source, "settings.set", key="kernel.theme", value="dark")
        _save(source, remote, [])
    head = anyio.run(git, remote, "rev-parse", BACKUP).stdout
    bad = b"synthetic wrong passphrase"
    with _serve(
        tmp_path / "wrong", remote, run=NativeRun(wait_ready=False), passphrase=bad
    ) as refused:
        assert refused.process.wait(timeout=10) == 1
        output = refused.log.read_bytes()
        assert b"The passphrase could not unlock the copy" in output
        assert all(value not in output for value in (bad, PASSPHRASE, key.encode()))
        assert not (refused.data / "settings.json").exists()
        assert not (refused.data / "secrets.json").exists()
    with _serve(tmp_path / "skipped", remote, passphrase=None) as skipped:
        assert _call(skipped, "settings.get", key="kernel.theme")["value"] == "dark"
        assert not (skipped.data / "secrets.json").exists()
        deadline = time.monotonic() + 10
        while "Choose a backup repository" not in skipped.log.read_text():
            assert time.monotonic() < deadline, "the automatic copy was not refused"
            time.sleep(0.03)
    assert anyio.run(git, remote, "rev-parse", BACKUP).stdout == head
