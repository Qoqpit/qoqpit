"""Git commands for moving objects between the session and its host checkout."""

import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from qoqpit.kernel.places import PlaceError

GIT_TIMEOUT = 30


def git(
    folder: Path,
    *args: str,
    index: Path | None = None,
    extra: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update(
        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1"
    )
    if index is not None:
        environment["GIT_INDEX_FILE"] = str(index)
    environment.update(extra or {})
    executable = shutil.which("git")
    if executable is None:
        raise PlaceError("Git is not installed on this computer.")
    try:
        return subprocess.run(  # noqa: S603 - Git is resolved on the host PATH and called directly.
            [
                executable,
                "-C",
                str(folder),
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "core.fsmonitor=false",
                *args,
            ],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PlaceError("Git could not finish the container session's update.") from error


def value(result: subprocess.CompletedProcess[bytes], reason: str) -> str:
    if result.returncode:
        raise PlaceError(reason)
    return os.fsdecode(result.stdout.removesuffix(b"\n"))
