"""Verify the workspace and account of the terminal waiting for Claude Code trust."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def mode(path: Path) -> int:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def status(cwd: Path, home: Path, config: Path) -> tuple[Path, str]:
    # Claude Code keeps trust for the root of the Git repository a folder is in.
    inside = any(mode(path / ".git") for path in (cwd, *cwd.parents))
    root = git_root(cwd) if inside else cwd
    if any(path in (home, config) or path.parent == path for path in (cwd, root)):
        return root, "scope"
    return root, "ordinary"


def git_root(cwd: Path) -> Path:
    git = shutil.which("git", path=os.defpath)
    if git is None:
        raise FileNotFoundError("Git is unavailable for checking the workspace")
    result = subprocess.run(  # noqa: S603 - fixed Git operation, with the path passed to -C
        [git, "-C", str(cwd), "rev-parse", "--show-toplevel"],
        capture_output=True,
        check=True,
        timeout=1,
    )
    return Path(os.fsdecode(result.stdout.removesuffix(b"\n"))).resolve(strict=True)


def inspect(pid: str, folder: str) -> tuple[str, str, str]:
    proc = Path("/proc") / pid
    cwd = (proc / "cwd").resolve(strict=True)
    # Read only the account's path settings from its environment, and return no values from it.
    paths = {
        os.fsdecode(name): os.fsdecode(value)
        for field in (proc / "environ").read_bytes().split(b"\0")
        for name, _, value in [field.partition(b"=")]
        if name in {b"HOME", b"CLAUDE_CONFIG_DIR", b"GIT_DIR", b"GIT_WORK_TREE", b"GIT_COMMON_DIR"}
    }
    if any(paths.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return str(cwd), str(cwd), "scope"
    home = (cwd / paths["HOME"]).resolve(strict=True)
    expected = Path(folder)
    if expected.is_absolute() and expected.resolve(strict=True) != cwd:
        return str(cwd), str(cwd), "scope"
    config = (cwd / (paths.get("CLAUDE_CONFIG_DIR") or home / ".claude")).resolve()
    root, kind = status(cwd, home, config)
    return str(cwd), str(root), kind


if __name__ == "__main__":
    try:
        sys.stdout.write(json.dumps(inspect(sys.argv[1], sys.argv[2])))
    except (
        OSError,
        ValueError,
        RuntimeError,
        AttributeError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ):
        sys.exit(1)
