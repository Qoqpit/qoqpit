"""Publish the transcript location from the terminal's environment, then launch Copilot."""

import os
import shutil
import sys
from pathlib import Path


def main() -> None:
    conversation, *options = sys.argv[1:]
    folder = Path(__file__).parent
    home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot").expanduser()
    log = home.resolve() / "session-state" / conversation / "events.jsonl"
    pending = folder / "transcript.tmp"
    pending.write_text(str(log), encoding="utf-8")
    pending.replace(folder / "transcript")
    os.environ.pop("GH_TOKEN", None)
    program = shutil.which("copilot")
    if program is None:
        sys.exit("GitHub Copilot CLI is not installed")
    os.execv(Path(program).absolute(), ["copilot", *options])  # noqa: S606 - become the native terminal program


if __name__ == "__main__":
    main()
