"""A session's peek: what the sidebar's card tells of a session without opening it.

Its state, how long ago it was active and, only while it waits, what it waits on, word for
word: the question its harness read (`SessionInfo.question`) as the chat's card words it,
else the sign-in's reason, else its last words. Two lines are written by its harness's
smallest model, only when a peek asks and only for a session under its own login whose
harness can be asked a question (`Capabilities.one_shot`), as a session is named
(`session_naming.py`): what the session is about, once per conversation from its start, and
its latest thread, again only when the latest messages changed since. Both are kept in the
session's record, so a peek shows them at once; a second peek of the session waits for the
one asking, and a model that fails leaves what was written, with the reason. A session whose
lines are never written says why (`SessionPeek.unasked`).
"""

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

import anyio

from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.chat_records import ChatEvent
from qoqpit.kernel.harness_questions import Question, ask_for
from qoqpit.kernel.harnesses import HarnessError, WaitingFor
from qoqpit.kernel.model_sources import OWN_LOGIN
from qoqpit.kernel.peek_records import KeptPeek
from qoqpit.kernel.questions import AgentQuestion
from qoqpit.kernel.session_naming import spent
from qoqpit.kernel.session_records import SessionInfo, SessionRecord, SessionState, now
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

BEGINNING, LATEST, MESSAGE, QUESTION = 20_000, 8_000, 1_500, 1_200
"""The most characters of the conversation's start and of its latest messages the model is
given, of each message in them, and of a waiting session's question."""
ABOUT_LENGTH, THREAD_LENGTH, ERROR_LENGTH = 300, 400, 200
LINE = re.compile(r"^\W*(about|latest)\W*:\s*(.+)$", re.IGNORECASE)
INSTRUCTIONS = """You write two lines for a card that tells a person, at a glance, what one \
of their coding agent's sessions is about and where it stands. You get the BEGINNING of the \
conversation (or the ABOUT line already written from it) and its LATEST messages: PERSON \
lines are what the person wrote, AGENT lines what the agent answered.
Answer with exactly two lines and nothing else:
About: what this session is about, the task it started from, in up to 20 words
Latest: the latest task or thread of the conversation and where it stands now, in up to \
30 words
Plain words a stranger understands, no file paths, ids or code. Use only what the \
conversation says. Write in the language the person writes in. No full stop at the end."""


class SessionPeek(ApiModel):
    id: str
    name: str
    state: SessionState
    waiting_for: WaitingFor | None = None
    active: datetime
    """When the session last changed or was given a message."""
    about: str | None
    """What the session is about, written once from its conversation's start; None before
    it was written, without a conversation, and where its harness cannot be asked."""
    thread: str | None
    """Its latest task or thread and where it stands; None as `about` is."""
    question: str | None
    """While it waits, what it waits on, word for word; None otherwise."""
    error: str | None
    """Why the two lines could not be written now; what was written before stays."""
    unasked: str | None = None
    """Why the two lines are never written for this session: its harness is not available or
    cannot be asked a question, or the session runs on another model source than its
    harness's own login; None where they can be."""


class PeekId(ApiModel):
    id: str


def messages(events: Sequence[ChatEvent]) -> list[str]:
    """The conversation's words, each as `PERSON:` or `AGENT:` with its text on one line."""
    lines: list[str] = []
    for event in events:
        if event.kind != "message" or event.waiting or not event.text.strip():
            continue
        if event.sender.kind in ("person", "session"):
            who = "PERSON"
        elif event.sender.kind == "agent":
            who = "AGENT"
        else:
            continue
        lines.append(f"{who}: {' '.join(event.text.split())[:MESSAGE]}")
    return lines


def within(lines: Sequence[str], limit: int, *, latest: bool = False) -> str:
    """The first lines, or with `latest` the last, that fit in `limit` characters."""
    kept, length = list[str](), 0
    for line in reversed(lines) if latest else lines:
        if length + len(line) > limit:
            break
        kept.append(line)
        length += len(line) + 1
    return "\n".join(reversed(kept) if latest else kept)


def question_text(question: AgentQuestion) -> str:
    """The question its harness read, as the chat's card words it: its title, its text, for
    a permission what the agent wants to do, and the agent's choices."""
    choices = [f"- {c.label}" + (f": {c.detail}" if c.detail else "") for c in question.choices]
    lines = (question.title, *question.text, question.action, *choices)
    return "\n".join(line for line in lines if line)


