import os
import shlex
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from coverage import Coverage
from playwright.sync_api import Browser, Playwright, sync_playwright

from tests.codex import stand_in
from tests.copilot_stand_in import stand_in as copilot_stand_in
from tests.kernel import QOQPIT, Kernel, StartKernel, free_port, wait_until_listening


@pytest.fixture
def start_kernel(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[StartKernel]:
    started: list[Kernel] = []

    def start(
        *arguments: str,
        data_variable: bool = True,
        port_variable: bool = False,
        wait: bool = True,
        command: Sequence[str] = (str(QOQPIT),),
    ) -> Kernel:
        home, work = tmp_path / "home", tmp_path / "work"
        home.mkdir(exist_ok=True)
        work.mkdir(exist_ok=True)
        port = free_port()
        environment = {
            key: value for key, value in os.environ.items() if not key.startswith("QOQPIT_")
        }
        environment.update(HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
        data = tmp_path / "data" if data_variable else home / ".qoqpit"
        if data_variable:
            environment["QOQPIT_HOME"] = str(data)
        if port_variable:
            environment["QOQPIT_PORT"] = str(port)
        else:
            arguments = (*arguments, "--port", str(port))
        log = tmp_path_factory.mktemp("log") / "kernel.log"
        with log.open("wb") as output:
            process = subprocess.Popen(
                [*command, "serve", *arguments],
                cwd=work,
                env=environment,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        kernel = Kernel(process, port, home, data, log)
        started.append(kernel)
        if wait:
            wait_until_listening(kernel)
        return kernel

    yield start
    for kernel in started:
        if kernel.process.poll() is None:
            kernel.process.kill()
            kernel.process.wait()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_tmux_of_the_person(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep every tmux a test starts away from the person's own: no inherited session, no
    configuration of theirs, and the default socket folder inside the test's temporary
    folder."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))


@pytest.fixture(autouse=True)
def podman_of_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have Podman's stand-ins taken as the local engine's, as on Linux, also on macOS; a test
    of a client of `podman machine` says so."""
    monkeypatch.setenv("QOQPIT_PODMAN_MACHINE", "0")


@pytest.fixture(autouse=True)
def no_harnesses_of_the_person(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep automatic model discovery in tests on stand-ins."""
    programs = tmp_path_factory.mktemp("programs")
    stand_in(programs)
    for name in ("copilot", "claude"):
        unavailable = programs / name
        unavailable.write_text("#!/bin/sh\nexit 1\n")
        unavailable.chmod(0o700)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    for name in (
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CHATGPT_BASE_URL",
        "CODEX_ACCESS_TOKEN",
        "CODEX_API_KEY",
        "CODEX_HOME",
        "COPILOT_HOME",
        "COPILOT_GITHUB_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_IDENTITY_TOKEN_FILE",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def copilot_cli(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    programs = tmp_path_factory.mktemp("copilot")
    copilot_stand_in(programs)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture
def measure_plugin_launchers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if Coverage.current() is None:
        return
    programs = tmp_path / "plugin-python"
    programs.mkdir()
    python = programs / "python3"
    entry = Path(__file__).resolve().with_name("plugin_python.py")
    command = shlex.join((sys.executable, "-I", str(entry)))
    python.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    python.chmod(0o700)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")


ISOLATED = ["--site-per-process", "--enable-features=IsolateSandboxedIframes"]


@pytest.fixture(scope="module")
def playwright() -> Iterator[Playwright]:
    with sync_playwright() as playwright:
        yield playwright


@pytest.fixture(scope="module")
def browser(playwright: Playwright) -> Iterator[Browser]:
    """A headless Chromium for a module's page tests; each test opens its own context."""
    chromium = playwright.chromium.launch()
    yield chromium
    chromium.close()


@pytest.fixture(scope="module")
def isolated_browser(playwright: Playwright) -> Iterator[Browser]:
    """A headless Chromium that keeps sites and sandboxed frames in processes of their own,
    as a person's desktop Chrome does; headless Chromium shares one process otherwise."""
    chromium = playwright.chromium.launch(args=ISOLATED)
    yield chromium
    chromium.close()
