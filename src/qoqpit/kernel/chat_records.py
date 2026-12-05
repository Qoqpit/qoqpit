"""A session's conversation as the API shows it, and what the kernel keeps of it.

The conversation is the harness's, and the kernel keeps a copy of it, each event as it
shows it, so that it can be read until the session is removed, whether or not its
harness and its agent are still there. It also keeps what the harness cannot know: who
sent each message given through the API, and the messages still waiting for the agent.
"""

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import read_json, write_json
from qoqpit.kernel.harnesses import Delivery

log = logging.getLogger(__name__)

CHATS_FOLDER = "chats"
EVENTS = ".jsonl"

SenderKind = Literal["person", "agent", "session", "kernel"]
ChatKind = Literal["message", "tool", "notice"]
Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
"""A message: not empty, not only spaces."""


class Sender(ApiModel):
    """Who an event is from: the person, the session's own agent, another session's
    agent, or the kernel."""

    kind: SenderKind
    session: str | None = None
    """For `session`: the session whose agent sent it."""


PERSON = Sender(kind="person")
AGENT = Sender(kind="agent")
KERNEL = Sender(kind="kernel")


class ChatEvent(ApiModel):
    """One event of a conversation.

    `message`: words, in `text`, from the person, another session's agent or this
    session's agent. `tool`: the agent calls `tool` with its input in `text`, as JSON;
    `result` is its output once it returns. `notice`: the kernel's words, in `text`.
    """

    id: str
    """Stable: the same event has the same id every time it is read."""
    kind: ChatKind
    at: datetime
    sender: Sender
    text: str = ""
    reply: str | None = None
    """For the agent's words and tool calls: the reply they are part of."""
    tool: str | None = None
    call: str | None = None
    result: str | None = None
    error: bool = False
    """For a tool call: whether the tool failed."""
    waiting: bool = False
    """For a message given to the agent: whether the agent has yet to take it."""
    uncertain: bool = False
    """For a message: whether its sender is unsure, since a message with the same text
    was typed into the session's terminal next to it and the conversation does not
    tell which is which."""


class ChatPage(ApiModel):
    events: list[ChatEvent]
    """The oldest first."""
    more: bool
    """Whether there are older events, read with `before` the first of these."""
    waiting: list[ChatEvent]
    """The messages the agent has yet to take, in the order they were sent."""


class ChatChanged(ApiModel):
    session: str
    event: ChatEvent
    """A new event, the last of the conversation or a new waiting message, or an event
    that changed, by its id."""
    replaces: str | None = None
    """For a message the agent took: the id it had while it was waiting."""
    gone: bool = False
    """The waiting message `event` will not be taken: the agent refused it or ended."""


class ChatRead(ApiModel):
    id: str
    limit: int = Field(50, ge=1, le=500)
    before: str | None = None
    """An event's id: the events before it; without it, the latest."""


class NewMessage(ApiModel):
    """A message from the person; another session's agent sends one through
    `kernel.messages.send`, where the kernel establishes who sends it."""

    id: str
    text: Text
    instruction: Text | None = None
    """Words for the agent only, given after the message, such as to answer briefly; the
    conversation shows the message as written, without them."""


class Sent(ApiModel):
    delivery: Delivery
    """`delivered` when the agent was not working, `queued` when it takes it later."""
    event: ChatEvent
    """The message, waiting until the agent takes it."""


class Kept(ApiModel):
    senders: dict[str, Sender] = Field(default_factory=dict)
    """By the harness's event id: who sent each message given through the API."""
    waiting: list[ChatEvent] = Field(default_factory=list)
    taken: dict[str, str] = Field(default_factory=dict)
    """By a waiting message's id: the harness's event the agent took it as, kept with
    its sender at once, so that it is known after a restart."""
    expected: list[ChatEvent] = Field(default_factory=list)
    """Copies of a message the agent took in another copy: no longer shown as waiting,
    and still from their sender when the agent takes one of them too."""
    instructions: dict[str, str] = Field(default_factory=dict)
    """By a waiting message's id, and once the agent took it by the harness's event id:
    the instruction the agent was given after it."""

    def given(self, message: ChatEvent) -> str:
        """The text the agent was given for a message: as shown, then its instruction."""
        instruction = self.instructions.get(message.id)
        return message.text if instruction is None else f"{message.text}\n\n{instruction}"


def path(data: Path, session: str, suffix: str = ".json") -> Path:
    return data / CHATS_FOLDER / f"{session}{suffix}"


def load(data: Path, session: str) -> tuple[Kept, list[ChatEvent]]:
    """What is kept of the session's conversation, and its events in order; a part that
    cannot be read is left out, and only the session's id is logged."""
    try:
        kept = Kept.model_validate(read_json(path(data, session)))
    except ValidationError as error:
        problems = error.error_count()
        log.warning("the conversation of session %s is unreadable: %d problems", session, problems)
        kept = Kept()
    return kept, events(path(data, session, EVENTS))


def events(log_path: Path) -> list[ChatEvent]:
    """The events of a log of them: each the last version of it, in the order they
    first came."""
    read: dict[str, ChatEvent] = {}
    try:
        lines = log_path.read_bytes().splitlines()
    except FileNotFoundError:
        return []
    for number, line in enumerate(lines, 1):
        try:
            event = ChatEvent.model_validate_json(line)
        except ValidationError:
            log.warning("line %d of %s is unreadable", number, log_path.name)
            continue
        read[event.id] = event
    return list(read.values())


def save(data: Path, session: str, kept: Kept) -> None:
    write_json(path(data, session), kept.model_dump(mode="json"))


def append(data: Path, session: str, events: list[ChatEvent]) -> None:
    """Add new events, and new versions of events, to the session's log of them."""
    log_path = path(data, session, EVENTS)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as file:
        file.writelines(event.model_dump_json().encode() + b"\n" for event in events)
        file.flush()
        os.fsync(file.fileno())


def discard(data: Path, session: str) -> None:
    path(data, session).unlink(missing_ok=True)
    path(data, session, EVENTS).unlink(missing_ok=True)
