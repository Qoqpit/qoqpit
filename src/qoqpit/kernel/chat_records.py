"""A session's conversation as the API shows it, and what the kernel keeps of it.

The conversation is the harness's, and the kernel keeps a copy of it, each event as it
shows it, so that it can be read until the session is removed, whether or not its
harness and its agent are still there. It also keeps what the harness cannot know: who
sent each message given through the API, and the messages still waiting for the agent.
"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Field, StringConstraints, ValidationError, model_validator

from qoqpit.kernel import chat_images
from qoqpit.kernel.answer_lengths import AnswerLength, asked
from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.chat_files import ChatFile, given_words, pictures, without_files
from qoqpit.kernel.chat_images import ChatImage
from qoqpit.kernel.data import KeptFiles, read_object, stored_fields
from qoqpit.kernel.harnesses import ConversationEvent, Delivery
from qoqpit.kernel.input_confirmation import FileBoundary, InputPosition
from qoqpit.kernel.operation_keys import OperationKey

log = logging.getLogger(__name__)

CHATS_FOLDER = "chats"
EVENTS = ".jsonl"
IMAGES = ".images"
DRAFT_MAY_REMAIN = "Your message may still be in the agent's input box."
FILES_PER_MESSAGE = 20
BOX_HAS_TEXT = "The agent's input box holds text."


class Outgoing(NamedTuple):
    """Text to show, a private instruction, the original send time when known, and the
    files given with it, whose paths the agent is given before the text."""

    text: str
    instruction: str | None = None
    at: datetime | None = None
    operation_key: OperationKey | None = None
    files: tuple[ChatFile, ...] = ()

    @property
    def given(self) -> str:
        words = given_words(self.text, self.files)
        return words if self.instruction is None else f"{words}\n\n{self.instruction}"

    @property
    def intent(self) -> object:
        """What a repeated send with the same operation key must repeat."""
        if not self.files:
            return (self.text, self.instruction)
        return (self.text, self.instruction, [file.id for file in self.files])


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
    wake: bool = Field(default=False, exclude_if=lambda value: not value)
    """For `kernel`: the session's own wake (`kernel.wakes`), which its agent set."""
    side_chat: bool = Field(default=False, exclude_if=lambda value: not value)
    """For `session`: the session is this one's side chat (`kernel.sideChats`), and the
    message the summary the person sent back from it. For `kernel`: the kernel's word to a
    side chat's agent, what it is or that it writes the summary, which its page leaves out."""
    fork: bool = Field(default=False, exclude_if=lambda value: not value)
    """For `kernel`: the kernel's word to a fork's agent (`kernel.sessions.fork`) that it is
    a copy, which its page leaves out."""


PERSON = Sender(kind="person")
AGENT = Sender(kind="agent")
KERNEL = Sender(kind="kernel")
WAKE = Sender(kind="kernel", wake=True)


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
    """For a waiting message: receipt is uncertain. For a turn: identical text nearby
    leaves its sender uncertain."""
    waiting_reason: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """Why the kernel still waits for the terminal or the person."""
    not_delivered_reason: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a retained message the kernel cannot safely send after a restart."""
    answer_length: AnswerLength | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a message: the length of answer it asked for (`kernel.sessions.send`'s
    `answerLength`), whose note the agent was given after it and the text leaves out."""
    images: list[ChatImage] = Field(default_factory=list, exclude_if=lambda value: not value)
    """For the person's message, the pictures sent with it; for a tool call, those its
    result gave the agent."""
    files: list[ChatFile] = Field(default_factory=list, exclude_if=lambda value: not value)
    """For the person's message, the files given with it (`kernel.sessions.attach`), whose
    paths the agent was given before the text; the text leaves them out."""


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
    """Qoqpit has stopped waiting for this event, independent of any turn in the transcript."""


class ChatRead(ApiModel):
    id: str
    limit: int = Field(50, ge=1, le=500)
    before: str | None = None
    """An event's id: the events before it; without it, the latest."""


class NewMessage(ApiModel):
    """A message from the person; another session's agent sends one through
    `kernel.messages.send`, where the kernel establishes who sends it."""

    id: str
    text: str = ""
    """The words; empty only for a message of files alone."""
    files: list[str] = Field(default_factory=list, max_length=FILES_PER_MESSAGE)
    """Files attached to the session (`kernel.sessions.attach`), by id, to give the agent
    before the words, each as its path followed by a space, in this order."""
    instruction: Text | None = None
    """Words for the agent only, given after the message, such as to answer briefly; the
    conversation shows the message as written, without them."""
    answer_length: AnswerLength | None = None
    """The length of answer to ask for: the kernel gives the agent that length's note after
    the message (`kernel.answerLengths.list`), unless it is Regular or the message is a
    command (`/` or `!` first), and the conversation shows the message as written, marked
    with the length. Without it, nothing is asked. Not together with `instruction`."""
    operation_key: OperationKey | None = None
    """Reuse this key within this session to recover the same send if the result is lost."""

    @model_validator(mode="after")
    def _one_note(self) -> "NewMessage":
        if self.instruction is not None and self.answer_length not in (None, "regular"):
            raise ValueError("a message carries an instruction or an answer length, not both")
        if not self.text.strip() and not self.files:
            raise ValueError("a message has words or files")
        return self


