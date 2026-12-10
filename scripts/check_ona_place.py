"""Measure one authorized Ona environment using a separate Qoqpit kernel."""

import argparse
import asyncio
import json
import os
import re
import signal
import stat
import sys
import tempfile
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

import anyio

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data import write_json
from qoqpit.kernel.place_lifecycle import LIFECYCLE_PROVIDERS
from qoqpit.kernel.places import PLACES, Place, PlaceUnreachableError

LIMIT = 3
WAIT = 600
DIAGNOSTIC_NAME = re.compile(r"plugin-data/ona-place/(create-refusal-[a-z0-9_]+\.json)")
DIAGNOSTIC_SIZE = 4096


class CheckError(RuntimeError):
    """An operator-facing error without provider output."""


@dataclass(frozen=True)
class Inventory:
    names: dict[str, str]
    running: int


@dataclass(frozen=True)
class Ona:
    config: Path
    context: str
    account: str
    organization: str

    async def command(self, *args: str, missing_ok: bool = False) -> bytes:
        environment = {
            k: v
            for k, v in os.environ.items()
            if k in {"HOME", "PATH", "LANG", "TERM", "SSL_CERT_FILE"}
        }
        with anyio.fail_after(45):
            result = await anyio.run_process(
                [
                    "ona",
                    "--config",
                    str(self.config),
                    "--context",
                    self.context,
                    "--timeout",
                    "30s",
                    *args,
                ],
                env=environment,
                check=False,
            )
        if result.returncode:
            if missing_ok and b"not_found: environment not found" in result.stderr.lower():
                return b"[]"
            raise CheckError(f"Ona CLI failed during {' '.join(args[:2])}.")
        return result.stdout

    async def gone(self, id: str) -> bool:
        result = json.loads(
            await self.command("environment", "get", id, "-o", "json", missing_ok=True)
        )
        if not result:
            return True
        (entry,) = result if isinstance(result, list) else [result]
        return bool(entry["id"] == id and entry["status"]["phase"] == "ENVIRONMENT_PHASE_DELETED")

    async def inventory(self) -> Inventory:
        accounts = json.loads(await self.command("whoami", "-o", "json"))
        if len(accounts) != 1 or (accounts[0]["id"], accounts[0]["organizationId"]) != (
            self.account,
            self.organization,
        ):
            raise CheckError(
                "The dedicated Ona context does not match the authorized account and organization."
            )
        items = json.loads(await self.command("environment", "list", "-o", "json"))
        names = {
            row["id"]: row["metadata"]["name"]
            for row in items
            if row["status"]["phase"] != "ENVIRONMENT_PHASE_DELETED"
        }
        active = sum(
            row["status"]["phase"] not in ("ENVIRONMENT_PHASE_STOPPED", "ENVIRONMENT_PHASE_DELETED")
            for row in items
        )
        return Inventory(names, active)


