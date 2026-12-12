"""A command Claude Code answers with a panel in its terminal, such as `/usage` or `/help`.
It writes nothing in its transcript while the panel shows, and for some (`/usage`) nothing
when it closes, so the message would wait for good. Once a panel shows after a command was
typed, the command is taken, as a command result that says where it shows; the panel holds
the next message until it closes, as any question on the screen does. A panel taller than
the terminal hides its own footer (`esc to close`), so a screen without the input box after
a command is taken for a panel too, until the box shows again."""

from datetime import UTC, datetime
from uuid import UUID, uuid5

import anyio

import qoqpit.plugin_api as api

WATCH = 30.0
"""Seconds after a command is typed in which a panel it opens is looked for: some, such as
`/usage`, take seconds to gather what they show."""
SHOWN = "Claude Code shows it in its terminal."


class Panels:
    def __init__(self, namespace: UUID) -> None:
        self.namespace = namespace
        self.command: tuple[str, api.FileBoundary] | None = None
        self.until = 0.0
        self.open = False

    def typed(self, text: str, boundary: api.FileBoundary | None) -> None:
        """Remember a command typed and sent from `boundary` of the transcript."""
        if text.startswith("/") and boundary is not None and boundary.path is not None:
            self.command, self.until = (text, boundary), anyio.current_time() + WATCH

    def recorded(self, entry: dict[str, object]) -> None:
        """Claude Code wrote `entry` of the conversation; one of the main conversation after
        the command says it ran it, as a command it records or a skill, and opened no panel."""
        if not entry.get("isSidechain"):
            self.command = None

    def watching(self) -> bool:
        """Whether the screen is to be looked at for a panel: one may open or is open."""
        if self.command is not None and anyio.current_time() >= self.until:
            self.command = None
        return self.command is not None or self.open

    def seen(
        self, question: api.WaitingFor | None, *, boxed: bool
    ) -> tuple[api.WaitingFor | None, api.ConversationEvent | None]:
        """What the screen asks, a panel without its footer counted, and the command taken
        once its panel shows. `boxed` says whether the screen shows the input box."""
        if question is None and not boxed and self.watching():
            question = "question"
        if question is None and boxed:
            self.open = False
        if question is None or self.command is None:
            return question, None
        (text, boundary), self.command, self.open = self.command, None, True
        path = str(boundary.path)
        position = api.InputPosition(path, boundary.size, boundary.identity)
        id = str(uuid5(self.namespace, f"panel:{path}:{boundary.size}"))
        at = datetime.now(UTC)
        taken = api.ConversationEvent(
            id, "command-result", at, text, position=position, result=SHOWN
        )
        return question, taken