class Sent(ApiModel):
    delivery: Delivery
    """`delivered` when the agent was not working, `queued` when it takes it later."""
    event: ChatEvent
    """The message, waiting until the agent takes it."""


class RemoveWaiting(ApiModel):
    id: str
    event: str
    """The id assigned to the message while it waited."""


class WaitingRemoved(ApiModel):
    outcome: Literal["removed", "alreadyTaken"]
    reason: str | None = None


class AbandonedInput(ApiModel):
    text: str
    boundary: FileBoundary
    instruction: str | None = None
    files: list[ChatFile] = Field(default_factory=list)


class SendOperation(ApiModel):
    intent: str
    event: str


class Kept(ApiModel):
    send_operations: dict[str, SendOperation] = Field(default_factory=dict)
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
    files: dict[str, list[ChatFile]] = Field(default_factory=dict)
    """By the harness's event id of a message the agent took: the files given with it,
    which a waiting message holds itself."""
    attachments: dict[str, ChatFile] = Field(default_factory=dict)
    """By their ids: the files attached to the session (`kernel.sessions.attach`), for its
    messages to name."""
    checking: dict[str, FileBoundary] = Field(default_factory=dict)
    """By waiting id: a transcript boundary that still leaves its receipt uncertain."""
    input_phase: dict[str, Literal["held"] | FileBoundary] = Field(default_factory=dict)
    """By waiting id: keys have not been sent, or typing began at this transcript boundary."""
    native_queue: dict[str, str] = Field(default_factory=dict)
    """By waiting id: the transcript record accepting it into the harness's native queue."""
    not_delivered: list[ChatEvent] = Field(default_factory=list)
    """The person's old waiting messages that have no proof of their delivery phase."""
    abandoned: list[AbandonedInput] = Field(default_factory=list)
    """Messages removed while a turn from them could still arrive, one turn each."""

    def given(self, message: ChatEvent) -> str:
        """The text the agent was given for a message: its files' paths, its text as shown,
        then its instruction."""
        files = tuple(message.files)
        return Outgoing(message.text, self.instructions.get(message.id), files=files).given

    def asked(self, id: str) -> AnswerLength | None:
        """The answer length a message asked for, read from the note it was given."""
        return asked(self.instructions.get(id))

    def boundary(self, id: str) -> FileBoundary | None:
        phase = self.input_phase.get(id)
        return phase if isinstance(phase, FileBoundary) else self.checking.get(id)

    def restore_person_input(self) -> tuple["Kept", set[str]]:
        """Keep old, unprovable rows at their original time and await begun rows' evidence."""
        kept, old, started = list[ChatEvent](), list[ChatEvent](), set[str]()
        checking, instructions = dict(self.checking), dict(self.instructions)
        for event in self.waiting:
            if (
                event.sender != PERSON
                or self.input_phase.get(event.id) == "held"
                or event.id in self.native_queue
            ):
                kept.append(event)
            elif (boundary := self.boundary(event.id)) is not None:
                started.add(event.id)
                checking[event.id] = boundary
                kept.append(
                    event.model_copy(
                        update={
                            "uncertain": True,
                            "waiting_reason": DRAFT_MAY_REMAIN,
                            "result": None,
                        }
                    )
                )
            else:
                reason = "Qoqpit cannot tell whether typing had begun before it stopped."
                old.append(
                    event.model_copy(
                        update={
                            "waiting": False,
                            "uncertain": False,
                            "not_delivered_reason": reason,
                        }
                    )
                )
                instructions.pop(event.id, None)
        return self.model_copy(
            update={
                "waiting": kept,
                "checking": checking,
                "instructions": instructions,
                "not_delivered": [*self.not_delivered, *old],
            }
        ), started

    def check_identity(self, text: str, position: InputPosition) -> bool:
        if not (self.checking or self.input_phase or self.abandoned):
            return False
        boundaries = [item.boundary for item in self.abandoned if item.text == text]
        boundaries.extend(
            boundary
            for waiting in (*self.waiting, *self.expected)
            if (waiting.uncertain or line_endings(self.given(waiting)).strip() == text)
            and (boundary := self.boundary(waiting.id)) is not None
        )
        return any(
            boundary.identity is not None and boundary.after_paste(position)
            for boundary in boundaries
        )


def waiting(id: str, outgoing: Outgoing, sender: Sender) -> ChatEvent:
    """A message given to the agent, shown as it was written and waiting until it is taken."""
    return ChatEvent(
        id=id,
        kind="message",
        at=outgoing.at or datetime.now(UTC),
        sender=sender,
        text=outgoing.text,
        waiting=True,
        answer_length=asked(outgoing.instruction),
        images=pictures(outgoing.files),
        files=list(outgoing.files),
    )


def path(data: Path, session: str, suffix: str = ".json") -> Path:
    return data / CHATS_FOLDER / f"{session}{suffix}"


