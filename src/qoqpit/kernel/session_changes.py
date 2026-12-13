"""Change a running session's model or reasoning effort for that session only, and its
auto-compact size, or compact its conversation now:
`kernel.sessions.changes|change|withdrawChange` and their event.

A change waits while the agent works or asks in a dialog and while an earlier message waits, and
the messages given after it wait for it (`waiting_before`). It is given to the harness
beside the chat's queue, one at a time, under the queue's own lock. The harness's own
confirmation decides the result: once applied, the record asks for the new model, which
the header names until a reply names its own. Waiting changes are kept in memory only.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import uuid4

import anyio
from anyio.abc import TaskGroup

from qoqpit.kernel.api.table import ApiModel, Namespace, RpcError
from qoqpit.kernel.change_records import (
    COMPACT_NOW,
    COMPACTING,
    COMPACTION_KEY,
    KINDS,
    MAKING,
    NOW,
    ChangeAnswer,
    ChangeChoice,
    ChangeDone,
    ChangeKey,
    ChangeModel,
    ChangeOptions,
    ChangeRequest,
    ChangesState,
    SessionKey,
    WaitingChange,
    compact_label,
    effort_label,
    not_offered,
    said,
)
from qoqpit.kernel.chat_records import Kept
from qoqpit.kernel.harnesses import (
    Change,
    ChangeKind,
    ChangeOutcome,
    Changes,
    ChangingSession,
    HarnessError,
    Model,
)
from qoqpit.kernel.model_sources import OWN_LOGIN
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.session_records import SessionRecord, now, refused, same_model
from qoqpit.kernel.sessions import Sessions

CHANGED = "kernel.sessions.changes.changed"
POLL = 0.5
NEAR = timedelta(minutes=1)
"""How near a compaction asked for here one the harness reports is taken to be the same."""
WORKING = "Waits until the agent is idle."
EARLIER = "Waits for an earlier message to reach the agent."
STOPPED = "The agent is not running."
CANNOT = "The agent cannot change this while it runs."
NOTHING = "The agent offers no choice to make now."
KEPT = "{} keeps this size for {} on this computer and account, past this session."


def model_in_use(record: SessionRecord, models: list[Model]) -> Model | None:
    """The offered model the session's newest reply came from, else the one it asks for."""
    used = record.answered or record.model
    if used is None:
        return None
    bare = used.removesuffix("[1m]")
    return next(
        (m for m in models if used in (m.id, m.resolved) or same_model(m.resolved or m.id, bare)),
        None,
    )


def kinds_of(changes: Changes, models: list[Model]) -> list[ChangeKind]:
    """The kinds the harness changes that have something to choose from now."""
    efforts = bool(changes.efforts) or any(model.efforts for model in models)
    offered = {"model": bool(models), "effort": efforts, "compact": bool(changes.compact)}
    return [kind for kind in KINDS if kind in changes.kinds and offered.get(kind, True)]


@dataclass
class Pending:
    kind: ChangeKind
    value: str
    label: str
    at: datetime
    change: Change
    resolved: str | None = None
    reason: str = WORKING
    kept: str | None = None
    """Where the harness also keeps the change past the session, said once it is made."""
    began: datetime | None = None

    def shown(self) -> WaitingChange:
        return WaitingChange(
            kind=self.kind,
            value=self.value,
            label=self.label,
            at=self.at,
            reason=self.reason,
            since=self.began,
        )


@dataclass
class Offer:
    record: SessionRecord
    changes: Changes | None
    models: list[Model]
    models_reason: str | None
    session: ChangingSession | None
    harness: str = ""


