"""What Codex takes in its message box: its own commands after a slash, which no rollout
lists, and its skills after a dollar sign, as its rollout tells the model of them.

Codex 0.169.0 tells them in a message to the model holding `<skills_instructions>`: under
`### Available skills`, one line `- <name>: <what it is for> (file: <path>)` each, as the Ona
cockpit reads it (`codex_skills` of its `terminal-chat.py`). Codex 0.174.0 also keeps the
host's skills in its `world_state` entry (`state.host_skills.body`), which the recorded
fixture shortens; the same lines are read from there. The newest list read wins.
"""

import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import qoqpit.plugin_api as api

MENU = True
# Codex's own commands, as its list after a slash shows them (0.169.0, as the Ona cockpit
# lists them): the name, what it does, and whether it opens a menu in the terminal.
BUILT_IN: tuple[tuple[str, str, bool], ...] = (
    ("model", "Choose the model and reasoning effort", MENU),
    ("permissions", "Choose what Codex is allowed to do", MENU),
    ("plan", "Switch to Plan mode", False),
    ("compact", "Summarize the conversation to free up context", False),
    ("clear", "Clear the terminal and start a new chat", False),
    ("new", "Start a new chat", False),
    ("resume", "Resume a saved chat", MENU),
    ("fork", "Fork the current chat", False),
    ("side", "Start a side conversation", False),
    ("rename", "Rename the thread", False),
    ("status", "Show the session configuration and token usage", False),
    ("usage", "View the account usage", False),
    ("recap", "Summarize the conversation now", False),
    ("goal", "Set or view the goal of a long-running task", False),
    ("review", "Review the current changes and find issues", MENU),
    ("diff", "Show the git diff, untracked files included", False),
    ("init", "Create an AGENTS.md with instructions for Codex", False),
    ("mention", "Mention a file", MENU),
    ("skills", "Use skills", MENU),
    ("presets", "Run or save reusable prompts and commands", MENU),
    ("agents", "Open the agent command center", MENU),
    ("approve", "Approve one retry of a recent auto-review denial", False),
    ("ps", "List the background terminals", False),
    ("stop", "Stop all background terminals", False),
    ("mcp", "List the MCP tools", False),
    ("plugins", "Browse the plugins", MENU),
    ("hooks", "View and manage the lifecycle hooks", MENU),
    ("memories", "Configure memory use and generation", MENU),
    ("config", "Configure the preferences", MENU),
    ("experimental", "Toggle experimental features", MENU),
    ("fast", "Switch fast mode", False),
    ("copy", "Copy the last answer or part of it", False),
    ("export", "Export the conversation as markdown", False),
    ("archive", "Archive this session", False),
    ("delete", "Delete this session for good", False),
    ("cd", "Change the working directory", False),
    ("pwd", "Show the working directory", False),
    ("worktree", "Go on in a new git worktree", False),
    ("ide", "Include the context of the IDE", False),
    ("import", "Import the setup and recent chats from Claude Code", False),
    ("warnings", "View the kept warnings", False),
    ("statusline", "Configure the status line", MENU),
    ("title", "Configure the terminal title", MENU),
    ("theme", "Choose a syntax highlighting theme", MENU),
    ("keymap", "Remap the shortcuts", MENU),
    ("vim", "Switch the vim editing mode", False),
    ("raw", "Switch raw scrollback mode", False),
    ("tui", "Choose the TUI mode of the next launch", MENU),
    ("voice", "Start or stop voice", False),
    ("daemon", "Manage the local background server", MENU),
    ("feedback", "Send feedback", MENU),
    ("logout", "Sign out", False),
    ("exit", "Leave Codex", False),
)
OWN = tuple(api.Command(name, about, built_in=True, menu=menu) for name, about, menu in BUILT_IN)
SKILL = re.compile(r"^- ([^\s:][^\n]*?): (.*?) \(file: [^)\n]*\)$", re.MULTILINE)
HEADING = "### Available skills"
NEXT = re.compile(r"^#+ ", re.MULTILINE)


def skills_in(text: str) -> list[api.Command]:
    """The skills listed under the heading of `text`, up to the next heading, each taken
    after `$`."""
    listed = text.split(HEADING, 1)[-1].split("</skills_instructions>", 1)[0]
    listed = NEXT.split(listed, maxsplit=1)[0]
    found = []
    for name, about in SKILL.findall(listed):
        plugin = name.rpartition(":")[0] or None
        found.append(api.Command(name, " ".join(about.split()), "skill", "$", plugin=plugin))
    return found


def told(entry: dict[str, Any]) -> str | None:
    """The text of a rollout entry that tells the model of its skills, if it is one."""
    payload = entry.get("payload")
    if not isinstance(payload, dict):
        return None
    if entry.get("type") == "world_state":
        state = payload.get("state")
        host = state.get("host_skills") if isinstance(state, dict) else None
        body = host.get("body") if isinstance(host, dict) else None
        return body if isinstance(body, str) and HEADING in body else None
    if entry.get("type") != "response_item" or payload.get("type") != "message":
        return None
    content = payload.get("content")
    for part in content if isinstance(content, list) else ():
        text = part.get("text") if isinstance(part, dict) else None
        if isinstance(text, str) and "<skills_instructions>" in text:
            return text
    return None


Commands = Callable[[], Awaitable[Sequence[api.Command]]]


def listing() -> tuple[Callable[[dict[str, Any]], None], Commands]:
    """A function that takes each entry of the session's rollout, and the session's
    `commands`: the own commands, then the skills of the newest list read."""
    skills: list[api.Command] = []

    def take(entry: dict[str, Any]) -> None:
        if (text := told(entry)) is not None:
            skills[:] = skills_in(text)

    async def commands() -> Sequence[api.Command]:
        return [*OWN, *skills]

    return take, commands
