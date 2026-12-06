"""Run an agent with private user settings and only the launch's explicit environment."""

import json
import os
import shutil
import sys
from pathlib import Path

PASSTHROUGH = {"PATH", "LANG", "LANGUAGE", "TERM", "COLORTERM"}
DIRS = {
    "XDG_CONFIG_HOME": ".config",
    "XDG_DATA_HOME": ".local/share",
    "XDG_STATE_HOME": ".local/state",
    "XDG_CACHE_HOME": ".cache",
    "XDG_RUNTIME_DIR": "run",
    "TMPDIR": "tmp",
}


def start() -> None:
    home, keys, *command = sys.argv[1:]
    allowed = PASSTHROUGH.union(json.loads(keys))
    environment = {
        name: value
        for name, value in os.environ.items()
        if name in allowed or name.startswith("LC_")
    }
    environment["HOME"] = home
    environment.update({name: str(Path(home) / part) for name, part in DIRS.items()})
    try:
        for name in ("XDG_RUNTIME_DIR", "TMPDIR"):
            Path(environment[name]).mkdir(mode=0o700, exist_ok=True)
        program = shutil.which("proot", path=environment.get("PATH"))
        if program is None:
            sys.exit("PRoot is no longer available on this place.")
        os.execve(  # noqa: S606 - run the selected harness inside PRoot
            Path(program).absolute(),
            ["proot", "-v", "-1", "-w", str(Path.cwd()), *command],
            environment,
        )
    except OSError:
        sys.exit("Could not start the agent in PRoot.")


if __name__ == "__main__":
    start()
