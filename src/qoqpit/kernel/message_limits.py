"""The kernel's limits on stored agent messages."""

from collections import defaultdict
from datetime import UTC, datetime

from qoqpit.kernel.message_records import Message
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
