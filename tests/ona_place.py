"""An Ona CLI stand-in controlling a disposable OpenSSH test computer."""

import json
import os
import shlex
import signal
import sys
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.place_lifecycle import LIFECYCLE_PROVIDERS, LifecycleProvider
from qoqpit.kernel.places import PLACES, Place
from tests.ssh_place import Computer, computer, script

OWN = "00000000-0000-4000-8000-000000000022"
NEW = "00000000-0000-4000-8000-000000000023"
PROVIDER = "ona-place"
CREATED = f"ona-{NEW}"


async def ona_provider(kernel: Kernel) -> dict[str, Any]:
    """The Ona provider among the kernel's lifecycle providers."""
    providers = (await kernel.call("kernel.places.providers"))["providers"]
    (provider,) = [each for each in providers if each["id"] == PROVIDER]
    result: dict[str, Any] = provider
    return result


async def admit_manually(kernel: Kernel, *ids: str) -> None:
    await kernel.call(
        "kernel.settings.set", {"key": f"{PROVIDER}.environmentIds", "value": json.dumps(ids)}
    )


def remote_computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Computer]:
    with computer(tmp_path, monkeypatch) as machine:
        yield machine


@dataclass
class OnaStandIn:
    data: Path
    config: Path
    computer: Computer | None
    kernel: Kernel
    provider: LifecycleProvider

    def change(self, **fields: Any) -> None:
        inventory = self.data / "inventory.json"
        state = json.loads(inventory.read_text())
        state.update(fields)
        staging = inventory.with_suffix(".tmp")
        staging.write_text(json.dumps(state))
        staging.replace(inventory)

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in (self.data / "calls.jsonl").read_text().splitlines()]

    def lifecycle_calls(self) -> list[list[str]]:
        return [
            args[3:]
            for args in self.calls()
            if args[3:4] in (["create"], ["start"], ["stop"], ["delete"])
        ]

    def place(self) -> Place:
        return self.kernel.contributions.of(PLACES)[CREATED].implementation

    async def refresh(self) -> None:
        await self.provider.refresh()  # type: ignore[attr-defined]  # drive the stand-in's poll

    def reboot(self) -> None:
        assert self.computer is not None
        if pid := self.computer.tmux("display-message", "-p", "#{pid}"):
            with suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGTERM)


@asynccontextmanager
async def configured(
    folder: Path,
    computer: Computer | None,
    monkeypatch: pytest.MonkeyPatch,
    *,
    running: int = 0,
    total: int = 0,
) -> AsyncIterator[OnaStandIn]:
    await anyio.Path(folder).mkdir()
    config = folder / "dedicated.json"
    config.write_text(json.dumps({"id": "test-user", "host": "https://test.invalid"}))
    (folder / "inventory.json").write_text(
        json.dumps({"phase": "RUNNING", "own": OWN, "stdio": computer is None})
    )
    cli = Path(__file__).with_name("ona_cli.py")
    script(
        folder / "ona",
        f'exec {shlex.join([sys.executable, str(cli)])} "$@"',
    )
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ONA_ENVIRONMENT_ID", OWN)
    monkeypatch.setenv("ONA_TOKEN", "test-token-that-must-not-reach-the-cli")
    monkeypatch.delenv("GITPOD_ENVIRONMENT_ID", raising=False)
    kernel = Kernel(folder / "qoqpit")
    await kernel.start()
    values = {
        "config": str(config),
        "context": "qoqpit-test",
        "runningLimit": running,
        "totalLimit": total,
    }
    for key, value in values.items():
        await kernel.settings.write(f"{PROVIDER}.{key}", value=value)
    await kernel.plugins.disable(PROVIDER)
    info = await kernel.plugins.enable(PROVIDER)
    assert info.state == "enabled", info.reason
    provider = kernel.contributions.of(LIFECYCLE_PROVIDERS)[PROVIDER].implementation
    async with kernel.running():
        yield OnaStandIn(folder, config, computer, kernel, provider)


async def run_manual_check(
    ona: OnaStandIn,
    *,
    preflight: bool = False,
    diagnostics_dir: Path | None = None,
    module: str = "scripts.check_ona_place",
    source: Sequence[str] = ("--from-scratch",),
) -> CompletedProcess[bytes]:
    return await anyio.run_process(
        [
            sys.executable,
            "-m",
            module,
            "--config",
            str(ona.config),
            "--context",
            "qoqpit-test",
            "--account-id",
            "test-user",
            "--organization-id",
            "org",
            "--kernel-id",
            OWN,
            "--allocated",
            OWN,
            "--running-limit",
            "1" if preflight else "2",
            "--total-limit",
            "50",
            *source,
            *(["--preflight"] if preflight else []),
            *(["--diagnostics-dir", str(diagnostics_dir)] if diagnostics_dir is not None else []),
        ],
        check=False,
    )
