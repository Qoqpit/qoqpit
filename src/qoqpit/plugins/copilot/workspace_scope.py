"""Verify the folder and account of the terminal waiting for Copilot's folder trust."""

import json
import os
import sys
from pathlib import Path


def inspect(pid: str, folder: str) -> tuple[str, str, str]:
    proc = Path("/proc") / pid
    cwd = (proc / "cwd").resolve(strict=True)
    # Read only the account's path settings from its environment, and return no values from it.
    paths = {
        os.fsdecode(name): os.fsdecode(value)
        for field in (proc / "environ").read_bytes().split(b"\0")
        for name, _, value in [field.partition(b"=")]
        if name in {b"HOME", b"COPILOT_HOME", b"GIT_DIR", b"GIT_WORK_TREE", b"GIT_COMMON_DIR"}
    }
    if any(paths.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return str(cwd), str(cwd), "scope"
    home = (cwd / paths["HOME"]).resolve(strict=True)
    expected = Path(folder)
    if expected.is_absolute() and expected.resolve(strict=True) != cwd:
        return str(cwd), str(cwd), "scope"
    config = (cwd / (paths.get("COPILOT_HOME") or home / ".copilot")).resolve()
    # Copilot's answer for this session trusts the folder alone.
    wide = cwd in (home, config) or cwd.parent == cwd
    return str(cwd), str(cwd), "scope" if wide else "ordinary"


if __name__ == "__main__":
    try:
        sys.stdout.write(json.dumps(inspect(sys.argv[1], sys.argv[2])))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        sys.exit(1)
