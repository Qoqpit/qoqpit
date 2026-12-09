"""The steps of what an agent does beside its answers (`qoqpit.kernel.harness_side_work`),
played like the others (`qoqpit.testing.fake_harness`), and how the fake harness keeps them."""

import json
from dataclasses import dataclass, replace
from datetime import datetime

from qoqpit.kernel.harness_side_work import (
    Background,
    BackgroundKind,
    Compaction,
    SideWork,
    Trigger,
)
from qoqpit.kernel.harnesses import ConversationEvent, Usage


@dataclass(frozen=True)
class BeginsCompacting:
    """The agent begins to compact its conversation: by itself (`auto`) or on request."""

    trigger: Trigger


@dataclass(frozen=True)
class Compacts:
    """The compaction under way ends, with the tokens the conversation held before it and
    those it left."""

    before: int
    after: int


@dataclass(frozen=True)
class StartsInBackground:
    """The agent calls a tool that starts a command, or a subagent, in the background and
    returns at once. `label` is the command, or what the subagent is asked to do."""

    kind: BackgroundKind
    label: str
    call: str
    usage: Usage


@dataclass(frozen=True)
class EndsInBackground:
    """What the tool call `call` started in the background ends, and the program says so."""

    call: str


SideStep = BeginsCompacting | Compacts | StartsInBackground | EndsInBackground
TOOLS = {"command": ("shell", "command"), "subagent": ("agent", "description")}
"""The fake's tool for each kind, and the input that names what it does."""


class FakeSideWork:
    """What the fake agent does beside its answers, as the steps played say: the side of the
    fake session (`FakeSession`)."""

    work: SideWork | None = None
    compactions = 0
    _usage: dict[str, Usage]

    async def side_work(self) -> SideWork | None:
        return self.work

    def played(self, step: SideStep, id: str, at: datetime) -> list[ConversationEvent]:
        """Take `step`, played as the event `id`; the events it adds to the conversation."""
        work = self.work or SideWork()
        compaction = work.compaction
        match step:
            case BeginsCompacting(trigger):
                self.compactions += 1
                compaction = Compaction(f"compaction-{self.compactions}", trigger, at)
            case Compacts(before, after) if compaction is not None:
                compaction = replace(compaction, ended=at, before=before, after=after)
            case StartsInBackground(kind, label, call, usage):
                self._usage[usage.reply] = usage
                task = Background(call, kind, label, at)
                self.work = replace(work, background=(*work.background, task))
                tool, key = TOOLS[kind]
                text = json.dumps({key: label, "background": True})
                started = "Started in the background."
                return [
                    ConversationEvent(f"{id}-call", "tool-call", at, text, usage.reply, tool, call),
                    ConversationEvent(f"{id}-result", "tool-result", at, started, call=call),
                ]
            case EndsInBackground(call):
                kept = tuple(task for task in work.background if task.id != call)
                self.work = replace(work, background=kept)
                return []
        self.work = replace(work, compaction=compaction)
        return []
