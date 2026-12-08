"""What Claude Code is on this computer, found for free: `claude` on the kernel's `PATH`,
its version from the folder its installer keeps it in or from its package, and whether a
login is set up, by a login variable or the presence of its credentials file, whose content
is never read; on a Mac the login is in the Keychain, so a file there proves nothing.
Whether the login is still valid is not checked. Nothing is run, so nothing can ask, sign
in or call a model."""

import os
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import anyio.to_thread

from qoqpit.plugin_api import HarnessSetup, find_program, with_login

HELP = "https://docs.claude.com/en/docs/claude-code/setup"
INSTALL = "Install Claude Code so that claude is on the PATH of the kernel's computer."
SIGN_IN = "Run claude in a terminal of this computer and sign in with /login."
TOKENS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
CLOUDS = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
KEYCHAIN = (
    "on a Mac Claude Code keeps its login in the Keychain, which is not read, and a file "
    "beside it proves nothing."
)
CLOUD = "it signs in through a cloud's own account, which only a session can check."


def login(
    environment: Mapping[str, str], home: Path, platform: str
) -> tuple[bool | None, str | None]:
    """Whether a login is set up, with what shows it; or None with the reason it cannot be
    told; or False."""
    variable = next((name for name in TOKENS if environment.get(name)), None)
    if variable is not None:
        return True, f"{variable} is set"
    if any(environment.get(name) for name in CLOUDS):
        return None, CLOUD
    if platform == "darwin":
        return None, KEYCHAIN
    config = Path(environment.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser()
    if (config / ".credentials.json").exists():
        return True, f"its credentials file {config / '.credentials.json'} is there"
    return False, None


async def check_setup(_harness: object) -> HarnessSetup:
    how = HarnessSetup(installed=False, install=INSTALL, sign_in=SIGN_IN, help=HELP)
    found = await find_program("claude")
    if found is None:
        return how
    if found.problem is not None:
        return replace(how, installed=True, problem=found.problem)
    environment, home = dict(os.environ), Path.home()
    checked = await anyio.to_thread.run_sync(login, environment, home, sys.platform)
    return with_login(replace(how, installed=True, version=found.version), checked)
