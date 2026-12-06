"""Private local repositories and a kernel with the copy plugin alone."""

import os
from pathlib import Path
from subprocess import CompletedProcess

import anyio

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.plugins import BUILT_IN, Plugins

BACKUP = "refs/heads/qoqpit-backup"


async def git(folder: Path, *args: str, check: bool = True) -> CompletedProcess[bytes]:
    env = {name: os.environ[name] for name in ("PATH", "LANG") if name in os.environ}
    env.update(GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    with anyio.fail_after(10):
        return await anyio.run_process(["git", *args], cwd=folder, env=env, check=check)


async def repository(folder: Path) -> Path:
    remote = folder / "private.git"
    await git(folder, "init", "--bare", "--template=", str(remote))
    return remote


def copy_kernel(root: Path, data: Path) -> Kernel:
    kernel = Kernel(data)
    plugins = root / "git-plugins"
    plugins.mkdir(exist_ok=True)
    link = plugins / "git-copy"
    if not link.is_symlink():
        link.symlink_to(BUILT_IN / "git-copy", target_is_directory=True)
    kernel.plugins = Plugins(kernel, [(plugins, True)])
    return kernel