@dataclass
class Smoke:
    ona: Ona
    baseline: dict[str, str]
    allocated: frozenset[str]
    name: str
    limits: tuple[int, int] = (0, 0)
    """The account's running and total limits, which the provider otherwise learns only
    from Ona's refusals."""
    id: str | None = None

    def created(self, place: str) -> None:
        id = place.removeprefix("ona-")
        if place != f"ona-{UUID(id)}" or id in self.baseline:
            raise RuntimeError("Qoqpit did not return a fresh Ona environment ID.")
        self.id = id
        report(f"Created {self.name} with ID {id}.")

    def target(self, inventory: dict[str, str]) -> str | None:
        id = self.id
        if id is None or id not in inventory:
            return None
        if id in self.baseline or inventory[id] != self.name:
            raise RuntimeError("The environment returned by create cannot be verified safely.")
        return id

    async def visible(self) -> bool:
        current = (await self.ona.inventory()).names
        if not self.allocated <= current.keys():
            raise RuntimeError("An existing Qoqpit allocation did not verify.")
        return self.target(current) is not None

    async def report_unconfirmed(self) -> None:
        try:
            current = (await self.ona.inventory()).names
        except (RuntimeError, ValueError, TimeoutError, OSError, KeyError):
            report(
                f"Create did not confirm an ID for {self.name}. Inventory could not be verified."
            )
            return
        matches = [
            id for id, name in current.items() if name == self.name and id not in self.baseline
        ]
        report(
            f"Create did not confirm an ID for {self.name}. "
            f"New inventory matches: {', '.join(matches) or 'none'}. Reconcile before cleanup."
        )

    async def cleanup(self, kernel: Kernel) -> None:
        if self.id is None:
            await self.report_unconfirmed()
            return
        until = monotonic() + 120
        while monotonic() < until:
            current = (await self.ona.inventory()).names
            if (target := self.target(current)) is not None:
                await self.delete(kernel, target)
                await self.wait_for_removal(target)
                return
            await anyio.sleep(3)
        raise RuntimeError(f"Cleanup could not verify {self.name} ({self.id}).")

    async def delete(self, kernel: Kernel, target: str) -> None:
        try:
            await kernel.call("kernel.places.delete", {"id": f"ona-{target}"})
        except RpcError:
            if self.target((await self.ona.inventory()).names) == target:
                await self.ona.command("environment", "delete", target, "--dont-wait")

    async def wait_for_removal(self, target: str) -> None:
        with anyio.fail_after(WAIT):
            while not await self.ona.gone(target):  # noqa: ASYNC110 polls Ona deletion
                await anyio.sleep(3)
        remaining = (await self.ona.inventory()).names
        if target in remaining or not self.allocated <= remaining.keys():
            raise RuntimeError("The final inventory did not match the authorized cleanup.")
        report(
            f"Deleted {target}. Qoqpit allocations after cleanup: {len(self.allocated)}/{LIMIT}."
        )


