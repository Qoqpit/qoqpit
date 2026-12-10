"""Ask Copilot's smallest model one question in prompt mode and print its JSON events, then the
usage records of its conversation, whose folder it removes.

The working folder holds `instructions.txt` and `question.txt`, given together as the prompt;
the arguments are the model and its reasoning effort, each empty for Copilot's own. The model
gets no tool and Copilot may start no process; custom instructions, built-in MCP servers, the
question form, synced history and updates are left out. `GH_TOKEN` is taken out, as the native
CLI refuses a classic token.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from types import FrameType

OPTIONS = (
    "--output-format",
    "json",
    "--available-tools",
    "--no-custom-instructions",
    "--disable-builtin-mcps",
    "--no-ask-user",
    "--sync-session=off",
    "--no-auto-update",
)
WAIT = 45


def usage_records(log: Path) -> bytes:
    """The lines of the conversation's log that record a reply's tokens."""
    try:
        lines = log.read_bytes().splitlines(keepends=True)
    except OSError:
        return b""
    found: list[bytes] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "session.usage_record":
            found.append(line.rstrip(b"\n") + b"\n")
    return b"".join(found)


def main() -> None:
    model, effort = sys.argv[1:3]
    instructions = Path("instructions.txt").read_text(encoding="utf-8")
    question = Path("question.txt").read_text(encoding="utf-8")
    conversation = str(uuid.uuid4())
    environment = {**os.environ, "COPILOT_ALLOW_PROCESS_SPAWN": "0"}
    environment.pop("GH_TOKEN", None)
    home = Path(environment.get("COPILOT_HOME") or Path.home() / ".copilot").expanduser()
    state = home.resolve() / "session-state" / conversation
    command = ["copilot", "-p", f"{instructions.strip()}\n\n{question}"]
    command += ["--model", model] if model else []
    command += ["--reasoning-effort", effort] if effort else []
    command += [*OPTIONS, "--session-id", conversation]
    try:
        process = subprocess.Popen(  # noqa: S603 - Copilot with fixed options, no shell
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
    except OSError:
        sys.exit("GitHub Copilot CLI is not installed here")

    def late(_signal: int, _frame: FrameType | None) -> None:
        process.kill()
        process.wait()
        shutil.rmtree(state, ignore_errors=True)
        sys.exit(f"GitHub Copilot did not answer in {WAIT} seconds")

    signal.signal(signal.SIGALRM, late)
    signal.alarm(WAIT)
    output, errors = process.communicate()
    signal.alarm(0)
    output += b"\n" + usage_records(state / "events.jsonl")
    shutil.rmtree(state, ignore_errors=True)
    if process.returncode != 0 and not output.strip():
        lines = errors.decode(errors="replace").strip().splitlines()
        sys.exit(lines[-1][:200] if lines else f"GitHub Copilot ended with {process.returncode}")
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
