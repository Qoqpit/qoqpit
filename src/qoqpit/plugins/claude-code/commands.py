"""What Claude Code takes after a slash: its own commands, which no transcript lists, and the
skills and commands it lists for the session in the transcript, a plugin's as
`<plugin>:<name>`, which win where a name is in both.

Claude Code writes the list as an `attachment` entry of type `skill_listing`: one line
`- <name>: <what it is for>` each, or the name alone when the descriptions do not all fit,
with the names in `names`; it writes another when plugins add to it. The shape is the one
the Ona cockpit reads (`read_skills` of its `terminal-chat.py`).
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import qoqpit.plugin_api as api

MENU = True
# Claude Code's own commands, as the Ona cockpit lists them: the name, what it does, and
# whether it opens a menu in the terminal (a picker or a panel to move through).
BUILT_IN: tuple[tuple[str, str, bool], ...] = (
    ("help", "Show help and the available commands", MENU),
    ("clear", "Start a new conversation with an empty context", False),
    ("compact", "Summarize the conversation to free up context", False),
    ("model", "Choose the model", MENU),
    ("config", "Open the settings", MENU),
    ("context", "Show what fills the context window", False),
    ("cost", "Show the token usage of this session", False),
    ("usage", "Show the plan usage limits", MENU),
    ("status", "Show the version, model and account", MENU),
    ("resume", "Resume an earlier conversation", MENU),
    ("rewind", "Go back to an earlier point of the conversation", MENU),
    ("memory", "Edit the memory files", MENU),
    ("mcp", "Manage the MCP servers", MENU),
    ("agents", "Manage the subagents", MENU),
    ("permissions", "Manage the tool permissions", MENU),
    ("hooks", "Manage the hooks", MENU),
    ("plugin", "Manage the plugins", MENU),
    ("add-dir", "Add a working directory", False),
    ("doctor", "Check the installation", False),
    ("export", "Export the conversation", MENU),
    ("init", "Create a CLAUDE.md for this project", False),
    ("review", "Review a pull request", False),
    ("login", "Sign in", MENU),
    ("logout", "Sign out", False),
    ("vim", "Switch the vim editing mode", False),
    ("theme", "Change the colour theme", MENU),
    ("terminal-setup", "Set up the terminal key bindings", False),
    ("todos", "Show the todo list", False),
    ("fast", "Switch fast mode", False),
    ("ide", "Manage the IDE connection", MENU),
    ("rename", "Rename the conversation", False),
    ("statusline", "Set up the status line", False),
    ("copy", "Copy the last answer", False),
    ("exit", "Leave Claude Code", False),
)
OWN = tuple(api.Command(name, about, built_in=True, menu=menu) for name, about, menu in BUILT_IN)


def listed_skills(entry: dict[str, Any]) -> list[api.Command] | None:
    """The skills a `skill_listing` entry of the main conversation lists; None for any
    other entry."""
    listing = entry.get("attachment")
    if entry.get("isSidechain") or not isinstance(listing, dict):
        return None
    if listing.get("type") != "skill_listing":
        return None
    names = listing.get("names")
    alone = names if isinstance(names, list) else []
    found = []
    for line in str(listing.get("content") or "").splitlines():
        if not line.startswith("- ") or (": " not in line and line[2:].strip() not in alone):
            continue
        name, _, about = (part.strip() for part in line[2:].partition(": "))
        plugin = name.rpartition(":")[0] or None
        found.append(api.Command(name, about, "skill", plugin=plugin))
    return found


Commands = Callable[[], Awaitable[Sequence[api.Command]]]


def listing() -> tuple[Callable[[dict[str, Any]], None], Commands]:
    """A function that takes each entry of the session's transcripts, and the session's
    `commands`: the own commands, then every skill listed so far."""
    skills: dict[str, api.Command] = {}

    def take(entry: dict[str, Any]) -> None:
        for skill in listed_skills(entry) or ():
            skills[skill.name] = skill

    async def commands() -> Sequence[api.Command]:
        listed = set(skills)
        return [*(own for own in OWN if own.name not in listed), *skills.values()]

    return take, commands