def report(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


async def wait_for(check: Callable[[], Awaitable[bool]]) -> None:
    with anyio.fail_after(WAIT):
        while not await check():  # noqa: ASYNC110 polls a provider, not an in-process event
            await anyio.sleep(1)


async def phase(kernel: Kernel, id: str, expected: str) -> bool:
    result = await kernel.call("kernel.places.phase", {"id": id})
    return bool(result["machine"]["phase"] == expected)


async def online(place: Place) -> bool:
    return (await place.state()).reachable


async def create_running(
    kernel: Kernel, smoke: Smoke, options: dict[str, str]
) -> tuple[Place, float]:
    report(f"Creating the disposable environment {smoke.name}.")
    before = monotonic()
    created = await kernel.call(
        "kernel.places.create", {"provider": "ona-place", "name": smoke.name, "options": options}
    )
    id = created["id"]
    smoke.created(id)
    report(f"Create request to ID: {monotonic() - before:.1f} s.")
    await wait_for(lambda: phase(kernel, id, "running"))
    report(f"Create request to running: {monotonic() - before:.1f} s.")
    await wait_for(smoke.visible)
    report(f"Verified Qoqpit allocations during the check: {len(smoke.allocated) + 1}/{LIMIT}.")
    return kernel.contributions.of(PLACES)[id].implementation, before


async def exercise(kernel: Kernel, smoke: Smoke, options: dict[str, str]) -> None:
    place, before = await create_running(kernel, smoke, options)
    id = place.id
    await wait_for(lambda: online(place))
    report(f"Create request to first usable SSH: {monotonic() - before:.1f} s.")
    marker = await place.prepare("qoqpit-smoke", {"smoke": smoke.name.encode()}) + "/smoke"
    await kernel.call("kernel.places.stop", {"id": id})
    await wait_for(lambda: phase(kernel, id, "stopped"))
    with unreachable():
        await place.read_file(marker)
    if not await phase(kernel, id, "stopped"):
        raise RuntimeError("The environment changed phase during a stopped read.")

    await restart(kernel, place)
    if await place.read_file(marker) != smoke.name.encode():
        raise RuntimeError("The workspace marker did not survive the stop and start.")
    await place.discard("qoqpit-smoke")


async def restart(kernel: Kernel, place: Place) -> None:
    before = monotonic()
    await kernel.call("kernel.places.start", {"id": place.id})
    await wait_for(lambda: phase(kernel, place.id, "running"))
    report(f"Start after stop to running: {monotonic() - before:.1f} s.")
    await wait_for(lambda: online(place))
    report(f"Start after stop to usable SSH: {monotonic() - before:.1f} s.")


@contextmanager
def unreachable() -> Iterator[None]:
    try:
        yield
    except PlaceUnreachableError:
        pass
    else:
        raise RuntimeError("A stopped environment answered through SSH.")


def arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--context", required=True)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--organization-id", required=True)
    parser.add_argument("--kernel-id", type=UUID, required=True)
    parser.add_argument("--allocated", type=UUID, action="append", required=True)
    parser.add_argument("--running-limit", type=int, required=True)
    parser.add_argument("--total-limit", type=int, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", help="Disposable repository HTTPS URL or Ona project ID")
    source.add_argument("--from-scratch", action="store_true", help="Use a blank Ona environment")
    parser.add_argument("--preflight", action="store_true", help="Only read identity and capacity")
    parser.add_argument("--class-id")
    parser.add_argument(
        "--diagnostics-dir",
        type=Path,
        help="Existing owner-only evidence folder outside the checkout",
    )
    return parser.parse_args(argv)


async def inspect(run: argparse.Namespace) -> tuple[Ona, Inventory, frozenset[str]]:
    config = run.config.expanduser().resolve()
    if not config.is_file() or config == (Path.home() / ".ona/configuration.yaml").resolve():
        raise CheckError("Use an existing dedicated Ona configuration.")
    ona = Ona(config, run.context, run.account_id, run.organization_id)
    inventory = await ona.inventory()
    allocated = frozenset(map(str, run.allocated))
    if (
        str(run.kernel_id) not in allocated
        or len(allocated) != len(run.allocated)
        or len(allocated) > LIMIT
        or not allocated <= inventory.names.keys()
    ):
        raise CheckError(
            "The protected kernel or the authorized Qoqpit allocations could not be verified."
        )
    report(
        f"Verified Ona account and organization and {len(allocated)}/{LIMIT} Qoqpit allocations."
    )
    report(
        f"Ona has {inventory.running}/{run.running_limit} running and "
        f"{len(inventory.names)}/{run.total_limit} total environments."
    )
    return ona, inventory, allocated


async def prepare(run: argparse.Namespace, data: Path) -> tuple[Kernel, Smoke]:
    ona, inventory, allocated = await inspect(run)
    if inventory.running >= run.running_limit or len(inventory.names) >= run.total_limit:
        raise CheckError("The Ona account has no capacity for the check.")
    if len(allocated) >= LIMIT:
        raise CheckError("Qoqpit has no disposable allocation for the check.")
    name = f"qoqpit-task23-smoke-{uuid4().hex}"
    settings = {
        "ona-place.config": str(ona.config),
        "ona-place.context": run.context,
        "ona-place.kernelMachineId": str(run.kernel_id),
        "kernel.carryCredentials": False,
        **{
            f"{id}.enabled": False
            for id in ("claude-code", "codex", "container-place", "copilot", "ssh-place")
        },
    }
    write_json(data / "settings.json", {"shared": settings})
    limits = (run.running_limit, run.total_limit)
    return Kernel(data), Smoke(ona, inventory.names, allocated, name, limits)


def report_failure(error: RpcError, *, creating: bool) -> None:
    label = "Create diagnostic" if creating else "Ona check"
    report(f"{label}: Qoqpit RPC code {error.code}.")
    if error.message != "Place lifecycle refused":
        return
    report(error.data["reason"])
    if not creating:
        return
    if provider_code := error.data.get("providerCode"):
        report(f"{label}: Ona provider code {provider_code}.")
    if "cliExitStatus" not in error.data:
        report(f"{label}: Qoqpit stopped before invoking the Ona CLI create command.")
    elif (status := error.data["cliExitStatus"]) is None:
        report(f"{label}: Ona CLI has no recorded exit status.")
    elif status == 0:
        report(f"{label}: Ona CLI returned exit status 0 without a confirmed ID.")
    else:
        report(f"{label}: Ona CLI failed with exit status {status}.")


@contextmanager
def diagnostic_directory(folder: Path | None) -> Iterator[int | None]:
    if folder is None:
        yield None
        return
    message = "Use an existing owner-only diagnostics directory outside the checkout."
    folder = folder.expanduser()
    try:
        if folder.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise CheckError(message)
        descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise CheckError(message) from None
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise CheckError(message)
        yield descriptor
    finally:
        os.close(descriptor)


def read_private_diagnostic(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > DIAGNOSTIC_SIZE
        ):
            raise CheckError("The kernel's private diagnostic could not be verified.")
        return file.read(DIAGNOSTIC_SIZE)


def preserve_diagnostic(data: Path, error: RpcError, destination: int) -> None:
    if error.message != "Place lifecycle refused":
        return
    relative = error.data.get("diagnosticFile")
    if not isinstance(relative, str) or not (match := DIAGNOSTIC_NAME.fullmatch(relative)):
        return
    try:
        content = read_private_diagnostic(data / relative)
        descriptor = os.open(
            match.group(1), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=destination
        )
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)
    except (OSError, CheckError):
        report("The private Ona diagnostic could not be preserved.")
    else:
        report("The private Ona diagnostic was preserved.")


