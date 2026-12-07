"""Print the rows of Claude Code's model picker as its SDK interface gives them.

Claude Code answers an `initialize` request in print mode with the models its `/model`
picker shows. Nothing is sent to a model, print mode asks no trust question, and the
session is kept nowhere. The account's own hooks are left out of this start.
"""

import json
import signal
import subprocess
import sys
from types import FrameType
from typing import IO

COMMAND = (
    "claude",
    "-p",
    "--input-format",
    "stream-json",
    "--output-format",
    "stream-json",
    "--verbose",
    "--no-session-persistence",
    "--settings",
    '{"disableAllHooks": true}',
)
REQUEST = {"type": "control_request", "request_id": "models", "request": {"subtype": "initialize"}}
WAIT = 20


def answer(given: IO[bytes], told: IO[bytes]) -> dict[str, object]:
    given.write(json.dumps(REQUEST).encode() + b"\n")
    given.flush()
    for line in told:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("type") == "control_response":
            response = message.get("response")
            return response if isinstance(response, dict) else {}
    sys.exit("Claude Code ended without listing its models")


def main() -> None:
    try:
        process = subprocess.Popen(  # noqa: S603 - Claude Code with fixed arguments, no shell
            COMMAND, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except OSError:
        sys.exit("Claude Code is not installed here")

    def late(_signal: int, _frame: FrameType | None) -> None:
        process.kill()
        sys.exit(f"Claude Code did not list its models in {WAIT} seconds")

    signal.signal(signal.SIGALRM, late)
    signal.alarm(WAIT)
    with process:
        if process.stdin is None or process.stdout is None:
            sys.exit("Claude Code could not be asked for its models")
        response = answer(process.stdin, process.stdout)
        process.stdin.close()
    signal.alarm(0)
    if response.get("subtype") != "success":
        sys.exit("Claude Code refused to list its models")
    found = response.get("response")
    sys.stdout.write(json.dumps(found.get("models") if isinstance(found, dict) else None))


if __name__ == "__main__":
    main()
