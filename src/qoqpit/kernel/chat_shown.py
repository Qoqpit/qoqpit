"""Shown-event mapping, moved from `Chats._shown`."""

from qoqpit.kernel import chat_images
from qoqpit.kernel.chat_records import (
    AGENT,
    KERNEL,
    ChatEvent,
    ChatKind,
)
from qoqpit.kernel.harnesses import ConversationEvent


def shown_event(event: ConversationEvent) -> ChatEvent:
    kind: ChatKind = "message"
    if event.kind == "tool-call":
        kind = "tool"
    elif event.kind == "notice":
        kind = "notice"
    return ChatEvent(
        id=event.id,
        kind=kind,
        at=event.at,
        sender=KERNEL if kind == "notice" else AGENT,
        text=event.text,
        reply=event.reply,
        tool=event.tool,
        call=event.call,
        images=chat_images.shown(event.images),
    )
