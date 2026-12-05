"""Take a private launch environment once and use it only if the harness is signed out."""

import json
import os
import subprocess
import sys
from pathlib import Path

NATIVE_CONFIGURATION = 4


def start() -> None:
    path = Path(sys.argv[1])
    command = sys.argv[2:]
    try:
        with path.open(encoding="utf-8") as file:
            path.unlink()
            payload = json.load(file)
        checked = subprocess.run(  # noqa: S603 - the private launch file carries the harness's fixed probe
            payload["probe"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=False,
        )
        if checked.returncode == 1:
            files = str(path.parent / "files")
            os.environ.update(
                {
                    name: value.replace("{files}", files)
                    for name, value in payload["environment"].items()
                }
            )
        elif checked.returncode not in (0, NATIVE_CONFIGURATION):
            sys.exit("Could not check the existing harness login.")
        os.execvp(command[0], command)  # noqa: S606 - become the harness without putting its login on argv
    except (OSError, ValueError, subprocess.TimeoutExpired):
        sys.exit("Could not start the harness with its private login.")


if __name__ == "__main__":
    start()
