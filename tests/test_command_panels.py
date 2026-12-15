"""A command a terminal agent answers with a panel, read from Claude Code's screen: a panel
taller than the terminal, whose footer is out of sight, is taken for one once the input box
goes after the command, holds the next message until the box is back, and a command the agent
writes in its conversation is not taken for one."""

import runpy
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

import qoqpit.plugin_api as api

pytestmark = pytest.mark.anyio

FOLDER = Path(__file__).parents[1] / "src/qoqpit/plugins/claude-code"
TEXT = runpy.run_path(str(FOLDER / "text.py"))
RULE = "─" * 60
BOX = f"{RULE}\r\n\u276f \r\n{RULE}\r\n  ? for shortcuts\r\n".encode()
TALL = "\r\n".join(
    ["  Settings  Status  Config  Usage  Stats", "", "  Session"]
    + [f"  Line {n} of what it shows" for n in range(40)]
    + ["  Total code changes:     0 lines added  ↓"]
).encode()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def boundary() -> api.FileBoundary:
    return api.FileBoundary("/c/conversation.jsonl", (1, 2), 640)


def look(panels: Any, screen: bytes) -> tuple[object, object]:
    question = TEXT["question_on"](screen)
    seen: tuple[object, object] = panels.seen(question, boxed=TEXT["box_text"](screen) is not None)
    return seen


async def test_a_tall_panel_without_its_footer_takes_the_command_and_holds_until_the_box() -> None:
    assert TEXT["question_on"](TALL) is None
    panels = api.CommandPanels("Claude Code", uuid4())
    panels.typed("/usage ", boundary())
    assert panels.watching()
    question, taken = look(panels, TALL)
    assert question == "question"
    assert isinstance(taken, api.ConversationEvent)
    assert (taken.kind, taken.text, taken.result) == (
        "command-result",
        "/usage",
        "Claude Code shows it in its terminal.",
    )
    assert taken.position == api.InputPosition("/c/conversation.jsonl", 640, (1, 2))
    assert look(panels, TALL) == ("question", None)
    assert look(panels, BOX) == (None, None)
    assert not panels.watching()
    assert look(panels, TALL) == (None, None)


async def test_a_command_claude_code_records_is_no_panel() -> None:
    panels = api.CommandPanels("Claude Code", uuid4())
    panels.typed("/crumbs:shorten", boundary())
    panels.recorded()
    assert not panels.watching()
    assert look(panels, TALL) == (None, None)


async def test_a_message_that_is_no_command_is_not_watched() -> None:
    panels = api.CommandPanels("Claude Code", uuid4())
    panels.typed("Hello", boundary())
    assert look(panels, TALL) == (None, None)


def test_a_title_in_the_top_border_leaves_the_input_box_readable() -> None:
    titled = " [Message 085d290f from another agent, not the per\u2026 \u2500"
    assert (
        TEXT["box_text"](f"{titled}\r\n\u276f\xa0\r\n{RULE}\r\n  ? for shortcuts\r\n".encode())
        == ""
    )
    drafted = f"{titled}\r\n\u276f\xa0fix it\r\n{RULE}\r\n".encode()
    assert TEXT["box_text"](drafted) == "fix it"


def test_a_title_after_the_count_of_hidden_rows_leaves_the_input_box_readable() -> None:
    border = "─── ↑ 4 more  [Message 085d290f from another agen… ─"
    screen = f"{border}\r\n  first\r\n  second\r\n{RULE}\r\n  ? for shortcuts\r\n".encode()
    assert TEXT["box_view"](screen) == ("first\nsecond", 4, len(RULE))


def test_a_cursor_followed_by_colour_resets_leaves_the_input_box_empty() -> None:
    screen = f"{RULE}\n\x1b[39m\u276f\xa0\x1b[7m \x1b[0m\x1b[39m\x1b[49m\n{RULE}\n".encode()
    assert TEXT["box_text"](screen) == ""
