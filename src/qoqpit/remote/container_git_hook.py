#!/usr/bin/env python3
"""Hand the commit to the host before returning from an ordinary Git commit."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).absolute().parents[2]
WAIT_SECONDS = 45


def git(*args: str) -> str:
    executable = shutil.which("git")
    if executable is None:
        raise FileNotFoundError("Git is missing inside the container.")
    return subprocess.check_output(  # noqa: S603 - The session Git runs without a shell.
        [executable, *args], text=True, timeout=30
    ).rstrip("\n")


def handoff(root: Path) -> None:
    tip = git("rev-parse", "--verify", "HEAD^{commit}")
    ref = git("symbolic-ref", "--quiet", "HEAD")
    base = git("config", "--get", "qoqpit.bundleBase")
    receipt = root / "receipts" / f"{tip}.json"
    outbox = root / "outbox"
    temporary = outbox / f"{tip}.{uuid4().hex}.tmp"
    try:
        if not receipt.is_file():
            git("bundle", "create", str(temporary), f"{base}..{ref}")
            temporary.replace(outbox / f"{tip}.bundle")
        deadline = time.monotonic() + WAIT_SECONDS
        while not receipt.is_file() and time.monotonic() < deadline:
            time.sleep(0.1)
        if not receipt.is_file():
            sys.stderr.write(f"The host has yet to confirm session commit {tip}.\n")
            return
        if message := json.loads(receipt.read_text()).get("message"):
            sys.stderr.write(message + "\n")
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        handoff(ROOT)
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.stderr.write(
            "The session commit is saved locally. Git could not confirm the host update.\n"
        )
