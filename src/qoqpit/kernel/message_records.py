"""Messages between agents as the API shows them, what the kernel keeps of them in
`messages.json` of the data directory, and the keys that name their senders.

A session's message key is the session's id with a code only the kernel can make, from
a secret it keeps in `message-key` of the data directory, so that a key outlasts a
restart and no record holds it. The key is written only into the session's own launch
folder in its place, never into a record, a result, an event or a log.
"""

import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, StringConstraints, ValidationError

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import read_json, write_json

log = logging.getLogger(__name__)

MESSAGES_FILE = "messages.json"
KEY_FILE = "message-key"
CHAT_EVENT = "message-"
"""How the id of a message's waiting event in the recipient's conversation begins."""

MessageState = Literal["queued", "offered", "delivered", "read", "refused"]
PROGRESS: dict[MessageState, int] = {"queued": 0, "offered": 1, "delivered": 2, "read": 3}
"""How far a message has come; a message never goes back but from offered to queued,
when its harness gives it back, and a refused one stays refused."""

CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean(text: str) -> str:
    """The text as a terminal gives it back: line ends as newlines, and no control
    characters but tab and newline, which would act as keys."""
    return CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


MessageText = Annotated[
    str,
    AfterValidator(clean),
    StringConstraints(min_length=1, max_length=100_000, pattern=r"\S"),
]
"""A message's text: not only spaces, at most 100,000 characters, cleaned."""
MessageId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]{8,64}$")]
"""An id a sender chooses, so that sending again after an uncertain answer sends once."""


class Message(ApiModel):
    """A message from one session's agent to another's.

    `queued`: kept, waiting until the recipient's agent runs. `offered`: given to its
    harness. `delivered`: in the recipient's conversation. `read`: the recipient marked
    it read, which sends nothing back. `refused`: it cannot be delivered, see `reason`.
    """

    id: str
    sender: str
    """The session whose agent sent it, as the kernel established it."""
    recipient: str
    text: str
    reply_to: str | None = None
    """The message this one answers."""
    state: MessageState
    reason: str | None = None
    """Why it was refused."""
    sent: datetime
    offered: datetime | None = None
    """When it was last given to the recipient's harness."""
    delivered: datetime | None = None
    read: datetime | None = None
    offers: int = 0
    """How many times it was given to the recipient's harness, one message all the same:
    again only after the harness gave it back untaken, or after a restart cut its giving
    short and the harness did not say it holds it."""


class MessageSend(ApiModel):
    key: str
    """The sending session's message key, which the kernel gave the session when it
    started it; the kernel takes the sender from it."""
    to: str
    """The session to send to."""
    text: MessageText
    id: MessageId | None = None
    """A new message's id; sending again with the same id and content sends nothing
    new. Without it, the kernel chooses one."""


class MessageReply(ApiModel):
    key: str
    """The replying session's message key; only a message's recipient replies to it."""
    to: str
    """The message to reply to; the reply goes to its sender."""
    text: MessageText
    id: MessageId | None = None


class MessageRead(ApiModel):
    key: str
    """The reading session's message key; only a message's recipient marks it read."""
    id: str


class MessageQuery(ApiModel):
    session: str
    inbox: bool = False
    """Only the messages to the session that it has been given and not marked read."""
    search: str | None = None
    """Only the messages whose text holds this, in any case."""
    limit: int = Field(100, ge=1, le=500)


class MessageList(ApiModel):
    messages: list[Message]
    """The newest last."""


class PeerQuery(ApiModel):
    session: str | None = None
    """The session asking, which is left out."""


class Peer(ApiModel):
    id: str
    name: str
    harness: str
    kind: str | None
    state: str
    folder: str


class PeerList(ApiModel):
    peers: list[Peer]


def moved(message: Message, state: MessageState, **fields: Any) -> Message:
    """The message moved on to `state` with `fields`. It goes back only from offered to
    queued, and a refused one stays refused; a receipt that comes after a later one
    adds its time and leaves the state."""
    current = message.state
    if current == "refused":
        return message
    if state in ("queued", "refused"):
        allowed = ("offered",) if state == "queued" else ("queued", "offered")
        return (
            message.model_copy(update={"state": state, **fields}) if current in allowed else message
        )
    if PROGRESS[state] <= PROGRESS[current]:
        missing = {name: value for name, value in fields.items() if getattr(message, name) is None}
        return message.model_copy(update=missing)
    return message.model_copy(update={"state": state, **fields})


def chat_event(id: str, offer: int = 1) -> str:
    """The id of an offer of the message in the recipient's conversation while it waits;
    each offer has its own, so that each copy the agent takes is shown from the sender."""
    return f"{CHAT_EVENT}{id}" if offer == 1 else f"{CHAT_EVENT}{id}.{offer}"


def attempt_of(event: str) -> tuple[str, int]:
    """The message and the offer a waiting event of a conversation is."""
    id, _, offer = event.removeprefix(CHAT_EVENT).partition(".")
    return id, int(offer) if offer.isdigit() else 1


def message_launch(session: str) -> str:
    """The launch name of the folder with the session's message command and identity."""
    return f"{session}-messages"


def secret(data: Path | None, *, make: bool) -> bytes | None:
    """The kernel's secret for message keys, kept in the data directory and readable by
    its owner only; made with `make` when there is none, else None. Without a data
    directory, one for this run."""
    if data is None:
        return secrets.token_bytes(32) if make else None
    path = data / KEY_FILE
    try:
        return bytes.fromhex(path.read_text(encoding="ascii").strip())
    except FileNotFoundError:
        if not make:
            return None
    path.parent.mkdir(parents=True, exist_ok=True)
    made = secrets.token_bytes(32)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as file:
        file.write(made.hex())
        file.flush()
        os.fsync(file.fileno())
    return made


def key(secret: bytes, session: str) -> str:
    code = hmac.new(secret, session.encode(), hashlib.sha256).hexdigest()
    return f"{session}.{code}"


def session_of(secret: bytes, given: str) -> str | None:
    """The session a message key names, or None when the kernel did not make it."""
    session, _, _ = given.partition(".")
    return session if session and hmac.compare_digest(key(secret, session), given) else None


def load(data: Path) -> dict[str, Message]:
    """The messages kept in `data`; one that cannot be read is left out, and only its
    position and the number of its problems are logged."""
    messages = {}
    for number, entry in enumerate(read_json(data / MESSAGES_FILE).get("messages", [])):
        try:
            message = Message.model_validate(entry)
        except ValidationError as error:
            log.warning(
                "message number %d in %s is unreadable: %d problems",
                number,
                MESSAGES_FILE,
                error.error_count(),
            )
            continue
        messages[message.id] = message
    return messages


def save(data: Path, messages: dict[str, Message]) -> None:
    content = {"messages": [message.model_dump(mode="json") for message in messages.values()]}
    write_json(data / MESSAGES_FILE, content)
