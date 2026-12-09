"""What the API says of switching a session's agent, and the words a switch writes: the
notice in the chat, the earlier conversation as a file for the new agent, and the words
that point the new agent at it."""

import json
from collections.abc import Iterable

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.chat_records import ChatEvent

CONVERSATION = "conversation.md"
"""The file of the handover folder (`session_end.handover_launch`) holding the earlier
conversation."""
LONGEST_PART = 4000
"""Characters kept of a tool call's input or result; the rest is said to be left out."""
TOOK_OVER = "{name} took over from {previous}"
POINTER = (
    "This session went on in a new conversation with you: the person switched its agent from "
    "{previous} to {name}. You are the same session, with the same name, role, folder and "
    "notes. Before your first answer, read the session's conversation so far in {file}, in "
    "sections if it is long{own}. It is a record of what was said and done: take from it the "
    "context, the decisions and the work left unfinished, and do nothing again only because "
    "it was asked there. Messages sent to the session meanwhile come to you as messages."
)
OWN = "; {previous} keeps its own record of it as its conversation {conversation}"


class SwitchQuery(ApiModel):
    id: str


class SwitchChoice(ApiModel):
    harness: str
    name: str
    current: bool = False
    """Whether the session's agent runs in it now."""
    model: str | None = None
    """For the current agent the model of its newest reply, else the one asked for; for
    another, the model it would start with, its default for a new session; None for its
    harness's own."""
    reason: str | None = None
    """Why it cannot be chosen now, in words for the person."""


class SwitchChoices(ApiModel):
    id: str
    choices: list[SwitchChoice]
    """The current agent first, then every other harness, in the kernel's order."""
    reason: str | None = None
    """Why the session's agent cannot be switched now; then no choice can be made."""


class SwitchRequest(ApiModel):
    id: str
    harness: str
    """The harness the session goes on in, one of `kernel.sessions.switchChoices`."""
    stop_work: bool = False
    """Consent to end the current work of an agent that is working or waiting for the
    person; without it, such a switch is refused."""


def took_over(name: str, previous: str) -> str:
    return TOOK_OVER.format(name=name, previous=previous)


def pointer(name: str, previous: str, file: str, conversation: str | None) -> str:
    own = "" if conversation is None else OWN.format(previous=previous, conversation=conversation)
    return POINTER.format(name=name, previous=previous, file=file, own=own)


def sentence(text: str) -> str:
    """A reason as a line of its own: its first letter capital."""
    return text[:1].upper() + text[1:]


def cut(text: str) -> str:
    if len(text) <= LONGEST_PART:
        return text
    return f"{text[:LONGEST_PART]}\n[{len(text) - LONGEST_PART} more characters left out]"


def said_by(event: ChatEvent) -> str:
    sender = event.sender
    if sender.kind == "session":
        return f"Another session ({sender.session})"
    return {"person": "The person", "agent": "The agent", "kernel": "Qoqpit"}[sender.kind]


def transcript(name: str, events: Iterable[ChatEvent]) -> str:
    """The session's conversation as the kernel keeps it, as Markdown: each message with who
    said it and when, each tool call with its input and result, cut where long, and the
    kernel's notices, such as which agent took over."""
    parts = [f"# The conversation of the session “{name}” so far\n"]
    for event in events:
        at = event.at.isoformat(timespec="seconds")
        if event.kind == "tool":
            heading = f"## {at} · The agent used {event.tool or 'a tool'}"
            body = [f"Input:\n\n```\n{cut(tool_input(event.text))}\n```"]
            if event.result is not None:
                failed = " (failed)" if event.error else ""
                body.append(f"Result{failed}:\n\n```\n{cut(event.result)}\n```")
            parts.append("\n\n".join([heading, *body]) + "\n")
        else:
            parts.append(f"## {at} · {said_by(event)}\n\n{event.text}\n")
    return "\n".join(parts)


def tool_input(text: str) -> str:
    """A tool's input as written, its JSON indented where it is JSON."""
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        return text
