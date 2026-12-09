"""Naming a session from its conversation.

A session Qoqpit numbered at its start, by its harness's name, is named once, after its first
exchange, while the setting `kernel.sessions.autoName` is on and its harness can be asked
a question (`Capabilities.one_shot`): the harness's smallest model is asked, under the
session's own login in its place, or in PRoot with its home, for at most three words in
the conversation's language. The record notes that the question was asked before it is,
so a session is asked about once, after a restart or a resume too, and a failed or slow
answer leaves the name as it is. A name the person gave, at the start or by renaming the
session, is never replaced, and a rename after the question was asked keeps the person's.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import anyio

from qoqpit.kernel.chat_records import ChatEvent
from qoqpit.kernel.harness_questions import Question, ask
from qoqpit.kernel.harnesses import AgentState, HarnessError
from qoqpit.kernel.model_sources import OWN_LOGIN
from qoqpit.kernel.one_shot import OneShotAnswer
from qoqpit.kernel.settings import Setting

if TYPE_CHECKING:
    from qoqpit.kernel.session_records import SessionRecord
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

AUTO_NAME = Setting(
    name="sessions.autoName",
    value_type=bool,
    default=True,
    label="Name sessions from their conversation",
    description="After a new session's first exchange, ask its harness's smallest model "
    "once for a short name: one short paid model call per session. A name you gave is "
    "never replaced.",
    order=24,
    section="Sessions",
)
WORDS, LENGTH = 3, 30
"""The most words and characters of a name from the conversation."""
PART = 2000
"""The most characters of each side of the first exchange the model is given."""
TAKEN = 50
"""The most names of other sessions the model is told are taken."""
WAIT, POLL = 10.0, 0.5
"""Seconds the first exchange may take to reach the chat after the agent's turn ends."""
UNWANTED = re.compile(r"[\x00-\x1f:./\\\"'`*#_]")
INSTRUCTIONS = """You name sessions in a developer's list of AI coding agent sessions. \
Each session holds one conversation between a person and an agent; you are given how it \
began: the first message and the agent's first answer. Answer with a name for the \
session and nothing else.
- At most three words and at most 30 characters, so that it fits a small row and tells \
this session from the others at a glance.
- Name the subject of the work: the feature, the bug, the screen, the pull request or \
the repository it is about. Do not name the activity ("Fixing", "Working on"), the \
agent or the tool, and do not use the word "session".
- Plain words and spaces only: no quotes, colons, dots, slashes or emoji.
- Write in the language the first message is written in.
- Do not use any of the names already taken.
Use only what the exchange, the folder and the taken names tell you."""


def cut(text: str) -> str:
    """The text, or its start and end when it is longer than `PART`."""
    text = text.strip()
    if len(text) <= PART:
        return text
    return f"{text[: PART // 2]}\n[...]\n{text[-PART // 2 :]}"


def first_exchange(events: Sequence[ChatEvent]) -> tuple[str, str] | None:
    """The first message given to the agent and its words in answer, once both are in."""
    asked, answered = None, list[str]()
    for event in events:
        if event.kind != "message" or event.waiting:
            continue
        if asked is None:
            asked = event.text if event.sender.kind in ("person", "session") else None
        elif event.sender.kind == "agent":
            answered.append(event.text)
        elif answered:
            break
    if asked is None or not answered:
        return None
    return asked, "\n\n".join(answered)


def question(folder: str, taken: Sequence[str], asked: str, answered: str) -> str:
    names = "\n".join(taken[:TAKEN]) or "(none)"
    return (
        f"FOLDER\n{folder}\n\nNAMES ALREADY TAKEN\n{names}\n\n"
        f"FIRST MESSAGE\n{cut(asked)}\n\nTHE AGENT'S FIRST ANSWER\n{cut(answered)}"
    )


