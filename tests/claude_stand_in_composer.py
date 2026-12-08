"""The input box of the Claude Code stand-in, drawn as Claude Code 2.1.339 draws it: each line
of the draft as rows four columns narrower than the terminal, a long paste as one row, and a
draft taller than the box scrolled to its last rows under a border saying how many are hidden.
With `$HOME/.fixture-claude-composer` the stand-in keeps the box drawn while it reads keys."""

import os
import re
import sys
import tty
from collections.abc import Iterator
from pathlib import Path

PASTE = ("\x1b[200~", "\x1b[201~")
DRAFT_FIXTURE = ".fixture-claude-composer"
COLLAPSE = 800
"""Claude Code shows a paste of more characters, or of more than three lines, as one row."""


def wrapped(line: str, width: int) -> list[str]:
    """The rows Claude Code draws a line in: broken at a space, which it leaves out, and inside
    a word longer than the row."""
    rows, row = [], ""
    for word in re.findall(r" *[^ ]+", line) or [""]:
        if row and len(row) + len(word) > width:
            rows.append(row)
            row = ""
        row += word.lstrip(" ") if not row and rows else word
        while len(row) > width:
            rows.append(row[:width])
            row = row[width:]
    return [*rows, row]


def composer(draft: str) -> None:
    height, width = os.get_terminal_size(0).lines, os.get_terminal_size(0).columns
    lines = draft.split("\n")
    if len(lines) > 3 or len(draft) > COLLAPSE:
        lines = [f"[Pasted text #1 +{len(lines) - 1} lines]"]
    shown = [row for line in lines for row in wrapped(line, width - 4)]
    rows = [f"\u276f\xa0{shown[0]}", *(f"  {row}" for row in shown[1:])]
    rows = [row.rstrip(" ") for row in rows[:-1]] + rows[-1:]
    # A taller draft scrolls to its last rows and says how many are out of view above.
    hidden = max(0, len(rows) - max(3, (height - 10) // 2))
    rows = rows[hidden:]
    above = f"─── ↑ {hidden} more ".ljust(width, "─") if hidden else "─" * width
    top = height - len(rows) - 2
    contents = "\r\n".join([above, *rows, "─" * width, "  Fixture status"])
    caret = f"\x1b[{top + len(rows)};{len(rows[-1]) + 1}H"
    sys.stdout.write(f"\x1b[2J\x1b[{top};1H{contents}{caret}")
    sys.stdout.flush()


def composer_messages() -> Iterator[str]:
    tty.setraw(0)
    dedicated = (Path.home() / DRAFT_FIXTURE).exists()
    if dedicated:
        composer("")
    paste, end = (mark.encode() for mark in PASTE)
    pending = b""
    while chunk := os.read(0, 4096):
        redraw = False
        for byte in chunk:
            if byte == 0x15:
                pending = b""
            elif byte == 0x0D:
                message, pending = pending, b""
                yield message.replace(paste, b"").replace(end, b"").decode()
                if dedicated:
                    composer("")
                redraw = False
                continue
            else:
                pending += bytes([byte])
            redraw = True
        paste_started = (pending and paste.startswith(pending)) or pending.count(
            paste
        ) > pending.count(end)
        if redraw and not paste_started:
            composer(pending.replace(paste, b"").replace(end, b"").decode(errors="replace"))