def load(data: Path, session: str) -> tuple[Kept | None, list[ChatEvent]]:
    """The kept state, when readable, and the independently readable event log."""
    return _read_kept(data, session), events(path(data, session, EVENTS))


def _read_kept(data: Path, session: str) -> Kept | None:
    try:
        return Kept.model_validate(read_object(path(data, session)), extra="allow")
    except (TypeError, ValueError, OSError):
        log.warning("the conversation of session %s is unreadable", session)
        return None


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
            event = ChatEvent.model_validate_json(line, extra="allow")
        except ValidationError:
            log.warning("line %d of %s is unreadable", number, log_path.name)
            continue
        read[event.id] = event
    return list(read.values())


def save(data: Path, session: str, kept: Kept, files: KeptFiles) -> None:
    files.json(path(data, session), stored_fields(kept))


def append(data: Path, session: str, events: list[ChatEvent], files: KeptFiles) -> None:
    """Add new events, and new versions of events, to the session's log of them."""
    lines = [json.dumps(stored_fields(event)).encode() + b"\n" for event in events]
    files.append(path(data, session, EVENTS), lines)


def keep_images(data: Path, session: str, images: dict[str, bytes], files: KeptFiles) -> None:
    """Keep pictures of the conversation by their digest, each once."""
    for digest, content in images.items():
        if not (kept := path(data, session, IMAGES) / digest).exists():
            files.raw(kept, content)


def image(data: Path, session: str, digest: str) -> bytes | None:
    """A picture of the conversation kept by its digest."""
    try:
        return (path(data, session, IMAGES) / digest).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None


def discard(data: Path, session: str, files: KeptFiles) -> None:
    if _read_kept(data, session) is not None:
        files.remove(path(data, session))
    files.remove(path(data, session, EVENTS))
    files.remove_tree(path(data, session, IMAGES))


def taken(kept: Kept, waiting: ChatEvent, event: str) -> Kept:
    """What is kept once the agent took a waiting or expected message as its event `event`."""
    instructions = {k: v for k, v in kept.instructions.items() if k != waiting.id}
    if waiting.id in kept.instructions:
        instructions[event] = kept.instructions[waiting.id]
    files = {**kept.files, event: waiting.files} if waiting.files else kept.files
    update = {
        "waiting": [w for w in kept.waiting if w is not waiting],
        "expected": [w for w in kept.expected if w is not waiting],
        "senders": {**kept.senders, event: waiting.sender},
        "taken": {**kept.taken, waiting.id: event},
        "instructions": instructions,
        "files": files,
        "checking": {k: v for k, v in kept.checking.items() if k != waiting.id},
        "input_phase": {k: v for k, v in kept.input_phase.items() if k != waiting.id},
        "native_queue": {k: v for k, v in kept.native_queue.items() if k != waiting.id},
    }
    return kept.model_copy(update=update)


def without_receipts(kept: Kept, ids: set[str]) -> Kept:
    """Discard confirmed receipts whose conversation events are already in the log."""
    events = {kept.taken[id] for id in ids}
    return kept.model_copy(
        update={
            "taken": {id: event for id, event in kept.taken.items() if id not in ids},
            "senders": {id: sender for id, sender in kept.senders.items() if id not in events},
        }
    )


def consume(kept: Kept, event: ConversationEvent, text: str) -> Kept | None:
    """Set aside one turn a removed message could own. Remember it on transcript replay."""
    for index, item in enumerate(kept.abandoned):
        if item.text != text or not item.boundary.contains(event.position):
            continue
        instructions = dict(kept.instructions)
        if item.instruction is not None:
            instructions[event.id] = item.instruction
        files = {**kept.files, event.id: item.files} if item.files else kept.files
        return kept.model_copy(
            update={
                "abandoned": [*kept.abandoned[:index], *kept.abandoned[index + 1 :]],
                "instructions": instructions,
                "files": files,
                "senders": {**kept.senders, event.id: PERSON},
            }
        )
    return None


def message_parts(kept: Kept, event: ConversationEvent) -> dict[str, Any]:
    """What the conversation shows of a message the agent took: its words without the files'
    paths before them and the instruction after them, the answer length it asked for, the
    files given with it, and its pictures, the harness's own or else those among its files."""
    files = kept.files.get(event.id, [])
    return {
        "text": without_files(without(event.text, kept.instructions.get(event.id)), files),
        "answer_length": kept.asked(event.id),
        "files": files,
        "images": chat_images.shown(event.images) or pictures(files),
    }


def line_endings(text: str) -> str:
    return text.replace("\r\n", "\n")


def without(text: str, instruction: str | None) -> str:
    """A message's text as the person wrote it, without the instruction given after it."""
    if instruction is None:
        return text
    trimmed = text.rstrip()
    suffix = line_endings(instruction.rstrip())
    if not line_endings(trimmed).endswith(suffix):
        return text
    # Find the start of the instruction in the original text to keep its line endings.
    prefix = trimmed.rsplit("\n", suffix.count("\n"))[0]
    first, separator, _ = suffix.partition("\n")
    if separator:
        prefix = prefix.removesuffix("\r")
    return prefix.removesuffix(first).rstrip()