def spent(answer: OneShotAnswer) -> str:
    """The model, tokens and cost of an answer, as its harness reported them."""
    usage = answer.usage
    tokens = (
        f"{usage.model}, {usage.fresh_input} fresh input, {usage.cache_write} cache write, "
        f"{usage.cache_read} cache read and {usage.output} output tokens"
        if usage is not None
        else "model and tokens not reported"
    )
    cost = "cost not reported" if answer.cost is None else f"${answer.cost:.6f}"
    return f"{tokens}, {cost}"


def clean(answer: str) -> str:
    """At most `WORDS` plain words of the answer's first line, shortened at a word to
    `LENGTH` characters; empty when nothing is left."""
    line = next((line for line in answer.splitlines() if line.strip()), "")
    words = UNWANTED.sub(" ", line).split()[:WORDS]
    while len(" ".join(words)) > LENGTH and len(words) > 1:
        words.pop()
    return " ".join(words)[:LENGTH].strip().lstrip("-").strip()


@dataclass
class Naming:
    sessions: "Sessions"
    asking: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.setting = self.sessions.sources.settings.declare("kernel", AUTO_NAME)

    def turned(self, id: str, state: AgentState) -> None:
        """After the agent's turn ends, name the session once its first exchange is in."""
        if state.activity in ("idle", "waiting") and id not in self.asking and self.wanted(id):
            self.asking.add(id)
            self.sessions.tasks().start_soon(self._name, id)

    def wanted(self, id: str) -> bool:
        record = self.sessions.records.get(id)
        if record is None or record.ended is not None or record.name_asked:
            return False
        if record.named_by != "qoqpit" or record.source != OWN_LOGIN:
            return False
        available = self.sessions.sources.available(record)
        if isinstance(available, str) or available[0].capabilities.one_shot is None:
            return False
        return self.sessions.sources.settings.value(self.setting)

    async def _name(self, id: str) -> None:
        try:
            exchange = await self.exchange(id)
            if exchange is not None and self.wanted(id):
                record = await self.sessions.update(id, name_asked=True)
                name = await self.ask(record, *exchange)
                if name:
                    await self.rename(id, record.name, name)
        except Exception:
            log.warning("session %s could not be named", id, exc_info=True)
        finally:
            self.asking.discard(id)

    async def exchange(self, id: str) -> tuple[str, str] | None:
        chat = await self.sessions.chats.open(id)
        with anyio.move_on_after(WAIT):
            while (found := first_exchange(chat.timeline())) is None:  # noqa: ASYNC110 - the chat is read as it grows
                await anyio.sleep(POLL)
            return found
        return None

    async def ask(self, record: "SessionRecord", asked: str, answered: str) -> str | None:
        available = self.sessions.sources.available(record)
        if isinstance(available, str):
            return None
        harness, place = available
        live = self.sessions.live.get(record.id)
        if live is not None and live.place is not None:
            place = live.place
        taken = [other.name for other in self.others(record)]
        text = question(record.folder, taken, asked, answered)
        home = record.proot_home if record.run_in_proot else None
        if record.run_in_proot and home is None:
            return None
        try:
            answer = await ask(
                harness, place, f"name-{record.id}", Question(INSTRUCTIONS, text), home=home
            )
        except HarnessError as error:
            log.info("session %s was not named: %s", record.id, error)
            return None
        log.warning("session %s was asked for a name: %s", record.id, spent(answer))
        name = clean(answer.text)
        return name if name and name not in taken else None

    def others(self, record: "SessionRecord") -> list["SessionRecord"]:
        records = self.sessions.records.values()
        return [other for other in records if other.id != record.id and other.ended is None]

    async def rename(self, id: str, before: str, name: str) -> None:
        """Give the session the name, unless it was renamed or ended meanwhile."""
        sessions = self.sessions
        async with sessions.record_lock:
            record = sessions.records.get(id)
            if record is None or record.named_by != "qoqpit" or record.name != before:
                return
            if record.ended is not None or name in {o.name for o in self.others(record)}:
                return
            update = {"name": name, "named_by": "conversation"}
            await sessions.keep_records({**sessions.records, id: record.model_copy(update=update)})
        sessions.changed(id)
