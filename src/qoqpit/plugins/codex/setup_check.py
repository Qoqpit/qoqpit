"""What Codex is on this computer, found for free: `codex` on the kernel's `PATH`, its
version from its package, and whether its file login is there, by the presence of
`auth.json` in its home, whose content is never read. Nothing is run, so nothing can ask,
sign in or call a model."""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import anyio.to_thread

from qoqpit.plugin_api import HarnessSetup, find_program

HELP = "https://developers.openai.com/codex/cli"
INSTALL = "Install Codex so that codex is on the PATH of the kernel's computer."
SIGN_IN = "Run codex in a terminal of this computer and sign in with ChatGPT."
KEYRING = "Codex keeps its login in the system's keyring here, which is not read."
STORES = ("keyring", "auto")


def login(environment: Mapping[str, str], home: Path) -> tuple[bool | None, str | None]:
    """Whether a login is there, or None with the reason it cannot be told."""
    folder = Path(environment.get("CODEX_HOME") or home / ".codex").expanduser()
    if (folder / "auth.json").exists():
        return True, None
    try:
        with (folder / "config.toml").open("rb") as file:
            store = tomllib.load(file).get("cli_auth_credentials_store")
    except (OSError, ValueError):
        store = None
    return (None, KEYRING) if store in STORES else (False, None)


async def check_setup(_harness: object) -> HarnessSetup:
    how = HarnessSetup(installed=False, install=INSTALL, sign_in=SIGN_IN, help=HELP)
    found = await find_program("codex")
    if found is None:
        return how
    if found.problem is not None:
        return replace(how, installed=True, problem=found.problem)
    signed_in, why = await anyio.to_thread.run_sync(login, dict(os.environ), Path.home())
    return replace(how, installed=True, version=found.version, signed_in=signed_in, unknown=why)