Exercise = Callable[[Kernel, Smoke, dict[str, str]], Awaitable[None]]


async def run_smoke(
    kernel: Kernel, smoke: Smoke, options: dict[str, str], perform: Exercise = exercise
) -> RpcError | CheckError | None:
    failure = None
    async with kernel.running():
        providers = (await kernel.call("kernel.places.providers"))["providers"]
        ona = [each for each in providers if each["id"] == "ona-place"]
        if len(ona) != 1 or ona[0]["reason"]:
            raise RuntimeError("The isolated kernel could not configure the Ona provider.")
        provider: Any = kernel.contributions.of(LIFECYCLE_PROVIDERS)["ona-place"].implementation
        provider.limits.running, provider.limits.total = smoke.limits
        loop = asyncio.get_running_loop()
        with anyio.CancelScope() as stop:
            for signum in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(signum, stop.cancel)
            try:
                await perform(kernel, smoke, options)
            except (RpcError, CheckError) as error:
                failure = error
            finally:
                with anyio.CancelScope(shield=True):
                    await smoke.cleanup(kernel)
    if stop.cancel_called:
        raise CheckError("The check was interrupted.")
    return failure


async def main(argv: Sequence[str], perform: Exercise = exercise) -> int:
    run = arguments(argv)
    if run.preflight:
        await inspect(run)
        return 0
    options = {} if run.from_scratch else {"source": run.source}
    if run.class_id:
        options["classId"] = run.class_id
    with (
        diagnostic_directory(run.diagnostics_dir) as evidence,
        tempfile.TemporaryDirectory(prefix="qoqpit-ona-smoke-") as directory,
    ):
        data = Path(directory)
        kernel, smoke = await prepare(run, data)
        failure = await run_smoke(kernel, smoke, options, perform)
        if isinstance(failure, RpcError) and evidence is not None:
            preserve_diagnostic(data, failure, evidence)
    if isinstance(failure, CheckError):
        raise failure
    if failure is not None:
        report_failure(failure, creating=smoke.id is None)
        return 1
    return 0


def cli(perform: Exercise = exercise) -> None:
    try:
        status = anyio.run(main, sys.argv[1:], perform)
    except CheckError as error:
        report(str(error))
        status = 1
    except Exception:  # noqa: BLE001 - never print an unexpected provider error or traceback
        report("Ona check ended with an unexpected error.")
        status = 1
    sys.exit(status)


if __name__ == "__main__":
    cli()
