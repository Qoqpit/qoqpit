"""The question the Claude Code stand-in asks at the start of a session started with
`--permission-mode bypassPermissions`, as Claude Code asks it before any hook, until
`$HOME/.claude.json` keeps `bypassPermissionsModeAccepted`: `No, exit` is marked first, Down
marks `Yes, I accept`, and Enter there keeps the answer. Every key it reads is added to
`$HOME/.fixture-bypass-input`; with `$HOME/.fixture-bypass-lose-key` the first key is read and
dropped, as a slow start loses one."""

import itertools
import json
import os
import sys
import tty
from pathlib import Path

KNOWN = Path.home() / ".claude.json"
INPUT = Path.home() / ".fixture-bypass-input"
LOSE = Path.home() / ".fixture-bypass-lose-key"
ROWS = (
    " WARNING: Claude Code running in Bypass Permissions mode",
    "",
    " In Bypass Permissions mode, Claude Code will not ask for your approval before running",
    " potentially dangerous commands.",
    " This mode should only be used in a sandboxed container/VM that has restricted internet",
    " access and can easily be restored if damaged.",
    "",
    " By proceeding, you accept all responsibility for actions taken while running in Bypass",
    " Permissions mode.",
    "",
    " https://code.claude.com/docs/en/security",
    "",
)


def asked(arguments: list[str]) -> bool:
    pairs = itertools.pairwise(arguments)
    if ("--permission-mode", "bypassPermissions") not in pairs:
        return False
    known = json.loads(KNOWN.read_text()) if KNOWN.exists() else {}
    return known.get("bypassPermissionsModeAccepted") is not True


def ask() -> bool:
    """Ask until answered; whether the bypass was accepted."""
    tty.setraw(0)
    yes = False
    while True:
        rows = (
            *ROWS,
            f" {'  ' if yes else '\u276f '}1. No, exit",
            f" {'\u276f ' if yes else '  '}2. Yes, I accept",
            "",
            " Enter to confirm · Esc to exit",
        )
        sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(rows))
        sys.stdout.flush()
        keys = os.read(0, 32)
        with INPUT.open("ab") as kept:
            kept.write(keys)
        if LOSE.exists() and keys:
            LOSE.unlink()
            continue
        if keys == b"\x1b[B":
            yes = True
        elif keys == b"\x1b[A":
            yes = False
        elif keys == b"\r" and yes:
            known = json.loads(KNOWN.read_text()) if KNOWN.exists() else {}
            KNOWN.write_text(json.dumps({**known, "bypassPermissionsModeAccepted": True}))
            sys.stdout.write("\x1b[2J\x1b[H")
            return True
        elif keys in {b"", b"\r", b"\x1b"}:
            return False