@dataclass
class SessionChanges:
    sessions: Sessions
    publish: Callable[[str, ApiModel], object]
    waiting: dict[str, dict[ChangeKind, Pending]] = field(default_factory=dict)
    last: dict[str, ChangeDone] = field(default_factory=dict)
    applying: dict[str, Pending] = field(default_factory=dict)
    applied: dict[str, datetime] = field(default_factory=dict)
    """When the session's model or effort last changed, by its id."""
    locks: dict[str, anyio.Lock] = field(default_factory=dict)
    wakes: dict[str, anyio.Event] = field(default_factory=dict)
    made: Callable[[str], object] = lambda _id: None
    """Told the session's id after each change it made, so that what it reports is read anew."""
    _tasks: TaskGroup | None = None

    def __post_init__(self) -> None:
        self.sessions.switches.guards.append(self.switched)

    def switched(self, id: str) -> str | None:
        """Let go of the changes waiting for a session whose agent is switched, which were
        meant for its earlier agent; refused while one is being made in it."""
        if id in self.applying:
            return "a change is being made in its agent; try again once it is done"
        self.applied.pop(id, None)
        if self.waiting.pop(id, None) is not None:
            self.announce(id)
        return None

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Try the waiting changes while the context lasts."""
        async with anyio.create_task_group() as tasks:
            self._tasks = tasks
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    def waiting_before(self, id: str, at: datetime, _kept: Kept) -> bool:
        """Whether a change given before `at` still waits for this session."""
        return any(pending.at < at for pending in self.waiting.get(id, {}).values())

    def state(self, id: str) -> ChangesState:
        making = self.applying.get(id)
        waiting = sorted(self.waiting.get(id, {}).values(), key=lambda pending: pending.at)
        return ChangesState(
            id=id,
            waiting=[pending.shown() for pending in waiting],
            making=None if making is None else making.shown(),
            last=self.last.get(id),
        )

    async def offer(self, id: str) -> Offer:
        record = self.sessions.record(id)
        live = self.sessions.live.get(id)
        found = self.sessions.sources.available(record)
        harness = None if isinstance(found, str) else found[0]
        changes = None if harness is None else harness.capabilities.changes
        session = None if live is None else live.session
        running = live is not None and live.state.activity not in ("ended", "starting")
        if not (running and isinstance(session, ChangingSession)) or record.ended is not None:
            session = None
        models, reason = list[Model](), None
        if harness is not None and changes is not None and record.source == OWN_LOGIN:
            source = self.sessions.sources.source(OWN_LOGIN)
            offer = await self.sessions.sources.offered(
                source, harness, record.place, proot=record.run_in_proot, fresh=False
            )
            models, reason = list(offer.models), offer.reason
        name = "" if harness is None else harness.name
        return Offer(record, changes, models, reason, session, name)

    async def options(self, id: str) -> ChangeOptions:
        offer = await self.offer(id)
        changes, models = offer.changes, offer.models
        kinds = [] if changes is None or offer.session is None else kinds_of(changes, models)
        why = None if kinds else self.why(offer)
        used = model_in_use(offer.record, models)
        return ChangeOptions(
            **self.state(id).model_dump(),
            kinds=kinds,
            reason=why,
            models=[ChangeModel(id=m.id, name=m.name, efforts=list(m.efforts)) for m in models],
            models_reason=offer.models_reason,
            model=None if used is None else used.id,
            efforts=[
                ChangeChoice(value=e, label=effort_label(e))
                for e in (changes.efforts if changes else ())
            ],
            effort=offer.record.effort,
            compact=[
                ChangeChoice(value=s, label=compact_label(s))
                for s in (changes.compact if changes else ())
            ],
            compact_kept=bool(changes and changes.compact_kept),
        )

    def outdated(self, id: str, at: datetime) -> bool:
        """Whether a reply written at `at` came before the session's newest change of its
        model or effort, and so does not say what the agent runs now."""
        applied = self.applied.get(id)
        return applied is not None and at < applied

    def why(self, offer: Offer) -> str:
        if offer.changes is None:
            return CANNOT
        return STOPPED if offer.session is None else offer.models_reason or NOTHING

    async def change(self, params: ChangeRequest) -> ChangeAnswer:
        id = params.id
        offer = await self.offer(id)
        changes = offer.changes
        if changes is None or offer.session is None:
            raise refused(self.why(offer), id=id)
        if params.kind not in (kinds := kinds_of(changes, offer.models)):
            raise refused(CANNOT if kinds else self.why(offer), id=id)
        pending = self.pending(offer, changes, params)
        if (applying := self.applying.get(id)) is not None and applying.kind == params.kind:
            raise refused("A change of this kind is being made now.", id=id)
        if self.unchanged(offer, pending):
            self.waiting.get(id, {}).pop(params.kind, None)
            self.announce(id)
            return ChangeAnswer(outcome="applied", reason=None, state=self.state(id))
        self.waiting.setdefault(id, {})[params.kind] = pending
        self.announce(id)
        await self.attempt(id)
        if params.kind in self.waiting.get(id, {}):
            self.follow(id)
            why = self.waiting[id][params.kind].reason
            return ChangeAnswer(outcome="waiting", reason=why, state=self.state(id))
        done = self.last.get(id)
        outcome = done.outcome if done is not None else "failed"
        reason = done.reason if done is not None else None
        return ChangeAnswer(outcome=outcome, reason=reason, state=self.state(id))

    def pending(self, offer: Offer, changes: Changes, params: ChangeRequest) -> Pending:
        record, models, at = offer.record, offer.models, now()
        if params.kind == "compaction":
            if params.value != NOW:
                raise not_offered(params, [NOW])
            change = Change("compaction", NOW, None, record.effort, models)
            return Pending("compaction", NOW, COMPACT_NOW, at, change)
        if params.kind == "model":
            chosen = next((m for m in models if m.id == params.value), None)
            if chosen is None:
                raise not_offered(params, [m.id for m in models])
            change = Change("model", chosen.id, chosen, record.effort, models)
            return Pending("model", chosen.id, chosen.name, at, change, chosen.resolved)
        if params.kind == "effort":
            model = self.next_model(offer)
            efforts = list(model.efforts if model and model.efforts else changes.efforts)
            if params.value not in efforts:
                raise not_offered(params, efforts)
            change = Change("effort", params.value, model, record.effort, models)
            return Pending("effort", params.value, effort_label(params.value), at, change)
        if params.value not in changes.compact:
            raise not_offered(params, list(changes.compact))
        change = Change("compact", params.value, None, record.effort, models)
        pending = Pending("compact", params.value, compact_label(params.value), at, change)
        if changes.compact_kept:
            used = model_in_use(record, models)
            pending.kept = KEPT.format(offer.harness, used.name if used else "the model in use")
        return pending

    def next_model(self, offer: Offer) -> Model | None:
        """The model an effort is set on: one that waits to be chosen, else the one in use."""
        waiting = self.waiting.get(offer.record.id, {}).get("model")
        if waiting is not None and waiting.change.model is not None:
            return waiting.change.model
        return model_in_use(offer.record, offer.models)

    def unchanged(self, offer: Offer, pending: Pending) -> bool:
        record = offer.record
        if pending.kind == "effort":
            waiting_model = "model" in self.waiting.get(record.id, {})
            return not waiting_model and record.effort == pending.value
        if pending.kind == "model":
            used = model_in_use(record, offer.models)
            return used is not None and used.id == pending.value
        return False

    async def withdraw(self, params: ChangeKey) -> ChangesState:
        applying = self.applying.get(params.id)
        if applying is not None and applying.kind == params.kind:
            raise refused("The change is being made in the agent now.", id=params.id)
        if self.waiting.get(params.id, {}).pop(params.kind, None) is not None:
            self.announce(params.id)
        return self.state(params.id)

    def announce(self, id: str) -> None:
        if not self.waiting.get(id):
            self.waiting.pop(id, None)
        self.publish(CHANGED, self.state(id))

    def follow(self, id: str) -> None:
        if id in self.wakes or self._tasks is None:
            return
        self.wakes[id] = anyio.Event()
        self._tasks.start_soon(self._follow, id)

    async def _follow(self, id: str) -> None:
        try:
            while self.waiting.get(id):
                with anyio.move_on_after(POLL):
                    await self.wakes[id].wait()
                self.wakes[id] = anyio.Event()
                await self.attempt(id)
        finally:
            self.wakes.pop(id, None)

    async def attempt(self, id: str) -> None:
        """Give the waiting changes to the harness, the oldest first, while it takes them."""
        async with self.locks.setdefault(id, anyio.Lock()):
            while self.waiting.get(id) and await self._attempt_one(id):
                pass

    async def _attempt_one(self, id: str) -> bool:
        pending = min(self.waiting[id].values(), key=lambda each: each.at)
        live, record = self.sessions.live.get(id), self.sessions.records.get(id)
        session = None if live is None else live.session
        if record is None or record.ended is not None or not isinstance(session, ChangingSession):
            self.waiting.pop(id, None)
            self.announce(id)
            return False
        if live is None or live.state.activity == "ended":
            await self.done(id, pending, ChangeOutcome("refused", STOPPED), notice=False)
            return True
        chat = await self.sessions.chats.open(id)
        async with chat.dispatch:
            reason = self.blocked(id, pending, chat.kept)
            if reason is None:
                waited, pending.reason, pending.began = pending.reason, making(pending), now()
                self.applying[id] = pending
                self.announce(id)
                try:
                    outcome = await give(session, pending.change)
                finally:
                    self.applying.pop(id, None)
                    pending.reason = waited
                if outcome.result == "busy":
                    pending.reason, pending.began = outcome.reason or WORKING, None
                    self.announce(id)
                    return False
        if reason is not None:
            if reason != pending.reason:
                pending.reason = reason
                self.announce(id)
            return False
        await self.done(id, pending, outcome)
        return True

    def blocked(self, id: str, pending: Pending, kept: Kept) -> str | None:
        live = self.sessions.live.get(id)
        state = None if live is None else live.state
        # A turn that ended in a question rests too, with no dialog to answer.
        ended = state is not None and state.waiting_for == "question" and state.question is None
        if state is None or not (state.activity == "idle" or ended):
            return WORKING
        if any(row.at < pending.at for row in kept.waiting):
            return EARLIER
        return None

    async def done(
        self, id: str, pending: Pending, outcome: ChangeOutcome, *, notice: bool = True
    ) -> None:
        result = "failed" if outcome.result == "busy" else outcome.result
        if result == "applied":
            # Why: the session keeps the new value before the change stops waiting, so no
            # reader finds it made with the value from before; until then it is being made
            # and cannot be withdrawn.
            self.applying[id] = pending
            try:
                await self.keep(id, pending, outcome)
            finally:
                self.applying.pop(id, None)
        if self.waiting.get(id, {}).get(pending.kind) is pending:
            del self.waiting[id][pending.kind]
        self.last[id] = ChangeDone(
            kind=pending.kind,
            value=pending.value,
            label=pending.label,
            outcome=result,
            reason=outcome.reason if result != "applied" else None,
            at=now(),
            before=outcome.before,
            after=outcome.after,
        )
        if result == "applied":
            self.made(id)
        if notice:
            await self.tell(id, pending)
        self.announce(id)

    def compacted_on_request(self, id: str, ended: datetime) -> bool:
        """Whether a compaction that ended at `ended` is one asked for here, being made now
        or made near then, whose notice is this one's to give."""
        applying, last = self.applying.get(id), self.last.get(id)
        if applying is not None and applying.kind == "compaction":
            return True
        return last is not None and last.kind == "compaction" and abs(last.at - ended) <= NEAR

    async def tell(self, id: str, pending: Pending) -> None:
        """Say in the chat what became of the change; a compaction's notice is keyed, so
        that the page adds its time, with its sizes as shares of the window when known."""
        done, record = self.last[id], self.sessions.records.get(id)
        took = None if pending.began is None else done.at - pending.began
        size = None if record is None else record.context
        text = said(done, pending.kept, took, None if size is None else size.window)
        compaction = done.kind == "compaction" and done.outcome == "applied"
        key = f"{COMPACTION_KEY}{uuid4().hex}" if compaction else None
        await self.sessions.chats.notice(id, text, key=key)

    async def keep(self, id: str, pending: Pending, outcome: ChangeOutcome) -> None:
        if pending.kind == "compaction":
            return
        fields: dict[str, object] = {"compact": pending.value} if pending.kind == "compact" else {}
        if pending.kind == "model":
            fields = {"model": pending.value, "resolved_model": pending.resolved, "answered": None}
        if pending.kind == "effort" or outcome.effort is not None:
            fields["effort"] = fields["asked_effort"] = outcome.effort or pending.value
        if fields:
            self.applied[id] = now()
            try:
                await self.sessions.update(id, **fields)
            except RpcError:
                return
            self.sessions.changed(id)


