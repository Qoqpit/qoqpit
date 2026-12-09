"""Publish the transcript location from the terminal's environment, then launch Copilot.

Given `--qoqpit-copy-of=<conversation>` first, it first makes the conversation it launches
a copy of that one, as Copilot's `/fork` does (conversation_copy.py)."""

import json
import os
import shutil
import sys
from pathlib import Path

COPY_OF = "--qoqpit-copy-of="
HELD = shutil.ignore_patterns("inuse.*", "session.db*", "*.lock")
"""What marks the process that holds a conversation, which the copy does not take."""


def copied(state: Path, source: str, conversation: str) -> None:
    """Copy the conversation `source`'s folder to `conversation`'s, with the new id in the
    log's first line and in `workspace.yaml`; the log is cut at its last whole line, as its
    agent may be writing it. A copy made by an earlier start of this launch is kept."""
    made = state / conversation
    if made.exists():
        return
    if not (state / source / "events.jsonl").is_file():
        sys.exit("GitHub Copilot's conversation to copy is not on this computer")
    making = state / f".{conversation}.copying"
    shutil.rmtree(making, ignore_errors=True)
    shutil.copytree(state / source, making, ignore=HELD)
    log = making / "events.jsonl"
    text = log.read_text(encoding="utf-8")
    head, _, rest = text[: text.rfind("\n") + 1].partition("\n")
    try:
        start = json.loads(head)
    except ValueError:
        start = None
    data = start.get("data") if isinstance(start, dict) else None
    if not isinstance(data, dict) or start.get("type") != "session.start":
        shutil.rmtree(making)
        sys.exit("GitHub Copilot's log does not begin with its conversation's start")
    data["sessionId"] = conversation
    log.write_text(json.dumps(start, separators=(",", ":")) + "\n" + rest, encoding="utf-8")
    about = making / "workspace.yaml"
    if about.is_file():
        lines = about.read_text(encoding="utf-8").split("\n")
        renamed = [f"id: {conversation}" if line == f"id: {source}" else line for line in lines]
        about.write_text("\n".join(renamed), encoding="utf-8")
    making.rename(made)


def main() -> None:
    conversation, *options = sys.argv[1:]
    folder = Path(__file__).parent
    home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot").expanduser()
    if options and options[0].startswith(COPY_OF):
        copied(home.resolve() / "session-state", options.pop(0).removeprefix(COPY_OF), conversation)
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
