"""Ask Codex's smallest model one question with `codex exec` and print its JSON events.

The working folder holds `instructions.txt`, given as developer instructions, and
`question.txt`, given on standard input; the arguments are the model and its reasoning effort,
each empty for Codex's own. The sandbox is read-only, the shell tool, web search and hooks are
off, the person's `config.toml`, rules and AGENTS.md files are left out, and the session is
kept nowhere.
"""

import json
import signal
import subprocess
import sys
from pathlib import Path
from types import FrameType

COMMAND = (
    "codex",
    "exec",
    "--json",
    "--ephemeral",
    "--skip-git-repo-check",
    "--ignore-user-config",
    "--ignore-rules",
    "--sandbox",
    "read-only",
    "-c",
    'approval_policy="never"',
    "-c",
    "features.shell_tool=false",
    "-c",
    "features.hooks=false",
    "-c",
    'web_search="disabled"',
    "-c",
    "project_doc_max_bytes=0",
)
WAIT = 45


def toml_string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def main() -> None:
    model, effort = sys.argv[1:3]
    instructions = Path("instructions.txt").read_text(encoding="utf-8")
    question = Path("question.txt").read_bytes()
    options = ["-c", f"developer_instructions={toml_string(instructions)}"]
    options += ["--model", model] if model else []
    options += ["-c", f"model_reasoning_effort={toml_string(effort)}"] if effort else []
    try:
        process = subprocess.Popen(  # noqa: S603 - Codex with fixed arguments, no shell
            (*COMMAND, *options, "-"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        sys.exit("Codex is not installed here")

    def late(_signal: int, _frame: FrameType | None) -> None:
        process.kill()
        sys.exit(f"Codex did not answer in {WAIT} seconds")

    signal.signal(signal.SIGALRM, late)
    signal.alarm(WAIT)
    output, errors = process.communicate(question)
    signal.alarm(0)
    if process.returncode != 0 and not output.strip():
        lines = errors.decode(errors="replace").strip().splitlines()
        sys.exit(lines[-1][:200] if lines else f"Codex ended with {process.returncode}")
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
