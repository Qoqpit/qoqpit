"""Verify the folder and account of the terminal waiting for Codex's folder trust or its hooks
review."""

import json
import os
import stat
import sys
from pathlib import Path


def mode(path: Path) -> int:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def status(cwd: Path, home: Path, config: Path) -> str:
    # Codex saves trust for the Git repository's root, so only a root of its own is ordinary.
    if cwd in (home, config) or cwd.parent == cwd:
        return "scope"
    if any(mode(parent / ".git") for parent in cwd.parents):
        return "scope"
    if not stat.S_ISDIR(mode(cwd / ".git")):
        return "scope"
    if mode(cwd / ".codex"):
        return "project"
    return "ordinary"


def hooks_status(cwd: Path, home: Path, config: Path) -> str:
    # Codex keeps hook trust for the account, but a project's `.codex` folder can bring hooks.
    if cwd in (home, config) or cwd.parent == cwd:
        return "scope"
    if any(mode(path / ".codex") and path / ".codex" != config for path in (cwd, *cwd.parents)):
        return "project"
    return "ordinary"


def inspect(pid: str, folder: str, question: str = "folder") -> tuple[str, str]:
    proc = Path("/proc") / pid
    cwd = (proc / "cwd").resolve(strict=True)
    # Read only the account's path settings from its environment, and return no values from it.
    paths = {
        os.fsdecode(name): os.fsdecode(value)
        for field in (proc / "environ").read_bytes().split(b"\0")
        for name, _, value in [field.partition(b"=")]
        if name in {b"HOME", b"CODEX_HOME", b"GIT_DIR", b"GIT_WORK_TREE", b"GIT_COMMON_DIR"}
    }
    if any(paths.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return str(cwd), "scope"
    home = (cwd / paths["HOME"]).resolve(strict=True)
    expected = Path(folder)
    if expected.is_absolute() and expected.resolve(strict=True) != cwd:
        return str(cwd), "scope"
    config = (cwd / (paths.get("CODEX_HOME") or home / ".codex")).resolve()
    return str(cwd), (hooks_status if question == "hooks" else status)(cwd, home, config)


if __name__ == "__main__":
    try:
        sys.stdout.write(json.dumps(inspect(*sys.argv[1:4])))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        sys.exit(1)
