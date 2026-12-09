"""Exercise the shared worker over the byte stream of a stand-in Podman."""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.container_worker import ContainerWorker
from qoqpit.kernel.places import PlaceState, TerminalSpec
from qoqpit.testing.place_reading import read_until

CONTAINER = "qoqpit-test-session"


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    podman = tmp_path / "podman"
    log = tmp_path / "argv.jsonl"
    home = tmp_path / "container-home"
    home.mkdir()
    podman.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(log)!r}, 'a') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"assert sys.argv[1:6] == ['--remote=false', 'exec', '-i', '--', {CONTAINER!r}]\n"
        f"os.environ['HOME'] = {str(home)!r}\n"
        "os.execvp(sys.argv[6], sys.argv[6:])\n"
    )
    podman.chmod(0o700)
    monkeypatch.setenv("PATH", os.pathsep.join((str(tmp_path), os.environ["PATH"])))
    try:
        yield log
    finally:
        socket = home / ".local/share/qoqpit/ssh/container/tmux.sock"
        if (tmux := shutil.which("tmux")) is not None and socket.exists():
            subprocess.run(
                [tmux, "-S", socket.name, "kill-server"],
                cwd=socket.parent,
                check=False,
                capture_output=True,
            )


@pytest.mark.anyio
async def test_worker_reconnects_to_tmux_without_putting_secret_in_exec(
    tmp_path: Path, stand_in: Path
) -> None:
    secret = uuid4().hex
    launch = (
        'printf "%s\\n" "$QOQPIT_TEST_SECRET" > received && '
        'printf "%s\\n" "worker ready" && exec cat'
    )
    worker = ContainerWorker(CONTAINER, str(tmp_path))
    assert (worker.id, worker.name) == (CONTAINER, "Container on this computer")
    try:
        await worker.start(
            TerminalSpec(
                "one",
                ["sh", "-c", launch],
                secrets={"QOQPIT_TEST_SECRET": secret},
            )
        )
        async with worker.attach("one") as attachment:
            await read_until(attachment, "worker ready")
            await attachment.send(b"shared worker\r")
            await read_until(attachment, "shared worker")
        assert await worker.read_file(str(tmp_path / "received")) == f"{secret}\n".encode()
    finally:
        await worker.close()

    restarted = ContainerWorker(CONTAINER, str(tmp_path))
    try:
        assert [terminal.name for terminal in await restarted.terminals()] == ["one"]
        async with restarted.attach("one") as attachment:
            await read_until(attachment, "shared worker")
        await restarted.end("one")
        assert await restarted.terminals() == []
    finally:
        await restarted.close()

    recorded = await anyio.Path(stand_in).read_text()
    requests = [json.loads(line) for line in recorded.splitlines()]
    assert len(requests) == 2
    assert all(
        request[:5] == ["--remote=false", "exec", "-i", "--", CONTAINER] for request in requests
    )
    assert secret not in recorded


@pytest.mark.anyio
async def test_worker_reports_missing_podman(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    worker = ContainerWorker(CONTAINER, str(tmp_path))
    try:
        assert await worker.state() == PlaceState(
            reachable=False, reason="Install Podman on this computer to use the container place."
        )
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_worker_does_not_report_podman_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    podman = anyio.Path(tmp_path / "podman")
    await podman.write_text("#!/bin/sh\nprintf 'private host detail' >&2\nexit 125\n")
    await podman.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    worker = ContainerWorker(CONTAINER, str(tmp_path))
    try:
        assert await worker.state() == PlaceState(
            reachable=False, reason="the Podman exec connection closed"
        )
    finally:
        await worker.close()
