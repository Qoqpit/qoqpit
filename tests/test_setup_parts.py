"""What the built-in parts report to the set-up checklist, from stand-ins in the test's own
folders: each harness finds its program on the `PATH` with its version and whether a login
is there, running nothing; Tasks names its repositories and the GitHub CLI; the endpoint
source names what its settings lack, asking the address nothing."""

import runpy
from collections.abc import Callable, Coroutine, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from qoqpit.kernel.harness_setup import HarnessSetup, Program, found_program, harness_line
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.plugins.tasks.queue import TaskQueue
from qoqpit.plugins.tasks.setup_line import TasksSetup
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.model_sources import configure_endpoint
from tests.sessions import running

pytestmark = pytest.mark.anyio
Check = Callable[[object], Coroutine[Any, Any, HarnessSetup]]
Login = Callable[..., tuple[bool | None, str | None]]
LOGIN_VARIABLES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)


def built_in(plugin: str) -> dict[str, Any]:
    return runpy.run_path(str(BUILT_IN / plugin / "setup_check.py"))


def program(path: Path, marker: Path) -> Path:
    """A stand-in program that leaves `marker` if it is ever run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho {path.name} >> {marker}\n")
    path.chmod(0o700)
    return path


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    for name in LOGIN_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return folder


def test_a_program_is_found_with_its_version_from_its_folder_or_its_package(
    tmp_path: Path,
) -> None:
    marker, programs = tmp_path / "ran", tmp_path / "bin"
    native = program(tmp_path / "share" / "claude" / "versions" / "2.1.337", marker)
    package = tmp_path / "lib" / "node_modules" / "@openai" / "codex"
    script = program(package / "bin" / "codex.js", marker)
    (package / "package.json").write_text('{"name": "@openai/codex", "version": "0.174.0"}')
    programs.mkdir()
    (programs / "claude").symlink_to(native)
    (programs / "codex").symlink_to(script)
    program(programs / "copilot", marker)
    (programs / "gone").symlink_to(tmp_path / "nowhere")
    (programs / "plain").write_text("not a program\n")

    claude, codex, copilot = (
        found_program(name, str(programs)) for name in ("claude", "codex", "copilot")
    )
    gone, plain = found_program("gone", str(programs)), found_program("plain", str(programs))

    assert claude == Program(programs / "claude", "2.1.337")
    assert codex == Program(programs / "codex", "0.174.0")
    assert copilot == Program(programs / "copilot")
    assert gone == Program(
        programs / "gone", problem=f"{programs / 'gone'} points to a file that is gone."
    )
    assert plain == Program(programs / "plain", problem=f"{programs / 'plain'} cannot be run.")
    assert found_program("absent", str(programs)) is None
    assert not marker.exists()


async def test_claude_code_reports_its_program_version_and_login_running_nothing(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check, login = built_in("claude-code")["check_setup"], built_in("claude-code")["login"]
    marker, programs = tmp_path / "ran", tmp_path / "bin"
    monkeypatch.setenv("PATH", str(programs))
    programs.mkdir()
    absent = await check(None)
    (programs / "claude").symlink_to(tmp_path / "nowhere")
    broken = await check(None)
    (programs / "claude").unlink()
    (programs / "claude").symlink_to(program(tmp_path / "versions" / "2.1.337", marker))
    signed_out = await check(None)
    (home / ".claude").mkdir()
    (home / ".claude" / ".credentials.json").write_text("{}")
    signed_in = await check(None)

    assert (absent.installed, absent.problem) == (False, None)
    assert harness_line("claude-code", "Claude Code", absent).state == "missing"
    assert harness_line("claude-code", "Claude Code", broken).state == "broken"
    assert (signed_out.version, signed_out.signed_in) == ("2.1.337", False)
    assert (
        signed_out.sign_in == "Run claude in a terminal of this computer and sign in with /login."
    )
    assert (signed_in.installed, signed_in.signed_in) == (True, True)
    assert login({"CLAUDE_CODE_OAUTH_TOKEN": "x"}, tmp_path, "linux") == (True, None)
    assert login({}, tmp_path, "darwin")[0] is None
    assert login({"CLAUDE_CODE_USE_BEDROCK": "1"}, tmp_path, "linux")[0] is None
    assert login({"CLAUDE_CONFIG_DIR": str(home / ".claude")}, tmp_path, "linux") == (True, None)
    assert not marker.exists()


async def test_codex_reports_its_package_version_and_file_login(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = built_in("codex")
    check, login = cast("Check", found["check_setup"]), cast("Login", found["login"])
    marker, package = tmp_path / "ran", tmp_path / "node_modules" / "@openai" / "codex"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "codex").symlink_to(program(package / "bin" / "codex.js", marker))
    (package / "package.json").write_text('{"version": "0.174.0"}')
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    codex = home / ".codex"
    codex.mkdir()
    signed_out = await check(None)
    (codex / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n')
    kept_apart = await check(None)
    (codex / "auth.json").write_text("{}")
    signed_in = await check(None)

    assert (signed_out.version, signed_out.signed_in) == ("0.174.0", False)
    assert (kept_apart.signed_in, kept_apart.unknown) == (None, found["KEYRING"])
    assert harness_line("codex", "Codex", kept_apart).state == "unknown"
    assert signed_in.signed_in is True
    assert login({"CODEX_HOME": str(tmp_path / "elsewhere")}, home) == (False, None)
    assert not marker.exists()


async def test_copilot_reports_a_token_no_login_or_a_login_it_cannot_read(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = built_in("copilot")
    check, login = cast("Check", found["check_setup"]), cast("Login", found["login"])
    marker = tmp_path / "ran"
    program(tmp_path / "bin" / "copilot", marker)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    signed_out = await check(None)
    (home / ".copilot").mkdir()
    (home / ".copilot" / "config.json").write_text("{}")
    unknown = await check(None)

    assert (signed_out.installed, signed_out.version, signed_out.signed_in) == (True, None, False)
    assert harness_line("copilot", "GitHub Copilot", signed_out).reason == (
        "Installed, version unknown, not signed in."
    )
    assert (unknown.signed_in, unknown.unknown) == (None, found["SAVED"])
    assert login({"COPILOT_GITHUB_TOKEN": "github_pat_x"}, home) == (True, None)
    assert not marker.exists()


def queue(folders: Mapping[str, str], errors: Mapping[str, str], *, loaded: bool) -> TaskQueue:
    """A stand-in for the Tasks queue: its repositories, the errors of its last reading and
    whether it has read once."""
    defaults = SimpleNamespace(folders=dict(folders))
    stand_in = SimpleNamespace(defaults=lambda: defaults, errors=dict(errors), loaded=loaded)
    return cast("TaskQueue", stand_in)


async def test_tasks_names_its_repositories_and_the_github_cli_without_running_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker, programs = tmp_path / "ran", tmp_path / "bin"
    programs.mkdir()
    monkeypatch.setenv("PATH", str(programs))
    named = {"example/one": "/work/one", "example/two": "/work/two"}

    async def line(folders: Mapping[str, str], errors: Mapping[str, str], *, loaded: bool) -> Any:
        (only,) = await TasksSetup(queue(folders, errors, loaded=loaded)).lines()
        return only

    unused = await line({}, {}, loaded=True)
    no_gh = await line(named, {}, loaded=True)
    program(programs / "gh", marker)
    failed = await line(named, {"example/one": "GitHub did not answer in time."}, loaded=True)
    unread = await line(named, {}, loaded=False)
    ready = await line(named, {}, loaded=True)

    assert (unused.id, unused.state) == ("tasks.github", "missing")
    assert (no_gh.state, no_gh.reason) == ("broken", "The GitHub CLI (gh) is not on the PATH.")
    assert no_gh.button.url == "https://cli.github.com"
    assert (failed.state, failed.reason) == (
        "broken",
        "The last reading failed: GitHub did not answer in time.",
    )
    assert unread.state == "unknown"
    assert (ready.state, ready.reason, ready.button) == (
        "ready",
        "Reads the issues assigned to you in 2 repositories with gh.",
        None,
    )
    assert not marker.exists()


async def test_the_endpoint_source_names_what_its_settings_lack_asking_the_address_nothing() -> (
    None
):
    async def line(kernel: Any) -> dict[str, Any]:
        lines = (await kernel.call("kernel.setup.list"))["lines"]
        return next(each for each in lines if each["id"] == "endpoint-source.endpoint")

    async with running(None, FakeHarness(), FakePlace()) as kernel:
        unused = await line(kernel)
        await configure_endpoint(kernel, "http://127.0.0.1:9/", harnesses="fake")
        ready = await line(kernel)
        await kernel.call("kernel.settings.reset", {"key": "endpoint-source.key"})
        broken = await line(kernel)

    assert (unused["state"], unused["owner"], unused["group"]) == (
        "missing",
        "endpoint-source",
        "plugin",
    )
    assert unused["button"]["page"] == "endpoint-source"
    assert (ready["state"], ready["reason"]) == (
        "ready",
        "Set for fake; whether the address answers is checked at a start.",
    )
    assert (broken["state"], broken["reason"]) == ("broken", "Named for fake, but no key is set.")
