"""A command a terminal agent answers with a panel or a menu in its terminal, such as `/usage`
in Claude Code or in Codex. The agent writes nothing in its conversation while it shows, and
for some nothing when it closes, so the message would wait for good. Once a question shows,
or the input box goes, after a command was typed and before the agent wrote its
conversation, the command is taken, as a command result that says where it shows; the panel
holds the next message until the box is back, as any question on the screen does. A panel
taller than the terminal hides its own footer (`esc to close`), which is why the box's going
counts. A harness reads its screen and its conversation file; this keeps the rest."""

from datetime import UTC, datetime
from uuid import UUID, uuid5

import anyio

from qoqpit.kernel.harnesses import ConversationEvent, WaitingFor
from qoqpit.kernel.input_confirmation import FileBoundary, InputPosition

NAMESPACE = UUID("5d0c6f1e-7a42-4b9e-9c3d-2f8e1b6a4c70")
WATCH = 30.0
"""Seconds after a command is typed in which a panel it opens is looked for: some, such as
`/usage`, take seconds to gather what they show."""
SHOWN = "{program} shows it in its terminal."


class CommandPanels:
    """The panels of one session's agent, `program` by name; `namespace` makes the ids of the
    commands taken."""

    def __init__(self, program: str, namespace: UUID = NAMESPACE) -> None:
        self.namespace = namespace
        self.shown = SHOWN.format(program=program)
        self.command: tuple[str, FileBoundary] | None = None
        self.until = 0.0
        self.open = False

    def typed(self, text: str, boundary: FileBoundary | None) -> None:
        """Remember a command typed and sent from `boundary` of the conversation file."""
        text = text.strip()
        if text.startswith("/") and boundary is not None and boundary.path is not None:
            self.command, self.until = (text, boundary), anyio.current_time() + WATCH

    def recorded(self) -> None:
        """The agent wrote its conversation after the command: it ran it, as a command it
        records or a skill, and opened no panel."""
        self.command = None

    def watching(self) -> bool:
        """Whether the screen is to be looked at for a panel: one may open or is open."""
        if self.command is not None and anyio.current_time() >= self.until:
            self.command = None
        return self.command is not None or self.open

    def seen(
        self, question: WaitingFor | None, *, boxed: bool
    ) -> tuple[WaitingFor | None, ConversationEvent | None]:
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
        position = InputPosition(path, boundary.size, boundary.identity)
        id = str(uuid5(self.namespace, f"panel:{path}:{boundary.size}"))
        at = datetime.now(UTC)
        taken = ConversationEvent(
            id, "command-result", at, text, position=position, result=self.shown
        )
        return question, taken
