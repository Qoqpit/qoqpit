"""What Codex is on this computer, found for free: `codex` on the kernel's `PATH`, its
version from its package, and whether its file login is set up, by the presence of
`auth.json` in its home, whose content is never read. When its settings choose the
system's keyring (`cli_auth_credentials_store` "keyring", or "auto", which prefers it),
an `auth.json` beside it may be old and proves nothing. Whether the login is still valid
is not checked. Nothing is run, so nothing can ask, sign in or call a model."""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import anyio.to_thread

from qoqpit.plugin_api import HarnessSetup, find_program, with_login

HELP = "https://developers.openai.com/codex/cli"
INSTALL = "Install Codex so that codex is on the PATH of the kernel's computer."
SIGN_IN = "Run codex in a terminal of this computer and sign in with ChatGPT."
KEYRING = (
    "Codex keeps its login in the system's keyring here, which is not read, and an "
    "auth.json beside it proves nothing."
)
STORES = ("keyring", "auto")


def login(environment: Mapping[str, str], home: Path) -> tuple[bool | None, str | None]:
    """Whether a login is set up, with what shows it; or None with the reason it cannot be
    told; or False."""
    folder = Path(environment.get("CODEX_HOME") or home / ".codex").expanduser()
    try:
        with (folder / "config.toml").open("rb") as file:
            store = tomllib.load(file).get("cli_auth_credentials_store")
    except (OSError, ValueError):
        store = None
    if store in STORES:
        return None, KEYRING
    if (folder / "auth.json").exists():
        return True, f"its login file {folder / 'auth.json'} is there"
    return False, None


async def check_setup(_harness: object) -> HarnessSetup:
    how = HarnessSetup(installed=False, install=INSTALL, sign_in=SIGN_IN, help=HELP)
    found = await find_program("codex")
    if found is None:
        return how
    if found.problem is not None:
        return replace(how, installed=True, problem=found.problem)
    checked = await anyio.to_thread.run_sync(login, dict(os.environ), Path.home())
    return with_login(replace(how, installed=True, version=found.version), checked)
