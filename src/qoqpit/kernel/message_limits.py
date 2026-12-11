"""The kernel's limits on stored agent messages."""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from qoqpit.kernel.message_records import Message, chat_event
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.settings import Setting

RETENTION_DAYS = Setting(
    name="messageRetentionDays",
    value_type=int,
    default=7,
    minimum=1,
    maximum=36500,
    label="Agent message retention in days",
    description="How long the kernel keeps finished messages between agents.",
    listed=False,
)

LIFETIME_MINUTES = Setting(
    name="messageLifetimeMinutes",
    value_type=int,
    default=15,
    minimum=1,
    maximum=10080,
    label="Agent message lifetime in minutes",
    description=(
        "How long a message given to an agent may wait to be taken. After that it is "
        "refused as not delivered and leaves the agent's queue."
    ),
    listed=False,
)
EXPIRED = "it was not taken within {minutes} minutes of being given to the agent"


async def expire(
    messages: list[Message],
    minutes: int,
    at: datetime,
    sessions: Sessions,
    refuse: Callable[[str, str], Awaitable[None]],
) -> None:
    """Refuse messages past their lifetime whose receipt is uncertain, and take their copies
    off the recipient's queue, kept aside so that a copy the agent still takes is attributed
    to it. An offer the harness holds, such as one queued while the agent works, waits."""
    for message in [m for m in messages if expired(m, minutes, at)]:
        if message.recipient not in sessions.records:
            continue
        offers = {chat_event(message.id, offer) for offer in range(1, message.offers + 1)}
        chat = await sessions.chats.open(message.recipient)
        if not any(row.uncertain for row in chat.kept.waiting if row.id in offers):
            continue
        await sessions.chats.aside(message.recipient, offers)
        await refuse(message.id, EXPIRED.format(minutes=minutes))


def expired(message: Message, minutes: int, at: datetime) -> bool:
    """A message given to its recipient's harness longer ago than its lifetime and not taken.
    A queued message, whose recipient does not run, keeps waiting for it."""
    offered = message.offered
    return (
        message.state == "offered"
        and offered is not None
        and at - offered > timedelta(minutes=minutes)
    )


QUEUE_LIMIT = Setting(
    name="messageQueueLimit",
    value_type=int,
    default=100,
    minimum=1,
    label="Agent message queue limit",
    description="The maximum number of messages still to be taken by each agent.",
    listed=False,
)


def orphaned(message: Message, sessions: Sessions) -> bool:
    return not (sessions.keeps(message.sender) or sessions.keeps(message.recipient))


def _finished_at(message: Message) -> datetime | None:
    match message.state:
        case "read":
            return message.read or message.delivered or message.offered or message.sent
        case "delivered":
            return message.delivered or message.offered or message.sent
        case "refused":
            return message.refused_at or message.offered or message.sent
        case _:
            return None


async def prune(
    messages: dict[str, Message],
    sessions: Sessions,
    cutoff: datetime,
    changed: Message | None,
) -> dict[str, Message]:
    """Drop orphaned or expired messages and compact their settled chat receipts."""
    protected = set() if changed is None else {changed.id, changed.reply_to}
    old: dict[str, set[str]] = defaultdict(set)
    remaining = {}
    for id, message in messages.items():
        stamp = _finished_at(message)
        expired = stamp is not None and stamp.replace(tzinfo=stamp.tzinfo or UTC) < cutoff
        if id in protected or not (orphaned(message, sessions) or expired):
            remaining[id] = message
        elif message.recipient in sessions.records:
            old[message.recipient].add(id)
    for recipient, ids in old.items():
        await sessions.prune_chat_receipts(recipient, ids)
    return remaining
