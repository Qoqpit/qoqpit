"""The Podman stand-in and helpers used for container place tests."""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.harnesses import Capabilities, Usage
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from tests.container_git import run


def run_podman(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "podman-fake"
    root.mkdir()
    program = root / "podman"
    program.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "os.execv(sys.executable, [sys.executable, '-m', 'tests.podman_place_cli', "
        f"{str(root)!r}, *sys.argv[1:]])\n"
    )
    program.chmod(0o700)
    (root / "resources.json").write_text("{}")
    monkeypatch.setenv("PATH", f"{root}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent.parent))
    try:
        yield root
    finally:
        tmux = shutil.which("tmux")
        assert tmux is not None
        for socket in root.glob("*/.local/share/qoqpit/ssh/container/tmux.sock"):
            command = [tmux, "-S", socket.name]
            listed = subprocess.run(
                [*command, "list-sessions", "-F", "#{session_id}"],
                cwd=socket.parent,
                text=True,
                capture_output=True,
                check=False,
            )
            for id in listed.stdout.splitlines():
                subprocess.run(
                    [*command, "kill-session", "-t", id],
                    cwd=socket.parent,
                    capture_output=True,
                    check=False,
                )


def resources(root: Path, kind: str) -> dict[str, Any]:
    value: dict[str, Any] = json.loads((root / "resources.json").read_text()).get(kind, {})
    return value


def new_repo(parent: Path) -> Path:
    repo = parent / "repo"
    run(parent, "init", "--template=", "-qb", "main", str(repo))
    (repo / "data.txt").write_text("baseline")
    run(repo, "add", "data.txt")
    run(repo, "commit", "-qm", "base")
    return repo


def fake_terminal() -> FakeHarness:
    harness = FakeHarness(
        capabilities=Capabilities(terminal=True, resume=True, reports_state=True),
        answer=lambda text: (Takes(text), Says("Echo " + text, Usage("r1", "fake")), Finishes()),
    )
    harness.program = ["sh", "-c", "exec cat"]
    return harness


async def guest_commit(place: Place, folder: Path, text: str) -> str:
    (folder / "data.txt").write_text(text)
    result = await place.run(["git", "add", "--", "data.txt"], 4, str(folder))
    assert result.exit_code == 0, result.stderr
    commit = await place.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            text,
        ],
        8,
        str(folder),
    )
    assert commit.exit_code == 0, commit.stderr
    return commit.stderr.decode()
