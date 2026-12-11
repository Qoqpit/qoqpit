"""The harnesses' workspace scope scripts read a waiting process's folder and the environment it
was started with, from /proc on Linux and from libproc and the argument area on macOS."""

import importlib.util
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import pytest

from qoqpit.kernel.plugins import BUILT_IN

HARNESSES = ("claude-code", "codex", "copilot")
CONFIG = {"claude-code": ".claude", "codex": ".codex", "copilot": ".copilot"}
readable = pytest.mark.skipif(
    sys.platform not in ("linux", "darwin"), reason="reads processes on Linux and macOS only"
)


def load(harness: str) -> ModuleType:
    path = BUILT_IN / harness / "workspace_scope.py"
    spec = importlib.util.spec_from_file_location(f"scope_{harness.replace('-', '_')}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def area(arguments: list[bytes], environment: list[bytes], executable: bytes) -> bytes:
    """An argument area laid out as macOS gives it for KERN_PROCARGS2."""
    count = len(arguments).to_bytes(4, sys.byteorder)
    fields = b"".join(field + b"\0" for field in (*arguments, *environment))
    return count + executable + b"\0\0\0\0" + fields + b"\0" + b"left over\0"


@contextmanager
def waiting_in(folder: Path, environment: dict[str, str]) -> Iterator[str]:
    """The pid of a process that waits in `folder` with `environment`, as a harness waits."""
    started = [sys.executable, "-I", "-c", "import sys; sys.stdin.read()"]
    with subprocess.Popen(started, cwd=folder, env=environment, stdin=subprocess.PIPE) as child:
        try:
            yield str(child.pid)
        finally:
            child.kill()


@pytest.fixture(params=HARNESSES)
def scope(request: pytest.FixtureRequest) -> ModuleType:
    return load(request.param)


@pytest.fixture
def waiting(tmp_path: Path) -> Iterator[tuple[Path, dict[str, str]]]:
    """A process waiting in a folder of its own, with a known environment, as a harness waits."""
    folder, home = tmp_path / "project", tmp_path / "home"
    folder.mkdir()
    home.mkdir()
    environment = {"HOME": str(home), "PATH": os.defpath, "QOQPIT_TEST_MARK": "a=b c"}
    with waiting_in(folder, environment) as pid:
        yield folder.resolve(), {"pid": pid, **environment}


def test_the_environment_is_read_after_the_arguments_up_to_the_empty_field(
    scope: ModuleType,
) -> None:
    given = area([b"node", b"", b"--flag"], [b"HOME=/h", b"GIT_DIR=/g"], b"/usr/bin/node")

    assert scope.environment_fields(given) == [b"HOME=/h", b"GIT_DIR=/g"]


@pytest.mark.parametrize(
    "given",
    [b"", b"\x01\0\0", b"\x00\0\0\0/bin/x\0\0arg\0", b"\x05\0\0\0/bin/x\0\0a\0b\0"],
    ids=["empty", "short", "no-arguments", "too-few-fields"],
)
def test_an_argument_area_of_another_shape_is_refused(scope: ModuleType, given: bytes) -> None:
    if sys.byteorder == "big":
        given = given[:4][::-1] + given[4:]
    with pytest.raises(ValueError, match="argument area"):
        scope.environment_fields(given)


@readable
def test_the_folder_and_environment_of_a_waiting_process_are_read(
    scope: ModuleType, waiting: tuple[Path, dict[str, str]]
) -> None:
    folder, environment = waiting

    cwd, fields = scope.process(environment["pid"])

    assert cwd == folder
    assert b"QOQPIT_TEST_MARK=a=b c" in fields
    assert f"HOME={environment['HOME']}".encode() in fields


@readable
def test_a_waiting_process_in_its_own_folder_is_an_ordinary_workspace(
    scope: ModuleType, waiting: tuple[Path, dict[str, str]]
) -> None:
    folder, environment = waiting

    assert scope.inspect(environment["pid"], str(folder)) == (str(folder), str(folder), "ordinary")


@readable
@pytest.mark.parametrize("harness", HARNESSES)
def test_git_variables_or_another_folder_leave_the_scope_to_the_person(
    harness: str, tmp_path: Path
) -> None:
    scope = load(harness)
    folder = (tmp_path / "project").resolve()
    folder.mkdir()
    (tmp_path / "home").mkdir()
    for extra, expected in (({"GIT_DIR": str(tmp_path)}, folder), ({}, tmp_path)):
        environment = {"HOME": str(tmp_path / "home"), **extra}
        with waiting_in(folder, environment) as pid:
            result = scope.inspect(pid, str(expected))
        assert result == (str(folder), str(folder), "scope")


@readable
@pytest.mark.parametrize("harness", HARNESSES)
def test_a_process_in_its_home_or_configuration_is_a_wider_workspace(
    harness: str, tmp_path: Path
) -> None:
    scope = load(harness)
    home = (tmp_path / "home").resolve()
    for folder in (home, home / CONFIG[harness]):
        folder.mkdir(exist_ok=True)
        with waiting_in(folder, {"HOME": str(home)}) as pid:
            assert scope.inspect(pid, str(folder))[2] == "scope"
