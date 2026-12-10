"""The Codex stand-in's `codex exec`: one question answered as Codex 0.174.0's `--json` events
give it, with the words of `$CODEX_HOME/fixture-answer` or else `ANSWER`, noting the arguments,
the question on its input and the folder in `$CODEX_HOME/fixture-question-asked`; with
`$CODEX_HOME/fixture-answer-fails`, the turn fails instead, as a refused request does."""

import json
import os
import sys
from pathlib import Path

ANSWER = "Release planning"
HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
THREAD = "019b0a2c-4f00-7a00-9000-0000000000aa"


def events(text: str) -> list[dict[str, object]]:
    """Codex's JSON events of a turn that answers `text`."""
    usage = {"input_tokens": 900, "cached_input_tokens": 600, "output_tokens": 7}
    return [
        {"type": "thread.started", "thread_id": THREAD},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "item_0", "type": "reasoning", "text": "…"}},
        {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": text}},
        {"type": "turn.completed", "usage": usage | {"reasoning_output_tokens": 3}},
    ]


def failed(message: str) -> list[dict[str, object]]:
    """Codex's JSON events of a turn its model refused."""
    return [
        {"type": "thread.started", "thread_id": THREAD},
        {"type": "turn.started"},
        {"type": "error", "message": f"Reconnecting... 1/5 ({message})"},
        {"type": "error", "message": message},
        {"type": "turn.failed", "error": {"message": message}},
    ]


def lines(told: list[dict[str, object]]) -> str:
    return "".join(json.dumps(event) + "\n" for event in told)


def answer_once() -> None:
    question = sys.stdin.read()
    asked = {"arguments": sys.argv[1:], "question": question, "folder": str(Path.cwd())}
    HOME.mkdir(parents=True, exist_ok=True)
    (HOME / "fixture-question-asked").write_text(json.dumps(asked))
    if (HOME / "fixture-answer-fails").exists():
        sys.stdout.write(lines(failed("unexpected status 401 Unauthorized")))
        sys.exit(1)
    answer = HOME / "fixture-answer"
    sys.stdout.write(lines(events(answer.read_text() if answer.exists() else ANSWER)))


if __name__ == "__main__":
    answer_once()
