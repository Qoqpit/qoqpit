"""Pass a harness's own login to an eligible place through its private launch files."""

import json
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path

import anyio

from qoqpit.kernel.harnesses import FILES, Harness, HarnessError, LoginTransfer
from qoqpit.kernel.places import LoginPlace, Place, PlaceError, TerminalInfo, TerminalSpec

PROBE_TIME = 8
PROTECTED = 3
NATIVE_CONFIGURATION = 4
INSTALL_TIME = 20
HANDOVER = Path(__file__).parents[1] / "remote" / "harness_login.py"


class SignedOutError(HarnessError):
    """The harness is not signed in in the place, and no login can be carried there."""


def login_folder(session: str) -> str:
    return f"{session}-login"


@dataclass(frozen=True)
class CarryLogin:
    probe: tuple[str, ...]
    transfer: LoginTransfer = field(repr=False)


async def select_login(
    harness: Harness, place: Place, folder: str, *, enabled: bool
) -> CarryLogin | None:
    login = harness.capabilities.login
    if login is None or not isinstance(place, LoginPlace):
        return None
    result = await place.run(login.probe, PROBE_TIME, folder)
    if result.exit_code in (0, NATIVE_CONFIGURATION):
        return None
    if result.exit_code == PROTECTED:
        raise HarnessError(
            f"{harness.name}'s login configuration in {place.name} cannot receive a carried login"
        )
    if result.exit_code != 1:
        raise HarnessError(f"could not check whether {harness.name} is signed in in {place.name}")
    missing = f"{harness.name} is not signed in in {place.name}"
    if not enabled:
        raise SignedOutError(f"{missing} and carrying logins is disabled")
    if not place.receives_login:
        raise SignedOutError(f"{missing} and this place cannot receive a carried login")
    if login.transfer is None:
        raise SignedOutError(f"{missing} and its login cannot be carried")
    transfer = login.transfer()
    if not transfer.environment and not transfer.files:
        raise HarnessError(f"{harness.name} has no supported login on this computer")
    return CarryLogin(tuple(login.probe), transfer)


async def stage(place: Place, spec: TerminalSpec, login: CarryLogin) -> TerminalSpec:
    files = {
        "login.json": json.dumps(
            {
                "probe": login.probe,
                "environment": dict(login.transfer.environment),
            }
        ).encode(),
        "start.py": HANDOVER.read_bytes(),
        **{f"files/{name}": data for name, data in login.transfer.files.items()},
    }
    try:
        folder = await place.prepare(login_folder(spec.name), files)
    except (OSError, PlaceError):
        raise HarnessError(f"{place.name} could not prepare a private harness login") from None
    return replace(
        spec, command=("python3", "-I", f"{folder}/start.py", f"{folder}/login.json", *spec.command)
    )


async def install_native(place: Place, spec: TerminalSpec, transfer: LoginTransfer) -> None:
    name = login_folder(spec.name)
    failure = f"{place.name} could not install or verify the harness's native login"
    try:
        folder = await place.prepare(name, transfer.files)
        command = [argument.replace(FILES, folder) for argument in transfer.installer]
        result = await place.run(command, INSTALL_TIME, spec.folder)
        if result.exit_code not in (0, NATIVE_CONFIGURATION):
            raise HarnessError(failure)
        await place.discard(name)
    except (OSError, PlaceError):
        raise HarnessError(failure) from None


async def start_with_login(
    place: Place, spec: TerminalSpec, login: CarryLogin | None
) -> TerminalInfo:
    if login is None:
        return await place.start(spec)
    try:
        if login.transfer.installer:
            await install_native(place, spec, login.transfer)
            return await place.start(spec)
        return await place.start(await stage(place, spec, login))
    except BaseException:
        with anyio.CancelScope(shield=True), suppress(OSError, PlaceError):
            await place.discard(login_folder(spec.name))
        raise
