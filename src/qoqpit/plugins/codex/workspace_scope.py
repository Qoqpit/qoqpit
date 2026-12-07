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


def repository_root(cwd: Path) -> Path:
    """The folder, or the root of the Git repository it is in, the main repository's for a linked
    worktree, found from the files alone."""
    for path in (cwd, *cwd.parents):
        git = mode(path / ".git")
        if stat.S_ISDIR(git):
            return path
        if git:
            return worktree_root(path / ".git")
    return cwd


def worktree_root(link: Path) -> Path:
    # A linked worktree's `.git` file names its folder in the main repository's `.git/worktrees`.
    if not stat.S_ISREG(mode(link)):
        raise ValueError("Unknown Git link")
    match link.read_text(encoding="utf-8").splitlines():
        case [line] if line.startswith("gitdir: "):
            gitdir = (link.parent / line.removeprefix("gitdir: ")).resolve(strict=True)
        case _:
            raise ValueError("Unknown Git link")
    common = (gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()).resolve(
        strict=True
    )
    if common.name != ".git" or gitdir.parent != common / "worktrees":
        raise ValueError("Unknown Git worktree")
    return common.parent


def status(cwd: Path, home: Path, config: Path) -> tuple[Path, str]:
    # Codex keeps trust for the root of the Git repository a folder is in, else for the folder.
    root = repository_root(cwd)
    if any(path in (home, config) or path.parent == path for path in (cwd, root)):
        return root, "scope"
    return root, "ordinary"


def inspect(pid: str, folder: str) -> tuple[str, str, str]:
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
        return str(cwd), str(cwd), "scope"
    home = (cwd / paths["HOME"]).resolve(strict=True)
    expected = Path(folder)
    if expected.is_absolute() and expected.resolve(strict=True) != cwd:
        return str(cwd), str(cwd), "scope"
    config = (cwd / (paths.get("CODEX_HOME") or home / ".codex")).resolve()
    root, kind = status(cwd, home, config)
    return str(cwd), str(root), kind


if __name__ == "__main__":
    try:
        sys.stdout.write(json.dumps(inspect(sys.argv[1], sys.argv[2])))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        sys.exit(1)
