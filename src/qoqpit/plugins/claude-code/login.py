"""Use the documented setup token and check the far side with Claude Code's own CLI."""

import os

from qoqpit.plugin_api import HarnessError, Login, LoginTransfer

TOKEN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 - the name of the variable, not its value
PROBE = """
import json
import os
import subprocess
import sys
from pathlib import Path

try:
    check = subprocess.run(
        ["claude", "auth", "status"], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
    )
    info = json.loads(check.stdout)
    if check.returncode == 0 and info.get("loggedIn") is True:
        sys.exit(0)
    if check.returncode == 1 and info.get("loggedIn") is False:
        config = Path(info.get("configDirectory") or
                      os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
        try:
            (config / ".credentials.json").lstat()
        except FileNotFoundError:
            sys.exit(1)
except (OSError, ValueError, AttributeError, TypeError, subprocess.TimeoutExpired):
    pass
sys.exit(2)
"""


def transfer() -> LoginTransfer:
    token = os.environ.get(TOKEN_VARIABLE)
    if not token:
        raise HarnessError(
            "Claude Code has no portable login on this computer; set CLAUDE_CODE_OAUTH_TOKEN "
            "from claude setup-token."
        )
    return LoginTransfer({TOKEN_VARIABLE: token})


LOGIN = Login(("python3", "-I", "-c", PROBE), transfer)
