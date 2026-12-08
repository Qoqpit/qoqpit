"""What a harness found of its program on the kernel's computer, for the Set-up page.

A harness that follows `CheckedHarness` says whether its program is installed, its
version and whether a login is set up on this computer, from what it learns for free: a
file on the `PATH`, a version in a path or a package file, a login variable set or a
credentials file present. A login set up is a fact of the configuration only: whether it
is still valid is never checked, since that would need the program, a model or the
network. The content of a credentials file is never read. It runs no program, calls no
model, opens no connection and starts no sign-in; what it cannot tell so it reports as
None, with the reason. `find_program` does the common part.
"""

import json
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol, runtime_checkable

import anyio.to_thread

from qoqpit.kernel.setup_lines import SetupButton, SetupLine

VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-+.][0-9A-Za-z.-]+)?")
PACKAGE_DEPTH = 4
"""How many folders above a program its `package.json` is looked for."""
PACKAGE_SIZE = 1_000_000
UNCHECKED = "Whether it is still valid is not checked here; a session shows it."


@dataclass(frozen=True)
class HarnessSetup:
    """What a harness found of its program on the kernel's computer."""

    installed: bool | None
    """Whether its program is there; None when that cannot be told for free."""
    version: str | None = None
    login: bool | None = None
    """Whether a login is set up on this computer: a login variable set, or a credentials
    file present where the program keeps its login. Never whether that login is valid.
    None when it cannot be told for free, as when the login is kept in a keyring."""
    trace: str | None = None
    """What shows the login set up, in words, such as "ANTHROPIC_API_KEY is set"."""
    unknown: str | None = None
    """Why `installed` or `login` is None, in words."""
    problem: str | None = None
    """Why the program found cannot run, in words; the line is then broken."""
    install: str | None = None
    """How to install the program, in words."""
    sign_in: str | None = None
    """How to sign in, in words."""
    help: str | None = None
    """An address that tells how to install the program and sign in."""


@runtime_checkable
class CheckedHarness(Protocol):
    """A harness that says what it found of its program, for free and changing nothing."""

    async def check_setup(self) -> HarnessSetup: ...


@dataclass(frozen=True)
class Program:
    path: Path
    """Where it was found on the `PATH`."""
    version: str | None = None
    problem: str | None = None
    """Why what was found cannot run, in words."""


async def find_program(name: str, search: str | None = None) -> Program | None:
    """The program `name` on `search`, the kernel's `PATH` unless given, with its version
    where its path or the `package.json` of its package names one; None when absent."""
    return await anyio.to_thread.run_sync(found_program, name, search)


def found_program(name: str, search: str | None = None) -> Program | None:
    folders = search if search is not None else os.environ.get("PATH", os.defpath)
    found = shutil.which(name, path=folders)
    if found is not None:
        path = Path(found)
        return Program(path, program_version(path.resolve()))
    for folder in filter(None, folders.split(os.pathsep)):
        path = Path(folder) / name
        if path.is_symlink() and not path.exists():
            return Program(path, problem=f"{path} points to a file that is gone.")
        if path.is_file():
            return Program(path, problem=f"{path} cannot be run.")
    return None


def program_version(target: Path) -> str | None:
    for part in reversed(target.parts):
        if VERSION.fullmatch(part):
            return part
    for folder in list(target.parents)[:PACKAGE_DEPTH]:
        package = folder / "package.json"
        try:
            if not package.is_file() or package.stat().st_size > PACKAGE_SIZE:
                continue
            value = json.loads(package.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        version = value.get("version") if isinstance(value, dict) else None
        return version if isinstance(version, str) and VERSION.fullmatch(version) else None
    return None


def with_login(found: HarnessSetup, checked: tuple[bool | None, str | None]) -> HarnessSetup:
    """`found` with what a harness's login check gave: whether a login is set up, and
    what shows it when it is, or why that is not known when it is None."""
    login, words = checked
    return replace(
        found,
        login=login,
        trace=words if login else None,
        unknown=words if login is None else found.unknown,
    )


def harness_line(id: str, name: str, found: HarnessSetup | None) -> SetupLine:
    """The line of a harness, worded alike for every harness from what it found."""
    line = SetupLine(id=f"harness.{id}", title=name, state="unknown", reason="")
    if found is None:
        return line.model_copy(update={"reason": f"{name} does not say whether it is ready."})
    button = None if found.help is None else SetupButton(label="Open the guide", url=found.help)
    version = f"version {found.version}" if found.version else "version unknown"
    if found.problem is not None:
        reason, todo, state = found.problem, found.install, "broken"
    elif found.installed is None:
        reason, todo, state = f"Whether it is installed is not known: {found.unknown}", None, None
    elif not found.installed:
        reason, todo, state = "Not installed on this computer.", found.install, "missing"
    elif found.login is None:
        reason = f"Installed, {version}; whether a login is set up is not known: {found.unknown}"
        todo, state = None, None
    elif not found.login:
        reason = f"Installed, {version}; no login is set up on this computer."
        todo, state = found.sign_in, "missing"
    else:
        trace = f" ({found.trace})" if found.trace else ""
        reason = f"Installed, {version}; a login is set up{trace}. {UNCHECKED}"
        todo, state, button = None, "ready", None
    return line.model_copy(
        update={"reason": reason, "todo": todo, "state": state or "unknown", "button": button}
    )
