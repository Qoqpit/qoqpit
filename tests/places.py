"""The local place in a kernel whose data directory is a test's temporary folder."""

import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import anyio

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, Place


def socket_of(data: Path) -> Path:
    return data / "plugin-data" / "local-place" / "tmux.sock"


async def kernel_place(data: Path | None) -> Any:
    """The local place of a newly started kernel."""
    kernel = Kernel(data)
    await kernel.start()
    place: Place = kernel.contributions.of(PLACES)["local"].implementation
    return place


def local_place(data: Path) -> Any:
    return anyio.run(kernel_place, data)


@contextmanager
def own_tmux(data: Path) -> Iterator[Path]:
    """The test's own tmux server, stopped at the end; never the person's."""
    socket = socket_of(data)
    assert socket.is_relative_to(data)
    try:
        yield socket
    finally:
        tmux = shutil.which("tmux")
        if tmux is not None and socket.parent.is_dir():
            subprocess.run(
                [tmux, "-S", socket.name, "kill-server"],
                cwd=socket.parent,
                capture_output=True,
                check=False,
            )


class LocalFiles:
    def __init__(self, folder: Path) -> None:
        self.folder = str(folder)

    def write(self, path: str, data: bytes) -> None:
        Path(path).write_bytes(data)

    def append(self, path: str, data: bytes) -> None:
        with Path(path).open("ab") as file:
            file.write(data)

    def replace(self, path: str, data: bytes) -> None:
        new = Path(path + ".new")
        new.write_bytes(data)
        new.replace(path)
