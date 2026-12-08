"""Ask Claude Code's smallest model one question in print mode and print its JSON result.

The working folder holds `instructions.txt`, given as the whole system prompt, and
`question.txt`, given on standard input. The model gets no tool, MCP server, skill or
command, the account's hooks, memory and CLAUDE.md files are left out, and the session is
kept nowhere.
"""

import json
import signal
import subprocess
import sys
from pathlib import Path
from types import FrameType

SETTINGS = {
    "disableAllHooks": True,
    "autoMemoryEnabled": False,
    "claudeMdExcludes": ["**/CLAUDE.md", "**/CLAUDE.local.md", "**/.claude/**"],
}
COMMAND = (
    "claude",
    "-p",
    "--model",
    "haiku",
    "--tools",
    "",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--settings",
    json.dumps(SETTINGS),
    "--output-format",
    "json",
    "--max-budget-usd",
    "0.05",
)
WAIT = 45


def main() -> None:
    instructions = Path("instructions.txt").read_text(encoding="utf-8")
    question = Path("question.txt").read_bytes()
    try:
        process = subprocess.Popen(  # noqa: S603 - Claude Code with fixed arguments, no shell
            (*COMMAND, "--system-prompt", instructions),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        sys.exit("Claude Code is not installed here")

    def late(_signal: int, _frame: FrameType | None) -> None:
        process.kill()
        sys.exit(f"Claude Code did not answer in {WAIT} seconds")

    signal.signal(signal.SIGALRM, late)
    signal.alarm(WAIT)
    output, _ = process.communicate(question)
    signal.alarm(0)
    if process.returncode != 0 and not output:
        sys.exit(f"Claude Code ended with {process.returncode}")
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
