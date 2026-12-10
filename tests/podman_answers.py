"""A Podman stand-in that answers as Podman does on a computer where it cannot run sessions
for one reason or another, the answer chosen by the word in its folder's `answer` file."""

import sys
from pathlib import Path

BLOCKED = "cannot clone: Operation not permitted\nError: cannot re-exec process\n"
SCRIPT = """
import json, sys, time
from pathlib import Path

folder = Path({folder!r})
args = sys.argv[1:]
with open(folder / "calls", "a") as log:
    log.write(json.dumps(args) + "\\n")
answer = (folder / "answer").read_text().strip()
if args[1:2] == ["info"]:
    if answer == "silent":
        time.sleep(60)
    if answer == "namespaces":
        sys.stderr.write({blocked!r})
        sys.exit(125)
    if answer == "broken":
        sys.stderr.write("Error: an untrusted diagnostic\\n")
        sys.exit(125)
    print("false" if answer == "root" else "true")
    sys.exit(0)
if args[1:3] == ["image", "exists"]:
    sys.exit(1 if answer == "image" else 0)
print("[]")
"""


def podman_answering(folder: Path, answer: str) -> Path:
    """Put the stand-in `podman` into `folder`, answering as `answer` says ("rootless",
    "root", "namespaces", "image", "silent" or "broken"), and return the file that names
    the answer, which a test may change."""
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "podman"
    program.write_text(f"#!{sys.executable}\n" + SCRIPT.format(folder=str(folder), blocked=BLOCKED))
    program.chmod(0o700)
    said = folder / "answer"
    said.write_text(answer)
    return said


def info_calls(folder: Path) -> int:
    """How many times Podman was asked whether it runs rootless."""
    calls = folder / "calls"
    lines = calls.read_text().splitlines() if calls.exists() else []
    return sum(1 for line in lines if '"info"' in line)
