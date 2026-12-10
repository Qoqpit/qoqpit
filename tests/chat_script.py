"""A scripted conversation for the chat's browser tests: words, Markdown with code, two turns
of tool calls with words between them, a failed call, and a message from another session's
agent."""

import json

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import Calls, FakeSession, Finishes, Returns, Says, Step, Takes

ANSWER = """The login form sends the password **twice**. Here is the fix:

```python
def login(form):
    return check(form["user"], form["password"])
```

- the check runs once
- the old `retry` is gone

See [the guide](https://example.com/guide)."""

SAID_BETWEEN = "Let me look at the form."
FOLLOW_UP = "Is the markup shown as text?"
MARKUP = 'Shown as text: <script>window.ran = true</script> <img src=x onerror="window.ran = true">'


def usage(reply: str) -> Usage:
    return Usage(reply, "fake-small", fresh_input=10, output=3)


def call(tool: str, given: dict[str, str], id: str, reply: str = "r1") -> Calls:
    return Calls(tool, json.dumps(given), id, usage(reply))


def steps() -> list[Step]:
    return [
        Takes("Why does the login fail?"),
        Says(SAID_BETWEEN, usage("r1")),
        call("Read", {"file_path": "src/login.py"}, "c1"),
        Returns("c1", "def login(form): ..."),
        call("Grep", {"pattern": "retry"}, "c2"),
        Returns("c2", "src/login.py:12: retry(login)"),
        call("Bash", {"command": "pytest tests/test_login.py"}, "c3"),
        Returns("c3", "1 failed", error=True),
        Says(ANSWER, usage("r1")),
        Finishes(),
        Takes(FOLLOW_UP),
        call("Edit", {"file_path": "src/login.py"}, "c4", "r2"),
        Returns("c4", "done"),
        Says(MARKUP, usage("r2")),
        Finishes(),
    ]


def play(session: FakeSession) -> None:
    session.play(*steps())


def long_steps(turns: int) -> list[Step]:
    """A long conversation: `turns` turns of a question, a tool call and an answer."""
    played: list[Step] = []
    for turn in range(turns):
        reply = f"long-{turn}"
        played += [
            Takes(f"Question {turn}"),
            call("Read", {"file_path": f"src/part_{turn}.py"}, f"call-{turn}", reply),
            Returns(f"call-{turn}", "content"),
            Says(f"Answer {turn}: the part is **fine**.", usage(reply)),
            Finishes(),
        ]
    return played
