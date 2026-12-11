"""Verify the folder and account of the terminal waiting for Codex's folder trust or its hooks
review."""

import ctypes
import itertools
import json
import os
import stat
import sys
from pathlib import Path

CTL_KERN, KERN_ARGMAX, KERN_PROCARGS2 = 1, 8, 49
COUNT = 4  # bytes of the argument count that opens the argument area
PROC_PIDVNODEPATHINFO, VNODE_INFO, MAXPATHLEN = 9, 152, 1024
VNODE_PATH_INFO = 2 * (VNODE_INFO + MAXPATHLEN)  # the working and the root folder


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


def process(pid: str) -> tuple[Path, list[bytes]]:
    """The process's working folder and the environment it was started with, each field
    `NAME=value`: from /proc on Linux, and on macOS from libproc and the kernel's argument area."""
    if sys.platform == "darwin":
        return darwin_folder(pid), darwin_environment(int(pid))
    proc = Path("/proc") / pid
    return (proc / "cwd").resolve(strict=True), (proc / "environ").read_bytes().split(b"\0")


def darwin_folder(pid: str) -> Path:
    # `struct proc_vnodepathinfo` opens with the working folder's `struct vnode_info_path`: a
    # `struct vnode_info`, then the path.
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    info = ctypes.create_string_buffer(VNODE_PATH_INFO)
    filled = libproc.proc_pidinfo(
        int(pid), PROC_PIDVNODEPATHINFO, ctypes.c_uint64(0), info, VNODE_PATH_INFO
    )
    if filled != VNODE_PATH_INFO:
        raise OSError(ctypes.get_errno(), "proc_pidinfo")
    name = info.raw[VNODE_INFO : VNODE_INFO + MAXPATHLEN].partition(b"\0")[0]
    if not name.startswith(b"/"):
        raise ValueError("Unknown working folder")
    return Path(os.fsdecode(name)).resolve(strict=True)


def darwin_environment(pid: int) -> list[bytes]:
    libc = ctypes.CDLL(None, use_errno=True)
    largest = ctypes.c_int()
    sysctl(libc, [CTL_KERN, KERN_ARGMAX], ctypes.byref(largest), ctypes.sizeof(largest))
    area = ctypes.create_string_buffer(largest.value)
    length = sysctl(libc, [CTL_KERN, KERN_PROCARGS2, pid], area, largest.value)
    return environment_fields(area.raw[:length])


def sysctl(libc: ctypes.CDLL, name: list[int], into: object, size: int) -> int:
    mib = (ctypes.c_int * len(name))(*name)
    length = ctypes.c_size_t(size)
    if libc.sysctl(mib, len(name), into, ctypes.byref(length), None, 0) != 0:
        raise OSError(ctypes.get_errno(), "sysctl")
    return length.value


def environment_fields(area: bytes) -> list[bytes]:
    """The environment in macOS's argument area: the number of arguments, the executable's path,
    the zeros after it, the arguments, then the environment up to an empty field."""
    if len(area) < COUNT:
        raise ValueError("Unknown argument area")
    count = int.from_bytes(area[:COUNT], sys.byteorder)
    start = area.index(b"\0", COUNT)
    while start < len(area) and area[start] == 0:
        start += 1
    fields = area[start:].split(b"\0")
    if count < 1 or len(fields) <= count:
        raise ValueError("Unknown argument area")
    return list(itertools.takewhile(bool, fields[count:]))


def inspect(pid: str, folder: str) -> tuple[str, str, str]:
    cwd, environment = process(pid)
    # Read only the account's path settings from its environment, and return no values from it.
    paths = {
        os.fsdecode(name): os.fsdecode(value)
        for field in environment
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