def making(pending: Pending) -> str:
    return COMPACTING if pending.kind == "compaction" else MAKING


async def give(session: ChangingSession, change: Change) -> ChangeOutcome:
    try:
        return await session.change(change)
    except (HarnessError, PlaceError, OSError) as error:
        return ChangeOutcome("failed", str(error) or type(error).__name__)


def declare(kernel: Namespace, changes: SessionChanges) -> None:
    kernel.topic(
        "sessions.changes.changed",
        ChangesState,
        "A change of a running session's model, effort or auto-compact size, or a compaction "
        "of its conversation, began to wait, was withdrawn, began, or was made, refused or "
        "failed.",
    )

    @kernel.method("sessions.changes")
    async def options(params: SessionKey) -> ChangeOptions:
        """What a running session can change for itself now, the choices of each, what is in
        use, and the changes that wait. A model is offered from its harness's own login."""
        return await changes.options(params.id)

    @kernel.method("sessions.change", finish_on_disconnect=True)
    async def change(params: ChangeRequest) -> ChangeAnswer:
        """Change the session's model or effort for this session only, never a default of
        the harness's new sessions, or its auto-compact size, which a harness with
        `compactKept` also keeps for that model past the session; or compact its
        conversation now (`compaction`, `now`) with the harness's own command, the tokens it
        held before and after said in `last` once the harness confirms it.

        Made at once while the agent is idle; otherwise it waits (`waiting`) and is made
        once the agent is idle and the messages given before it have reached the agent,
        and later messages wait for it. A newer change of the same kind replaces a waiting
        one. `applied` is what the harness confirmed; `refused` and `failed` say why.
        """
        return await changes.change(params)

    @kernel.method("sessions.withdrawChange", finish_on_disconnect=True)
    async def withdraw(params: ChangeKey) -> ChangesState:
        """Withdraw a waiting change; refused while it is being made."""
        return await changes.withdraw(params)
