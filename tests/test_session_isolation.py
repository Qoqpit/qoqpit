"""The per-session PRoot choice through the public session API."""

import base64
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.model_sources import FakeModelSource
from qoqpit.testing.places import FakePlace
from tests.places import own_tmux
from tests.sessions import IN_A_TERMINAL, listed, refusal, running

pytestmark = pytest.mark.anyio


async def test_unavailable_proot_is_refused_without_starting_a_terminal() -> None:
    place = FakePlace()
    async with running(None, FakeHarness(capabilities=IN_A_TERMINAL), place) as kernel:
        failed = await refusal(
            kernel,
            "kernel.sessions.create",
            {
                "harness": "fake",
                "place": "fake",
                "folder": "/work",
                "runInProot": True,
                "operationKey": "7df06c67-37a0-4b2e-a514-0bbdf374bb18",
            },
        )
        assert failed.code == REFUSED
        assert "PRoot" in failed.data["reason"]
        assert await listed(kernel) == []
        assert await place.terminals() == []


AGENT = """
import json, os, sys
from pathlib import Path

settings = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
settings.mkdir(exist_ok=True)
preference = settings / 'preference'
report = Path(os.environ['FAKE_SESSION'] + '.json')
args = sys.argv[1:]
pending = report.with_suffix(".pending")
pending.write_text(json.dumps({
    'preference': preference.read_text() if preference.exists() else 'unset',
    'source': os.environ.get('FAKE_SOURCE_KEY') == 'fake-source-secret',
    'model': args[args.index('--model') + 1],
    'redirects': [name for name in ('CODEX_HOME', 'COPILOT_HOME') if name in os.environ],
    'xdg': Path(os.environ['XDG_CONFIG_HOME']).parent == Path.home(),
    'resume': '--resume' in args,
}))
pending.replace(report)
for line in sys.stdin:
    preference.write_text(line.strip())
    report.with_suffix('.written').touch()
"""


@pytest.mark.usefixtures("measure_plugin_launchers")
async def test_proot_settings_belong_to_one_session_and_survive_a_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data, work = isolated_fixture(tmp_path, monkeypatch)
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    agent = tmp_path / "agent.py"
    agent.write_text(AGENT)
    harness.program = [sys.executable, "-I", str(agent)]
    params = {
        "harness": "fake",
        "place": "local",
        "folder": str(work),
        "source": "fake-source",
        "model": "gateway-small",
    }
    with own_tmux(data):
        async with running_local(data, harness) as kernel:
            off = {"key": "kernel.sessions.autoResume", "value": False}
            await kernel.call("kernel.settings.set", off)
            ordinary = await kernel.call("kernel.sessions.create", params)
            isolated = await kernel.call("kernel.sessions.create", params | {"runInProot": True})
            await verify_isolation(kernel, work, ordinary, isolated)
            other = await kernel.call("kernel.sessions.create", params | {"runInProot": True})
            assert (await observation(work, other))["preference"] == "unset"
            await kernel.call("kernel.sessions.end", {"id": other["id"]})
        async with running_local(data, harness) as kernel:
            id = {"id": isolated["id"]}
            assert (await kernel.call("kernel.sessions.get", id))["state"] == "interrupted"
            await refuse_broken_proot(kernel, tmp_path / "bin" / "proot", id)
            resumed = await kernel.call("kernel.sessions.resume", id)
            assert resumed["runInProot"] is True
            assert resumed["conversation"] == isolated["conversation"]
            assert await observation(work, isolated) == {
                "preference": "private",
                "source": True,
                "model": "gateway-small",
                "redirects": [],
                "xdg": True,
                "resume": True,
            }
            await kernel.call("kernel.sessions.end", id)
    assert (tmp_path / "host-settings" / "preference").read_text() == "host"
    assert "fake-source-secret" not in (data / "sessions.json").read_text()


def isolated_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home, work, programs, host_settings = (
        tmp_path / name for name in ("home", "work", "bin", "host-settings")
    )
    for folder in (home, work, programs, host_settings):
        folder.mkdir()
    (host_settings / "preference").write_text("host")
    proot = programs / "proot"
    proot.write_text(
        '#!/bin/sh\nshift 2\nif [ "$1" = -w ]; then cd "$2" || exit 1; shift 2; fi\nexec "$@"\n'
    )
    proot.chmod(0o700)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(host_settings))
    return tmp_path / "data", work


@asynccontextmanager
async def running_local(data: Path, harness: FakeHarness) -> AsyncIterator[Kernel]:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(MODEL_SOURCES, "test", FakeModelSource())
    async with kernel.running():
        yield kernel


async def verify_isolation(
    kernel: Kernel, work: Path, ordinary: dict[str, Any], isolated: dict[str, Any]
) -> None:
    assert ordinary["runInProot"] is False
    assert (await observation(work, ordinary))["preference"] == "host"
    assert await observation(work, isolated) == {
        "preference": "unset",
        "source": True,
        "model": "gateway-small",
        "redirects": [],
        "xdg": True,
        "resume": False,
    }
    terminal = {"place": "local", "name": isolated["terminal"]}
    data = base64.b64encode(b"private\r").decode()
    await kernel.call("kernel.terminals.send", terminal | {"data": data})
    await ready_file(work / f"{isolated['id']}.written")
    (work / f"{isolated['id']}.json").unlink()
    await kernel.call("kernel.terminals.end", terminal)
    await kernel.call("kernel.sessions.end", {"id": ordinary["id"]})


async def refuse_broken_proot(kernel: Kernel, program: Path, id: dict[str, str]) -> None:
    file = anyio.Path(program)
    original = await file.read_text()
    await file.write_text("#!/bin/sh\nexit 1\n")
    try:
        failed = await refusal(kernel, "kernel.sessions.resume", id)
        assert failed.code == REFUSED
        assert "PRoot" in failed.data["reason"]
        info = await kernel.call("kernel.sessions.get", id)
        assert (info["state"], info["runInProot"]) == ("interrupted", True)
    finally:
        await file.write_text(original)


async def observation(work: Path, session: dict[str, Any]) -> dict[str, Any]:
    path = work / f"{session['id']}.json"
    await ready_file(path)
    result: dict[str, Any] = json.loads(path.read_text())
    return result


async def ready_file(path: Path) -> None:
    with anyio.fail_after(5):
        while not await anyio.Path(path).exists():  # noqa: ASYNC110 - progress comes from another process
            await anyio.sleep(0.02)
