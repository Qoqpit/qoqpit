"""What Copilot takes after a slash: its own commands, which its session events do not list,
and the skills it lists itself for the session's folder, a plugin's as `<plugin>:<skill>`.

Copilot lists its skills with `copilot skill list --json`: one object each, with its `name`,
`description`, `source` (`plugin` for a plugin's, whose `path` runs through
`installed-plugins/<marketplace>/<plugin>/`) and whether it is `enabled`, as the Ona cockpit
reads it (`copilot_skills` of its `terminal-chat.py`, Copilot 1.0.117). The list is asked in
the place, in the session's folder, under the Copilot home its session events are kept in,
when the commands are first wanted and again once it is older than `FRESH`; the commands
give what was read so far, so the page never waits for Copilot.
"""

import json
import re
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import PurePosixPath

import anyio

import qoqpit.plugin_api as api

MENU = True
# Copilot's own commands, as `copilot help commands` lists them (1.0.117, as the Ona cockpit
# lists them): the name, what it does, and whether it opens a menu in the terminal.
BUILT_IN: tuple[tuple[str, str, bool], ...] = (
    ("help", "Show help for the commands", False),
    ("clear", "Abandon this session and start fresh", False),
    ("new", "Start a new conversation", False),
    ("compact", "Summarize the conversation to free up context", False),
    ("model", "Choose the model for this session", MENU),
    ("config", "Open the configuration", MENU),
    ("settings", "Open the settings", MENU),
    ("context", "Show what fills the context window", False),
    ("usage", "Show the usage of this session", False),
    ("limits", "View or edit the session limits", MENU),
    ("resume", "Switch to an earlier session", MENU),
    ("rename", "Rename the session", False),
    ("fork", "Fork this session into a new one and switch to it", False),
    ("rewind", "Go back to an earlier turn", MENU),
    ("session", "View and manage sessions", MENU),
    ("share", "Share or export this session", MENU),
    ("copy", "Copy the last answer", False),
    ("plan", "Make an implementation plan before coding", False),
    ("research", "Run a deep research investigation", False),
    ("review", "Run the code review agent on the changes", False),
    ("security-review", "Scan the changes for security problems", False),
    ("rubber-duck", "Get an independent critique of the current work", False),
    ("diff", "Review the changes in the current directory", False),
    ("pr", "Work on the pull request of the current branch", False),
    ("delegate", "Send this session to GitHub, which opens a pull request", False),
    ("ask", "Ask a side question without adding to the history", False),
    ("refine", "Rewrite a rough prompt into a clear one", False),
    ("autopilot", "Switch autopilot mode", False),
    ("fleet", "Run subagents in parallel", False),
    ("tasks", "View subagents and background shells", MENU),
    ("agent", "Browse and select agents", MENU),
    ("subagents", "Configure the subagents", MENU),
    ("skills", "Manage the skills", MENU),
    ("mcp", "Manage the MCP servers", MENU),
    ("plugin", "Manage the plugins", MENU),
    ("instructions", "View and toggle the instruction files", MENU),
    ("memory", "Show or switch memory", False),
    ("env", "Show what the session has loaded", False),
    ("permissions", "Switch the permission mode", MENU),
    ("allow-all", "Allow all tools, paths and URLs", False),
    ("reset-allowed-tools", "Take back the approvals of this session", False),
    ("sandbox", "Manage the sandbox", MENU),
    ("add-dir", "Allow a directory", False),
    ("list-dirs", "Show the allowed directories", False),
    ("cwd", "Show or change the working directory", False),
    ("worktree", "Switch into a new git worktree", False),
    ("move", "Move the uncommitted changes into a new worktree", False),
    ("after", "Schedule a prompt once", False),
    ("every", "Schedule a prompt again and again", False),
    ("init", "Create the Copilot instructions of this repository", False),
    ("diagnose", "Analyze the logs of this session", False),
    ("search", "Search the conversation", False),
    ("ide", "Connect to an IDE", MENU),
    ("lsp", "Manage the language servers", MENU),
    ("theme", "Change the colour mode", MENU),
    ("statusline", "Set up the status line", MENU),
    ("terminal-setup", "Set up multi-line input in the terminal", False),
    ("vim", "Switch the vim editing mode", False),
    ("login", "Sign in", MENU),
    ("logout", "Sign out", False),
    ("user", "Manage the signed-in accounts", MENU),
    ("version", "Show the version", False),
    ("update", "Update Copilot", False),
    ("changelog", "Show the changelog", False),
    ("feedback", "Send feedback", MENU),
    ("restart", "Restart Copilot", False),
    ("exit", "Leave Copilot", False),
)
OWN = tuple(api.Command(name, about, built_in=True, menu=menu) for name, about, menu in BUILT_IN)
PLUGIN = re.compile(r"/installed-plugins/[^/]+/([^/]+)/")
FRESH = 300.0
"""Seconds a list of skills is used before it is asked again."""
WAIT = 60.0
"""Seconds `copilot skill list` has to answer."""


def skills_of(output: bytes) -> list[api.Command] | None:
    """The enabled skills `copilot skill list --json` printed; None for output that is not
    such a list."""
    try:
        listed = json.loads(output)
    except ValueError:
        return None
    if not isinstance(listed, list):
        return None
    found: dict[str, api.Command] = {}
    for skill in listed:
        if not isinstance(skill, dict) or not isinstance(skill.get("name"), str):
            continue
        if skill.get("enabled") is False:
            continue
        plugin = PLUGIN.search(str(skill.get("path"))) if skill.get("source") == "plugin" else None
        name = (f"{plugin[1]}:" if plugin else "") + skill["name"]
        about = str(skill.get("description") or "").strip()
        command = api.Command(name, about, "skill", plugin=plugin[1] if plugin else None)
        found.setdefault(name, command)
    return list(found.values())


class Skills:
    """The skills of one session, asked in its place in the background."""

    def __init__(self, place: api.Place, folder: str, events: Callable[[], str | None]) -> None:
        self.place, self.folder, self.events = place, folder, events
        self.skills: list[api.Command] = []
        self.asked = -FRESH
        self.wanted = anyio.Event()

    async def commands(self) -> Sequence[api.Command]:
        if time.monotonic() - self.asked >= FRESH:
            self.wanted.set()
        return [*OWN, *self.skills]

    async def keep(self) -> None:
        """Ask for the list each time it is wanted and old, while the session is open."""
        while True:
            await self.wanted.wait()
            self.wanted = anyio.Event()
            self.asked = time.monotonic()
            found = None
            with suppress(api.PlaceError):
                found = await self.ask()
            if found is not None:
                self.skills = found

    async def ask(self) -> list[api.Command] | None:
        command = ["copilot", "skill", "list", "--json"]
        if (events := self.events()) is not None:
            home = PurePosixPath(events).parents[2]
            command = ["env", f"COPILOT_HOME={home}", *command]
        result = await self.place.run(command, WAIT, self.folder)
        return skills_of(result.stdout) if result.exit_code == 0 else None