def waiting_on(events: Sequence[ChatEvent], info: SessionInfo) -> str | None:
    """What a waiting session waits on, word for word: the question its harness read, else
    the sign-in's reason, else the agent's last words; None while it does not wait."""
    if info.state != "waiting":
        return None
    if info.question is not None:
        text: str | None = question_text(info.question)
    else:
        text = info.reason if info.waiting_for == "login" else None
    words = (e.text for e in reversed(events) if e.kind == "message" and e.sender.kind == "agent")
    text = text or next(words, None) or info.reason
    return text.strip()[:QUESTION] if text else None


def lines_of(answer: str) -> dict[str, str]:
    """The answer's About and Latest lines, by `about` and `latest`."""
    found: dict[str, str] = {}
    for line in answer.splitlines():
        if (match := LINE.match(line.strip())) is not None:
            text = " ".join(match[2].replace("*", " ").split()).rstrip(".")
            found.setdefault(match[1].lower(), text)
    return found


def question(kept: KeptPeek | None, beginning: str, latest: str) -> str:
    """What the model is asked: the About line already written, else the conversation's
    start, and its latest messages."""
    if kept is not None and kept.about:
        return f"ABOUT (already written, keep it):\n{kept.about}\n\nLATEST:\n{latest}\n"
    return f"BEGINNING:\n{beginning}\n\nLATEST:\n{latest}\n"


@dataclass
class Peeks:
    sessions: Sessions
    locks: dict[str, anyio.Lock] = field(default_factory=dict)

    def unasked(self, record: SessionRecord) -> str | None:
        """Why the session's harness is never asked for its lines, or None."""
        available = self.sessions.sources.available(record)
        if isinstance(available, str):
            return available
        if available[0].capabilities.one_shot is None:
            return f"{available[0].name} cannot be asked for one"
        return None if record.source == OWN_LOGIN else "it runs on another model source"

    async def peek(self, id: str) -> SessionPeek:
        record, info = self.sessions.record(id), self.sessions.info(id)
        events = (await self.sessions.chats.open(id)).timeline()
        shown = SessionPeek(
            id=id,
            name=info.name,
            state=info.state,
            waiting_for=info.waiting_for,
            active=info.active,
            about=None,
            thread=None,
            question=waiting_on(events, info),
            error=None,
            unasked=self.unasked(record),
        )
        said = messages(events)
        if not said or shown.unasked is not None:
            return shown
        async with self.locks.setdefault(id, anyio.Lock()):
            kept, error = await self.written(id, said)
        return shown.model_copy(
            update={
                "about": kept.about if kept else None,
                "thread": kept.thread if kept else None,
                "error": error,
            }
        )

    async def written(self, id: str, said: Sequence[str]) -> tuple[KeptPeek | None, str | None]:
        """The lines kept for the conversation, written again when its latest messages
        changed, with the reason when they could not be."""
        record = self.sessions.record(id)
        kept = record.peek
        if kept is not None and kept.conversation != record.conversation:
            kept = None
        latest = within(said, LATEST, latest=True)
        source = hashlib.sha256(json.dumps([INSTRUCTIONS, latest]).encode()).hexdigest()
        if kept and kept.about and kept.thread and kept.source == source:
            return kept, None
        text = question(kept, within(said, BEGINNING), latest)
        try:
            asking = Question(INSTRUCTIONS, text)
            answer = await ask_for(self.sessions, record, f"peek-{id}", asking)
        except HarnessError as error:
            log.info("session %s was not peeked at: %s", id, error)
            return kept, str(error)[:ERROR_LENGTH]
        log.warning("session %s was asked for a peek: %s", id, spent(answer))
        found = lines_of(answer.text)
        about = kept.about if kept is not None and kept.about else found.get("about")
        if "latest" not in found or not about:
            return kept, "the model's answer could not be read"
        written = KeptPeek(
            conversation=record.conversation,
            about=about[:ABOUT_LENGTH],
            thread=found["latest"][:THREAD_LENGTH],
            source=source,
            at=now(),
        )
        await self.sessions.update(id, peek=written)
        return written, None


def declare(kernel: Namespace, sessions: Sessions) -> None:
    peeks = Peeks(sessions)

    @kernel.method("sessions.peek", finish_on_disconnect=True)
    async def peek(params: PeekId) -> SessionPeek:
        """What a session's card tells without opening it: its name, state and when it was
        active; while it waits, what it waits on, word for word; and, written by its
        harness's smallest model when its harness can be asked a question, what it is about
        (once per conversation) and its latest thread (again once the conversation grew),
        with `error` saying why they could not be written now and `unasked` why they never
        are."""
        return await peeks.peek(params.id)
