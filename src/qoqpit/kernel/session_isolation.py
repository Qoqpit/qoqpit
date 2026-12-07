"""Start a terminal's agent in PRoot with the session's own user settings."""

import json
from collections.abc import Collection, Sequence
from dataclasses import replace
from pathlib import Path

from qoqpit.kernel.harnesses import Harness, HarnessError
from qoqpit.kernel.places import Place, PlaceError, TerminalSpec
from qoqpit.kernel.session_records import SessionRecord

RUN = (Path(__file__).parents[1] / "remote" / "proot_agent.py").read_text(encoding="utf-8")
HOME_MARKER = ".qoqpit-proot"


def isolation_folder(session: str) -> str:
    return f"{session}-proot"


async def require_proot(place: Place, harness: Harness) -> None:
    if not harness.capabilities.terminal:
        raise HarnessError(f"{harness.name} does not run in a terminal and cannot use PRoot")
    try:
        result = await place.run(["proot", "-v", "-1", "/bin/true"], 8)
    except (OSError, PlaceError) as error:
        raise HarnessError(f"PRoot could not run in {place.name}: {error}") from error
    if result.exit_code != 0 or result.timed_out:
        raise HarnessError(
            f"{place.name} cannot run PRoot. Install PRoot on a Linux place that supports it."
        )


async def isolation_home(place: Place, record: SessionRecord) -> str:
    if record.proot_home is not None:
        try:
            await place.read_file(f"{record.proot_home}/{HOME_MARKER}")
        except FileNotFoundError as error:
            raise HarnessError(
                f"the session's PRoot settings are missing in {place.name}"
            ) from error
        return record.proot_home
    return await place.prepare(isolation_folder(record.id), {HOME_MARKER: b""})


def isolated(command: Sequence[str], home: str, keys: Collection[str] = ()) -> tuple[str, ...]:
    """`command` in PRoot with the user settings in `home`, given only the usual environment
    variables and those named in `keys`."""
    return ("python3", "-I", "-c", RUN, home, json.dumps(sorted(keys)), *command)


def in_proot(spec: TerminalSpec, home: str) -> TerminalSpec:
    keys = spec.environment.keys() | spec.secrets.keys()
    return replace(spec, command=isolated(spec.command, home, keys))
