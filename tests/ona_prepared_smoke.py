"""Operator-run Ona smoke with disposable host preparation and a synthetic terminal."""

import os
import shlex
import tempfile
from dataclasses import dataclass
from pathlib import Path
from subprocess import CompletedProcess
from time import monotonic

import anyio

from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Usage
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import Ends, FakeHarness, Says
from scripts.check_ona_place import (
    CheckError,
    Smoke,
    cli,
    create_running,
    online,
    phase,
    report,
    restart,
    unreachable,
    wait_for,
)
from tests.sessions import IN_A_TERMINAL, create

SSH_READY = "QOQPIT_NATIVE_SSH_READY"
PREPARED = "QOQPIT_PREREQUISITES_READY"
PREPARATION_ERRORS = {
    69: "The disposable does not have a supported package manager.",
    70: "The package manager refused or failed to install Python and tmux.",
    77: "The disposable does not grant noninteractive package installation.",
    78: "The disposable still needs Python 3.11 or later and tmux after preparation.",
}
INSTALL = r"""
ready() {
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1 &&
        tmux -V >/dev/null 2>&1
}
as_root() {
    if [ "$uid" -eq 0 ]; then "$@"; else sudo -n "$@"; fi
}
if ! ready; then
    uid=$(id -u) || exit 77
    if [ "$uid" -ne 0 ] && ! sudo -n true >/dev/null 2>&1; then exit 77; fi
    if command -v apt-get >/dev/null; then
        export DEBIAN_FRONTEND=noninteractive
        { as_root apt-get update &&
          as_root apt-get -y --no-install-recommends install python3 tmux; } >/dev/null 2>&1 ||
          exit 70
    elif command -v apk >/dev/null; then
        as_root apk add --no-cache python3 tmux >/dev/null 2>&1 || exit 70
    elif command -v dnf >/dev/null; then
        as_root dnf -y install python3 tmux >/dev/null 2>&1 || exit 70
    else
        exit 69
    fi
fi
ready || exit 78
printf '%s\n' QOQPIT_PREREQUISITES_READY
"""
MESSAGE = "Synthetic conversation before the Ona stop."


async def native_ssh(
    smoke: Smoke, id: str, scratch: Path, command: str, deadline: int
) -> CompletedProcess[bytes] | None:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in {"HOME", "PATH", "LANG", "TERM", "SSL_CERT_FILE"}
    }
    with anyio.move_on_after(deadline):
        return await anyio.run_process(
            [
                "ona",
                "--config",
                str(smoke.ona.config),
                "--context",
                smoke.ona.context,
                "environment",
                "ssh",
                id,
                "--start=false",
                "--ona-config-dir",
                str(scratch / "ssh"),
                "--global-config-path",
                str(scratch / "ssh-config"),
                "--",
                "-T",
                "-oBatchMode=yes",
                "-oForwardAgent=no",
                "sh",
                "-c",
                shlex.quote(command),
            ],
            env=environment,
            check=False,
        )
    return None


def has_marker(result: CompletedProcess[bytes] | None, marker: str) -> bool:
    return (
        result is not None
        and result.returncode == 0
        and marker.encode() in result.stdout.splitlines()
    )


async def native_ready(smoke: Smoke, id: str, scratch: Path) -> bool:
    return has_marker(await native_ssh(smoke, id, scratch, f"echo {SSH_READY}", 35), SSH_READY)


async def prepare_host(smoke: Smoke, requested: float) -> None:
    current = (await smoke.ona.inventory()).names
    id = smoke.target(current)
    if id is None or not smoke.allocated <= current.keys():
        raise CheckError("The exact disposable and its existing allocations could not be verified.")
    with tempfile.TemporaryDirectory(prefix="qoqpit-ona-native-") as directory:
        scratch = Path(directory)
        await wait_for(lambda: native_ready(smoke, id, scratch))
        report(f"Create request to first usable native Ona SSH: {monotonic() - requested:.1f} s.")
        if not await smoke.visible():
            raise CheckError("The exact disposable could not be verified before preparation.")
        report(f"Manual package preparation started for verified ID {id}.")
        before = monotonic()
        result = await native_ssh(smoke, id, scratch, INSTALL, 360)
        report(f"Manual package preparation: {monotonic() - before:.1f} s.")
    if not has_marker(result, PREPARED):
        reason = "The native package preparation did not return a readiness marker."
        if result is None:
            reason = "The native package preparation timed out."
        elif result.returncode in PREPARATION_ERRORS:
            reason = PREPARATION_ERRORS[result.returncode]
        raise CheckError(reason)


