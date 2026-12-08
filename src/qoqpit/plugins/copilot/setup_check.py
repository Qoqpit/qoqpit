"""What GitHub Copilot is on this computer, found for free: `copilot` on the kernel's
`PATH`, its version from its package, and whether a login can be set up: a token in
`COPILOT_GITHUB_TOKEN`, or none without its `config.json`. Copilot keeps a login it signed
in itself in the system's keychain or that file, which is not read, so such a login is
reported as not known. Nothing is run, so nothing can ask, sign in or call a model."""

import os
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import anyio.to_thread

from qoqpit.plugin_api import HarnessSetup, find_program, with_login

HELP = "https://docs.github.com/en/copilot/how-tos/copilot-cli"
INSTALL = "Install GitHub Copilot CLI so that copilot is on the PATH of the kernel's computer."
SIGN_IN = "Run copilot in a terminal of this computer and sign in with /login."
TOKEN = "COPILOT_GITHUB_TOKEN"  # noqa: S105 - the name of the variable, not its value
SAVED = "Copilot keeps its login in the system's keychain or its own settings, which are not read."


def login(environment: Mapping[str, str], home: Path) -> tuple[bool | None, str | None]:
    """Whether a login is set up, with what shows it; or None with the reason it cannot be
    told; or False."""
    if environment.get(TOKEN):
        return True, f"{TOKEN} is set"
    folder = Path(environment.get("COPILOT_HOME") or home / ".copilot").expanduser()
    return (None, SAVED) if (folder / "config.json").exists() else (False, None)


async def check_setup(_harness: object) -> HarnessSetup:
    how = HarnessSetup(installed=False, install=INSTALL, sign_in=SIGN_IN, help=HELP)
    found = await find_program("copilot")
    if found is None:
        return how
    if found.problem is not None:
        return replace(how, installed=True, problem=found.problem)
    checked = await anyio.to_thread.run_sync(login, dict(os.environ), Path.home())
    return with_login(replace(how, installed=True, version=found.version), checked)
