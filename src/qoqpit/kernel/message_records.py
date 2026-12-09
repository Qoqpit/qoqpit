"""Messages between agents as the API shows them, what the kernel keeps of them in
`messages.json` of the data directory, and the keys that name their senders.

A session's message key is the session's id with a code only the kernel can make, from
a secret it keeps in `message-key` of the data directory, so that a key outlasts a
restart and no record holds it. The key is written only into the session's own launch
folder in its place, and its command's requests in its outbox there, never into a
record, a result, an event or a log of the kernel's.
"""

import hashlib
import hmac
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, StringConstraints

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import DataWriter, KeptFiles
from qoqpit.kernel.record_files import Record, Remainder, load_records, save_records

MESSAGES_FILE = "messages.json"
KEY_FILE = "message-key"
KEY_BYTES = 32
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


class Message(Record):
    """A message from one session's agent to another's.

    `queued`: kept, waiting until the recipient's agent runs. `offered`: given to its
    harness. `delivered`: in the recipient's conversation. `read`: the recipient marked
    it read, which sends nothing back. `refused`: it cannot be delivered, see `reason`.
    """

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
    refused_at: datetime | None = None
    """When the kernel refused delivery, if recorded."""
    offers: int = 0
    """How many times it was given to the recipient's harness, one message all the same:
    again only after the harness gave it back untaken, or after a restart cut its giving
    short and the harness did not say it holds it."""
    held: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """In the answer to its sender only: why it waits, its recipient put to sleep by the
    person (`kernel.sessions.sleep`); never kept."""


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
    can_reply: bool = False
    """Whether the session has the command to reply to a message from its machine."""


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


def outbox_launch(session: str) -> str:
    """The launch name of the folder where the session's command leaves its requests."""
    return f"{session}-outbox"


def answers_launch(session: str) -> str:
    """The launch name of the folder where the kernel answers the session's requests."""
    return f"{session}-answers"


def _message_secret(text: str) -> bytes | None:
    try:
        secret = bytes.fromhex(text.strip())
    except ValueError:
        return None
    return secret if len(secret) == KEY_BYTES else None


class MessageKeys:
    def __init__(self, data: Path | None, writer: DataWriter) -> None:
        self.data = data
        self.writer = writer
        self._secret: bytes | None = None

    async def _get(self, *, make: bool) -> bytes | None:
        if self._secret is None:
            if self.data is None:
                if make:
                    self._secret = secrets.token_bytes(KEY_BYTES)
            else:
                path = self.data / KEY_FILE
                generate = (lambda: secrets.token_bytes(KEY_BYTES).hex()) if make else None

                def accept(value: bytes | None) -> None:
                    if value is not None:
                        self._secret = value

                await self.writer.commit(
                    lambda files: files.identity(path, _message_secret, generate), accept=accept
                )
        return self._secret

    async def key_for(self, session: str) -> str:
        secret = await self._get(make=True)
        if secret is None:
            raise OSError("the message key could not be kept")
        return key(secret, session)

    async def session_of(self, given: str) -> str | None:
        secret = await self._get(make=False)
        return session_of(secret, given) if secret is not None else None


def key(secret: bytes, session: str) -> str:
    code = hmac.new(secret, session.encode(), hashlib.sha256).hexdigest()
    return f"{session}.{code}"


def session_of(secret: bytes, given: str) -> str | None:
    """The session a message key names, or None when the kernel did not make it."""
    session, _, _ = given.partition(".")
    return session if session and hmac.compare_digest(key(secret, session), given) else None


def load(data: Path) -> tuple[dict[str, Message], Remainder]:
    return load_records(data / MESSAGES_FILE, "messages", Message)


def save(data: Path, records: dict[str, Message], remaining: Remainder, files: KeptFiles) -> None:
    save_records(data / MESSAGES_FILE, "messages", records, remaining, files)
