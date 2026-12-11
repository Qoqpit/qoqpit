"""On macOS `find.py` reads a terminal's Codex through libproc and the kernel's argument area:
the rollout it holds open for writing, through npm's `node` wrapper too, and its Codex home."""

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

import pytest

from qoqpit.kernel.plugins import BUILT_IN

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="reads processes on macOS")
FIND = (BUILT_IN / "codex" / "find.py").read_text()
THREAD = "0b5a3c1e-1111-4222-8333-944455556666"
STARTED = "2026-12-11T21:00:00+00:00"


def rollout(home: Path, thread: str = THREAD, at: str = STARTED) -> Path:
    """A top-level TUI rollout as Codex begins it."""
    folder = home / ".codex" / "sessions" / "2026" / "12" / "11"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-2026-12-11T21-00-00-{thread}.jsonl"
    meta = {"id": thread, "source": "cli", "originator": "codex-tui", "timestamp": at}
    path.write_text(json.dumps({"type": "session_meta", "payload": meta}) + "\n")
    return path


def programs(folder: Path) -> Path:
    """`codex`, a program that holds the descriptors it is given, and `node`, a shell that runs
    it as its only child, as npm's wrapper does."""
    folder.mkdir()
    shutil.copy("/bin/sleep", folder / "codex")
    shutil.copy("/bin/bash", folder / "node")
    return folder


@contextmanager
def started(tmp_path: Path, script: str, expected: int) -> Iterator[int]:
    """The pid of `node -c script`, a terminal's process, once `expected` codex run."""
    programs_folder = programs(tmp_path / "bin")
    environment = {"HOME": str(tmp_path / "home"), "PATH": f"{programs_folder}:{os.defpath}"}
    node = str(programs_folder / "node")
    with subprocess.Popen([node, "-c", script], env=environment, cwd=tmp_path) as shell:
        try:
            for _ in range(500):
                if codexes(shell.pid) == expected:
                    break
                time.sleep(0.01)
            yield shell.pid
        finally:
            subprocess.run(["/usr/bin/pkill", "-P", str(shell.pid)], check=False)
            shell.kill()


def running(tmp_path: Path, opens: str, *, wrapped: bool = True) -> AbstractContextManager[int]:
    """`node` running `codex` as its only child, or `codex` alone, after the shell opened files
    as `opens` says."""
    return started(tmp_path, f"{opens} {'' if wrapped else 'exec '}codex 30; :", 1)


def codexes(pid: int) -> int:
    listed = subprocess.run(
        ["/bin/ps", "-A", "-o", "pid=,ppid=,comm="], capture_output=True, text=True, check=False
    ).stdout
    rows = [line.split(None, 2) for line in listed.splitlines()]
    return sum(
        1
        for row in rows
        if len(row) == 3 and str(pid) in row[:2] and row[2].rstrip().endswith("codex")
    )


def find(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", FIND, *arguments], capture_output=True, text=True, check=False
    )


def test_the_probe_accepts_this_mac() -> None:
    assert find().returncode == 0


@pytest.mark.parametrize("wrapped", [True, False], ids=["npm-wrapper", "native"])
def test_the_rollout_the_codex_holds_open_for_writing_is_found(
    tmp_path: Path, *, wrapped: bool
) -> None:
    path = rollout(tmp_path / "home")
    with running(tmp_path, f"exec 3>>'{path}';", wrapped=wrapped) as pid:
        answer = find(str(pid))
    assert json.loads(answer.stdout) == [str(path), path.stat().st_size]


def test_the_input_source_reports_the_open_rollout_and_its_identity(tmp_path: Path) -> None:
    path = rollout(tmp_path / "home")
    with running(tmp_path, f"exec 3>>'{path}';") as pid:
        answer = find(str(pid), "--input-source")
    info = path.stat()
    assert json.loads(answer.stdout) == [
        str(path),
        info.st_dev,
        info.st_ino,
        info.st_size,
        True,
        info.st_size,
    ]


def test_a_new_session_has_no_rollout_and_a_resumed_one_is_read_from_its_codex_home(
    tmp_path: Path,
) -> None:
    path = rollout(tmp_path / "home")
    with running(tmp_path, "") as pid:
        fresh = find(str(pid), "--input-source")
        resumed = find(str(pid), "--input-source", THREAD)
    assert fresh.stdout == "null\n"
    assert json.loads(resumed.stdout)[:2] + json.loads(resumed.stdout)[4:5] == [
        str(path),
        path.stat().st_dev,
        False,
    ]


@pytest.mark.parametrize(
    "opens",
    [
        "exec 3<'{path}';",
        "exec 3>>'{path}'; mv '{path}' '{path}.moved'; cp '{path}.moved' '{path}';",
    ],
    ids=["read-only", "replaced"],
)
def test_a_rollout_only_read_or_no_longer_at_its_path_is_not_reported(
    tmp_path: Path, opens: str
) -> None:
    path = rollout(tmp_path / "home")
    with running(tmp_path, opens.format(path=path)) as pid:
        answer = find(str(pid))
    assert (answer.returncode, answer.stdout) == (0, "")


def test_of_two_rollouts_the_newer_is_found(tmp_path: Path) -> None:
    older = rollout(tmp_path / "home", "1b5a3c1e-1111-4222-8333-944455556666", STARTED)
    newer = rollout(tmp_path / "home", THREAD, "2026-12-11T22:00:00+00:00")
    with running(tmp_path, f"exec 3>>'{older}' 4>>'{newer}';") as pid:
        answer = find(str(pid))
    assert json.loads(answer.stdout)[0] == str(newer)


def test_a_wrapper_running_more_than_codex_is_not_followed(tmp_path: Path) -> None:
    path = rollout(tmp_path / "home")
    with started(tmp_path, f"exec 3>>'{path}'; codex 30 & codex 30; :", 2) as pid:
        answer = find(str(pid))
    assert (answer.returncode, answer.stdout) == (0, "")
