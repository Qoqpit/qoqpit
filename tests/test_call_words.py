"""The latest call under Working in a few words, as the page reads each harness's calls in a
browser: Claude Code's and Copilot's tools by the input their plugins give, and Codex's as its
plugin reads them from the lines Codex writes, its code mode's `exec` by the tool its code
calls first, a web search by what it looks for."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.codex import EXEC_MANY, EXEC_OPEN, EXEC_PATCH, EXEC_RUN, EXEC_SEARCH, load
from tests.test_chat_logic import modules_page

ROLLOUT = load("rollout")
CODE = (
    EXEC_RUN,
    EXEC_SEARCH,
    EXEC_MANY,
    EXEC_PATCH,
    EXEC_OPEN,
    "text(await tools.clock__curr_time({}));",
    "text(1 + 1);",
)


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def words(page: Page, calls: list[dict[str, Any]]) -> list[list[str]]:
    shown: list[list[str]] = page.evaluate(
        """async (calls) => {
            const { toolWords } = await import('/call-words.js');
            return calls.map((call) => Object.values(toolWords(call)));
        }""",
        calls,
    )
    return shown


def given(tool: str, value: dict[str, Any]) -> dict[str, Any]:
    """A call as the Claude Code and Copilot plugins give it: its input as JSON."""
    return {"tool": tool, "text": json.dumps(value)}


def codex(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """A call as the Codex plugin reads it from the line Codex writes."""
    event = ROLLOUT.tool_call("e1", kind, {"call_id": "c1", **payload}, datetime.now(UTC))
    return {"tool": event.tool, "text": event.text}


def test_claude_code_and_copilot_calls_read_as_the_tool_and_its_main_argument(
    page: Page,
) -> None:
    calls = [
        given("Bash", {"command": "npm test\n  -- --watch", "description": "Run them"}),
        given("Read", {"file_path": "src/app.ts", "limit": 40}),
        given("Grep", {"pattern": "retry", "path": "src"}),
        given("WebSearch", {"query": "playwright expect count"}),
        given("bash", {"command": "make check", "description": "Check"}),
        given("view", {"path": "/work/README.md"}),
        given("web_fetch", {"url": "https://example.com/docs"}),
    ]

    assert words(page, calls) == [
        ["Bash", "npm test -- --watch"],
        ["Read", "src/app.ts"],
        ["Grep", "retry"],
        ["WebSearch", "playwright expect count"],
        ["bash", "make check"],
        ["view", "/work/README.md"],
        ["web_fetch", "https://example.com/docs"],
    ]


def test_codex_calls_read_as_the_tool_its_code_calls_and_never_as_json(page: Page) -> None:
    runs = [codex("custom_tool_call", {"name": "exec", "input": code}) for code in CODE]
    calls = [
        *runs,
        codex("function_call", {"name": "exec_command", "arguments": '{"cmd": "make"}'}),
        codex("local_shell_call", {"action": {"command": ["bash", "-lc", "cargo build"]}}),
    ]

    assert [call["tool"] for call in runs] == ["exec"] * len(CODE)
    assert words(page, calls) == [
        ["exec_command", "git status --short"],
        ["web search", "codex code mode exec"],
        ["exec_command", "sed -n '1,40p' src/app.py"],
        ["apply_patch", "src/app.py"],
        ["web", "https://example.com/docs"],
        ["curr_time", ""],
        ["exec", "text(1 + 1);"],
        ["exec_command", "make"],
        ["shell", "cargo build"],
    ]