@dataclass(frozen=True)
class Trial:
    harness: FakeHarness
    id: str
    conversation: str
    terminal: str

    @property
    def ref(self) -> dict[str, str]:
        return {"id": self.id}


async def terminal_alive(place: Place, name: str) -> bool:
    return any(terminal.name == name and terminal.alive for terminal in await place.terminals())


async def saved_chat(kernel: Kernel, trial: Trial) -> bool:
    chat = await kernel.call("kernel.sessions.chat", trial.ref)
    return any(event.get("text") == MESSAGE for event in chat["events"])


async def begin_trial(kernel: Kernel, place: Place, folder: str) -> Trial:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ("/bin/sh", "-c", "exec sleep 900", "qoqpit-smoke")
    kernel.contributions.add(HARNESSES, "ona-smoke", harness)
    session = await create(kernel, place=place.id, folder=folder)
    trial = Trial(harness, session["id"], session["conversation"], session["terminal"])
    if not await terminal_alive(place, trial.terminal):
        raise CheckError("The synthetic session did not start a terminal.")
    harness.session(trial.id).play(Says(MESSAGE, Usage("ona-smoke", "fake-small")))
    await wait_for(lambda: saved_chat(kernel, trial))
    return trial


async def check_stopped(kernel: Kernel, place: Place, trial: Trial, marker: str) -> None:
    stopped = await kernel.call("kernel.sessions.get", trial.ref)
    if stopped["state"] != "interrupted" or not await saved_chat(kernel, trial):
        raise CheckError("The stopped machine did not preserve the synthetic session and chat.")
    with unreachable():
        await place.read_file(marker)
    try:
        await kernel.call("kernel.sessions.resume", trial.ref)
    except RpcError as error:
        if error.code != REFUSED or error.data.get("reason") != "the machine is stopped":
            raise
    else:
        raise CheckError("The stopped machine allowed the synthetic session to resume.")
    if not await phase(kernel, place.id, "stopped"):
        raise CheckError("The stopped machine changed phase during an ordinary read or resume.")
    report("Stopped read and resume were refused. The synthetic conversation remained readable.")


async def interrupted(kernel: Kernel, trial: Trial) -> bool:
    info = await kernel.call("kernel.sessions.get", trial.ref)
    return bool(info["state"] == "interrupted")


async def resume_trial(kernel: Kernel, place: Place, trial: Trial) -> None:
    alive = await terminal_alive(place, trial.terminal)
    report(f"Previous synthetic terminal after start: {'alive' if alive else 'absent'}.")
    if alive:
        await place.end(trial.terminal)
    trial.harness.session(trial.id).play(Ends())
    await wait_for(lambda: interrupted(kernel, trial))
    resumed = await kernel.call("kernel.sessions.resume", trial.ref)
    if (
        resumed["id"] != trial.id
        or resumed["conversation"] != trial.conversation
        or "--resume" not in trial.harness.launches[trial.id].command
        or not await terminal_alive(place, resumed["terminal"])
        or not await saved_chat(kernel, trial)
    ):
        raise CheckError("Explicit resume did not preserve the synthetic session and conversation.")
    report("Explicit resume started a terminal with the same synthetic session and conversation.")
    await kernel.call("kernel.sessions.end", trial.ref)


async def exercise(kernel: Kernel, smoke: Smoke, options: dict[str, str]) -> None:
    place, requested = await create_running(kernel, smoke, options)
    await prepare_host(smoke, requested)
    prepared = monotonic()
    await wait_for(lambda: online(place))
    report(f"Create request to first usable Qoqpit worker: {monotonic() - requested:.1f} s.")
    report(f"End of preparation to first usable Qoqpit worker: {monotonic() - prepared:.1f} s.")
    folder = await place.prepare("qoqpit-smoke", {"smoke": smoke.name.encode()})
    marker = f"{folder}/smoke"
    trial = await begin_trial(kernel, place, folder)
    await kernel.call("kernel.places.stop", {"id": place.id})
    await wait_for(lambda: phase(kernel, place.id, "stopped"))
    await check_stopped(kernel, place, trial, marker)
    await restart(kernel, place)
    if await place.read_file(marker) != smoke.name.encode():
        raise CheckError("The workspace marker did not survive the stop and start.")
    await resume_trial(kernel, place, trial)
    await place.discard("qoqpit-smoke")


if __name__ == "__main__":
    cli(exercise)
