"""Shell preparation before an eligible Ona machine starts its Python worker."""

import json
import shlex
from collections.abc import Callable

from qoqpit.plugin_api import SshPreparation

PREPARING = "Installing Python and tmux on the Ona machine"
INSTALL_TIMEOUT = 360.0
TIMEOUT_REASON = "The Ona machine timed out while installing Python and tmux."
REFUSALS = {
    69: "The Ona machine does not have a supported package manager.",
    70: "The Ona machine's package manager failed to install Python or tmux.",
    77: "The Ona machine does not allow package installation without a password.",
    78: "The Ona machine still needs Python 3.11 or later and tmux after installation.",
}
FAILURES = frozenset((*REFUSALS.values(), TIMEOUT_REASON))

# The caller supplies qoqpit_installing to report progress before package commands
# and translates failure from qoqpit_prepare_packages into a transport refusal.
INSTALL = r"""
qoqpit_has_python() {
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' </dev/null >/dev/null 2>&1
}
qoqpit_has_tmux() {
    tmux -V </dev/null >/dev/null 2>&1
}
qoqpit_as_root() {
    if [ "$qoqpit_uid" -eq 0 ]; then "$@"; else sudo -n "$@"; fi
}
qoqpit_prepare_packages() {
    set --
    qoqpit_has_python || set -- "$@" python3
    qoqpit_has_tmux || set -- "$@" tmux
    if [ "$#" -eq 0 ]; then return 0; fi

    if command -v apt-get >/dev/null; then qoqpit_manager=apt
    elif command -v apk >/dev/null; then qoqpit_manager=apk
    elif command -v dnf >/dev/null; then qoqpit_manager=dnf
    else return 69
    fi
    qoqpit_uid=$(id -u </dev/null 2>/dev/null) || return 77
    if [ "$qoqpit_uid" -ne 0 ] && ! sudo -n true </dev/null >/dev/null 2>&1; then return 77; fi

    qoqpit_installing || return 70
    case "$qoqpit_manager" in
        apt)
            qoqpit_as_root apt-get update &&
                qoqpit_as_root env DEBIAN_FRONTEND=noninteractive \
                    apt-get -y --no-install-recommends install "$@" ;;
        apk) qoqpit_as_root apk add --no-cache "$@" ;;
        dnf) qoqpit_as_root dnf -y install "$@" ;;
    esac </dev/null >/dev/null 2>&1 || return 70
    qoqpit_has_python && qoqpit_has_tmux || return 78
}
"""


def frame(kind: str, message: str | None) -> str:
    return shlex.join(["printf", "%s\\n", json.dumps([0, kind, message])])


def command() -> str:
    cases = "\n".join(
        f"        {status}) {frame('unreachable', reason)} ;;"
        for status, reason in REFUSALS.items()
    )
    return f"""{INSTALL}
qoqpit_installing() {{ {frame("preparing", None)}; }}
qoqpit_prepare_packages || {{
    qoqpit_status=$?
    case "$qoqpit_status" in
{cases}
    esac
    exit "$qoqpit_status"
}}
"""


def preparation(refused: Callable[[str], None]) -> SshPreparation:
    def remember(reason: str) -> None:
        if reason in FAILURES:
            refused(reason)

    return SshPreparation(command(), PREPARING, INSTALL_TIMEOUT, TIMEOUT_REASON, remember)
