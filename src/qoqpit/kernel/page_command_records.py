"""What the page command of agents (`qoqpit-page`, Task 149) takes and gives, the operations it
offers and the guide its agent is given."""

from typing import Literal

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE
from qoqpit.kernel.pages import SAID

COMMAND = "qoqpit-page"
INSTRUCTIONS = (
    "The person's page of this session moves when you run "
    f'`"${FOLDER_VARIABLE}/{COMMAND}"`. When the person asks you to show or open something '
    "(a session, a view such as the terminal, a note, a Settings page or a terminal beside "
    "this session) or to change the theme, the text size, the voice or its speed, run it: a "
    "request to show or open something is a move of the page, not a description in the chat. "
    f'Run `"${FOLDER_VARIABLE}/{COMMAND}"` alone to list the operations and their values, '
    "such as `view terminal`, `terminal`, `theme dark` or `rename <new name>`. It fails when "
    "no page took the move; then say so."
)

PageOp = Literal[
    "session",
    "view",
    "note",
    "settings",
    "theme",
    "text-size",
    "voice",
    "speed",
    "terminal",
    "rename",
]
VIEWS = ("chat", "terminal", "both", "note")
"""The views of a session: its chat, its terminal, both side by side, and its chat with a note."""
SETTINGS_PAGES = (
    "General",
    "Default sessions",
    "Places",
    "Voice",
    "Keyboard shortcuts",
    "Backups",
    "Plugins",
    "Set-up",
)
"""The pages of Settings the page itself gives; a plugin's settings have a page named after it."""
VOICE_SWITCH = ("on", "off")
AUTOMATIC = "automatic"


class PageCommand(ApiModel):
    key: str
    """The message key of the session whose agent runs the command."""
    op: PageOp
    value: str | None = Field(default=None, max_length=SAID)
    """What the operation takes, such as `terminal` for `view`, `dark` for `theme` or the new
    name for `rename`; `terminal` takes none."""
    session: str | None = Field(default=None, max_length=SAID)
    """For `view`: the session whose view it is, by its id or name; without it, the agent's
    own."""


class PageDone(ApiModel):
    said: str
    """What was done, as the agent may tell the person."""
    pages: int
    """How many pages took the move; 0 for a setting the kernel changed itself, which every
    page follows, for a renamed session and for a note kept for the session."""
    kept: bool = False
    """No page showed the session, so the note opens when the session is next opened."""


class PageOperation(ApiModel):
    name: PageOp
    usage: str
    about: str
    values: list[str]
    """The values it takes now, such as the sessions or this session's notes; a value in
    angle brackets stands for any of its kind."""


class PageOperations(ApiModel):
    operations: list[PageOperation]


class PageOperationsAsk(ApiModel):
    key: str
    """The message key of the session whose agent asks, for its own notes and name."""
