"""Verify the workspace and account of the terminal waiting for Claude Code trust."""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

PROJECT_FILES = (".claude", ".mcp.json", "CLAUDE.md", "CLAUDE.local.md")
PROJECT_ACCESS = (
    "allowedTools",
    "additionalDirectories",
    "permissions",
    "hooks",
    "mcpServers",
    "enabledMcpjsonServers",
    "mcpContextUris",
    "hasClaudeMdExternalIncludesApproved",
)


def mode(path: Path) -> int:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def project_access(profile: Path, scope: tuple[Path, ...]) -> bool:
    try:
        projects = json.loads(profile.read_text(encoding="utf-8")).get("projects", {})
    except FileNotFoundError:
        return False
    return any(projects.get(str(folder), {}).get(key) for folder in scope for key in PROJECT_ACCESS)


def status(cwd: Path, home: Path, config: Path) -> str:
    if cwd in (home, config) or cwd.parent == cwd:
        return "scope"
    scope = (cwd, *cwd.parents)
    if any(mode(parent / ".git") for parent in cwd.parents):
        return "scope"
    git = mode(cwd / ".git")
    if git and (not stat.S_ISDIR(git) or git_root(cwd) != cwd):
        return "scope"
    if any(
        mode(parent / name) for parent in scope for name in PROJECT_FILES if parent / name != config
    ):
        return "project"
    profiles = {home / ".claude.json", config / ".claude.json"}
    if any(project_access(profile, scope) for profile in profiles):
        return "project"
    return "ordinary"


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


def inspect(pid: str, folder: str) -> tuple[str, str]:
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
        return str(cwd), "scope"
    home = (cwd / paths["HOME"]).resolve(strict=True)
    expected = Path(folder)
    if expected.is_absolute() and expected.resolve(strict=True) != cwd:
        return str(cwd), "scope"
    config = (cwd / (paths.get("CLAUDE_CONFIG_DIR") or home / ".claude")).resolve()
    return str(cwd), status(cwd, home, config)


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
