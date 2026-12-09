"""Switching a session's agent to another harness (`kernel.sessions.switch`): the same
session, with its name, kind, folder, place, notes and place in the list, goes on in a new
conversation of the harness chosen, which `kernel.sessions.switchChoices` offers where it
can start now.

The switch is kept in the session's record at each step (`SessionRecord.switch`), so that
a kernel that starts again finishes or undoes it: `ending` while the earlier agent ends;
`starting` once its end is confirmed and the record names the new harness, the earlier run
kept to be put back; then gone once the new agent was launched, or `failed`, with the
reason, the earlier run put back and its conversation resumable, until its agent runs
again. The messages waiting for the session are handed over once what the earlier agent
took is known: the rest wait, held, for the new agent, in their order. The new agent gets
the conversation so far as a file in the place (`switch_records.transcript`), which its
instructions point to; nothing of it is pasted into a message.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import uuid4

import anyio

from qoqpit.kernel import session_recovery
from qoqpit.kernel.api.table import Namespace, RpcError
from qoqpit.kernel.full_folders import full_record
from qoqpit.kernel.harness_setup import CheckedHarness
from qoqpit.kernel.harnesses import HARNESSES, Harness, HarnessError, TerminalInputSession
from qoqpit.kernel.model_sources import OWN_LOGIN
from qoqpit.kernel.places import Place, PlaceError, SecretPlace
from qoqpit.kernel.session_end import end_agent, handover_launch, remove_terminal
from qoqpit.kernel.session_isolation import require_proot
from qoqpit.kernel.session_logins import SignedOutError, select_login
from qoqpit.kernel.session_placement import launch_worker, session_worker
from qoqpit.kernel.session_records import (
    AgentRun,
    Live,
    NewSession,
    Opening,
    SessionInfo,
    SessionRecord,
    Switch,
    now,
    refused,
)
from qoqpit.kernel.session_sources import Choice, scrub
from qoqpit.kernel.switch_records import (
    CONVERSATION,
    SwitchChoice,
    SwitchChoices,
    SwitchQuery,
    SwitchRequest,
    pointer,
    sentence,
    took_over,
    transcript,
)

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

CHECK_TIME = 15
"""Seconds each harness has to say whether it can start in the session's place."""
END_WAIT = 10
"""Seconds the earlier agent's conversation has to be followed to its end once it ended."""
POLL = 0.05
INTERRUPTED = "Qoqpit stopped before {} started"
UNREAD = "what the earlier agent took of the waiting messages is not known"


def local(place: Place) -> bool:
    """Whether the place is the kernel's own computer."""
    return isinstance(place, SecretPlace) and place.credential_scope == "local"


def where(place: Place) -> str:
    return "this computer" if local(place) else place.name


def reason_of(error: RpcError) -> str:
    return str((error.data or {}).get("reason") or error.message)


@dataclass
class Switches:
    sessions: "Sessions"
    guards: list[Callable[[str], str | None]] = field(default_factory=list)
    """Asked before the earlier agent ends: why the session's agent cannot be switched now,
    or None once what was kept waiting for the earlier agent is let go."""

    def blocked(self, record: SessionRecord) -> str | None:
        """Why the session's agent cannot be switched now, whatever the harness."""
        sessions, id = self.sessions, record.id
        checks = (
            (record.side is not None, "a side chat keeps the agent it was opened with"),
            (record.ended is not None, "the session has ended"),
            (id in sessions.starting or id in sessions.ending, "the session is starting or ending"),
            (record.sleep is not None, "the session sleeps or is about to; wake it first"),
            (sessions.unknown(record), "it is not known whether its agent still runs"),
        )
        if reason := next((why for found, why in checks if found), None):
            return reason
        try:
            sessions.sources.require_place_running(record.place)
        except RpcError as error:
            return reason_of(error)
        return None

    def require(self, record: SessionRecord, harness: Harness, *, stop_work: bool) -> None:
        reason = self.blocked(record)
        live = self.sessions.live.get(record.id)
        if reason is None and record.harness == harness.id:
            reason = f"the session already runs {harness.name}"
        if reason is None and live is not None and live.state.activity in ("working", "waiting"):
            reason = None if stop_work else "its agent is working; switching ends its work"
        if reason is not None:
            raise refused(reason, id=record.id)

    async def choices(self, id: str) -> SwitchChoices:
        record = self.sessions.record(id)
        blocked = self.blocked(record)
        harnesses = self.sessions.contributions.of(HARNESSES)
        current = harnesses.get(record.harness)
        name = record.harness if current is None else current.implementation.name
        shown = [
            SwitchChoice(
                harness=record.harness,
                name=name,
                current=True,
                model=record.answered or record.model,
            )
        ]
        others = [c.implementation for h, c in harnesses.items() if h != record.harness]
        found: dict[str, SwitchChoice] = {}

        async def check(harness: Harness) -> None:
            found[harness.id] = await self.choice(record, harness)

        async with anyio.create_task_group() as tasks:
            for harness in others:
                tasks.start_soon(check, harness)
        shown += [found[harness.id] for harness in others]
        return SwitchChoices(id=id, choices=shown, reason=blocked and sentence(blocked))

    async def choice(self, record: SessionRecord, harness: Harness) -> SwitchChoice:
        try:
            with anyio.fail_after(CHECK_TIME):
                chosen = await self.chosen(record, harness)
        except RpcError as error:
            return SwitchChoice(harness=harness.id, name=harness.name, reason=reason_of(error))
        except TimeoutError:
            reason = f"Whether {harness.name} can start here could not be told in time"
            return SwitchChoice(harness=harness.id, name=harness.name, reason=reason)
        return SwitchChoice(harness=harness.id, name=harness.name, model=chosen.model)

    async def chosen(self, record: SessionRecord, harness: Harness) -> Choice:
        """What the new agent starts with: its harness's defaults for a new session in the
        session's place and folder; refused with the reason when it cannot start there now."""
        sources = self.sessions.sources
        place = sources.place(record.place)
        asked = NewSession(
            harness=harness.id,
            place=record.place,
            folder=record.folder,
            run_in_proot=record.run_in_proot,
        )
        try:
            _, _, choice = await sources.for_creation(asked, None)
            if record.run_in_proot:
                await require_proot(place, harness)
            await self.signed_in(record, harness, place, choice)
        except RpcError as error:
            raise refused(sentence(reason_of(error)), id=record.id) from error
        except (HarnessError, OSError, PlaceError) as error:
            raise refused(sentence(str(error)), id=record.id) from error
        return choice

    async def signed_in(
        self, record: SessionRecord, harness: Harness, place: Place, choice: Choice
    ) -> None:
        """Refuse a harness that is not installed or not signed in where the session runs,
        as far as that can be told without running it."""
        own = choice.source.id == OWN_LOGIN and not record.run_in_proot
        if local(place) and isinstance(harness, CheckedHarness):
            found = await harness.check_setup()
            if found.installed is False:
                raise HarnessError(f"not installed on {where(place)}")
            if found.problem is not None:
                raise HarnessError(found.problem)
            if own and found.login is False:
                raise HarnessError(f"not signed in on {where(place)}")
        elif own and harness.capabilities.terminal:
            carry = self.sessions.sources.settings.value(self.sessions.sources.carry_credentials)
            try:
                await select_login(harness, place, record.folder, enabled=carry)
            except SignedOutError as error:
                raise HarnessError(f"not signed in on {where(place)}") from error

    async def switch(self, params: SwitchRequest) -> SessionInfo:
        """Go on with the session in a new conversation of the harness asked for."""
        sessions, id = self.sessions, params.id
        harness = sessions.sources.harness(params.harness)
        self.require(sessions.record(id), harness, stop_work=params.stop_work)
        choice = await self.chosen(await full_record(sessions, id), harness)
        await self.settled(id)
        record = await self.begin(params, harness)
        try:
            ended = await self.end_earlier(record)
        except BaseException:
            with anyio.CancelScope(shield=True):
                await self.undo(record)
            raise
        try:
            await self.hand_over(record, ended)
            sessions.ending.discard(id)
            await self.start(record, harness, choice)
        except Exception as error:
            reason = str(error)
            if isinstance(error, RpcError):
                reason = reason_of(error)
            await self.failed(id, reason)
            raise refused(f"{harness.name} did not start: {reason}", id=id) from error
        finally:
            sessions.ending.discard(id)
            sessions.starting.discard(id)
            sessions.changed(id)
        return sessions.info(id)

    async def settled(self, id: str) -> None:
        """Refuse while a waiting message may already be in the agent's input box."""
        chat = await self.sessions.chats.open(id)
        if chat.readonly:
            raise refused("the session's waiting messages could not be read", id=id)
        if chat.kept.checking or any(row.uncertain for row in chat.kept.waiting):
            raise refused(
                "a waiting message may still be in the agent's input box; check it first", id=id
            )

    async def begin(self, params: SwitchRequest, harness: Harness) -> SessionRecord:
        """Keep the switch as `ending`, once the session can still be switched."""
        sessions, id = self.sessions, params.id
        async with sessions.record_lock:
            record = sessions.record(id)
            self.require(record, harness, stop_work=params.stop_work)
            for guard in self.guards:
                if (why := guard(id)) is not None:
                    raise refused(why, id=id)
            earlier = sessions.contributions.of(HARNESSES).get(record.harness)
            switch = Switch(
                id=uuid4().hex,
                harness=harness.id,
                name=harness.name,
                previous=record.harness,
                previous_name=record.harness if earlier is None else earlier.implementation.name,
                state="ending",
                asked=now(),
            )
            changed = record.model_copy(update={"switch": switch, "was_running": False})
            await sessions.keep_records({**sessions.records, id: changed})
            sessions.starting.add(id)
            sessions.ending.add(id)
        sessions.changed(id)
        return changed

    async def undo(self, record: SessionRecord) -> None:
        """The earlier agent did not end: the session is left as it was."""
        sessions, id = self.sessions, record.id
        try:
            await sessions.update(id, switch=None, was_running=record.was_running)
        finally:
            sessions.ending.discard(id)
            sessions.starting.discard(id)
            sessions.changed(id)

    async def end_earlier(self, record: SessionRecord) -> tuple[Live, Place] | None:
        """End the earlier agent and return once its end is confirmed, with where it ran; an
        agent known to have stopped is not asked."""
        sessions, id = self.sessions, record.id
        live = sessions.live.get(id)
        if live is None:
            return None
        available = sessions.sources.available(record)
        if isinstance(available, str):
            raise refused(f"the agent did not end: {available}", id=id)
        harness, place = available
        worker = await session_worker(sessions, place, record)
        await end_agent(record, harness, worker, live.session)
        return live, live.place or worker or place

    async def hand_over(self, record: SessionRecord, ended: tuple[Live, Place] | None) -> None:
        """Read what the ended agent took of the waiting messages, and keep the rest waiting
        for the new agent."""
        sessions, id = self.sessions, record.id
        chat = await sessions.chats.open(id)
        if ended is not None:
            live, place = ended
            session = live.session
            begun = any(chat.kept.input_phase.get(row.id) != "held" for row in chat.kept.waiting)
            try:
                if (
                    begun
                    and isinstance(session, TerminalInputSession)
                    and not await sessions.chats.read_input(id, session, place)
                ):
                    raise HarnessError(UNREAD)
            finally:
                await self.followed(id, live)
        await sessions.chats.store.hand_over(id, chat)

    async def followed(self, id: str, live: Live) -> None:
        """Wait a while for the ended agent's conversation to be followed to its end, then
        stop following it."""
        sessions = self.sessions
        with anyio.move_on_after(END_WAIT):
            while sessions.live.get(id) is live:  # noqa: ASYNC110 - the watch sets no event as it ends
                await anyio.sleep(POLL)
        live.scope.cancel()
        if sessions.live.get(id) is live:
            del sessions.live[id]

    async def start(self, record: SessionRecord, harness: Harness, choice: Choice) -> None:
        """Hand the conversation so far to the place, keep the switch as `starting` with
        the new harness, and launch its agent in a new conversation."""
        sessions, id = self.sessions, record.id
        place = sessions.sources.place(record.place)
        worker = await launch_worker(sessions, place, record)
        chat = await sessions.chats.open(id)
        text = transcript(record.name, chat.timeline())
        folder = await worker.prepare(handover_launch(id), {CONVERSATION: text.encode()})
        switch = record.switch
        if switch is None:
            raise RuntimeError("the switch was not kept")
        file = f"{folder}/{CONVERSATION}"
        words = pointer(harness.name, switch.previous_name, file, record.conversation)
        update = {"state": "starting", "earlier": record.run(), "pointer": words}
        kept = switch.model_copy(update=update)
        updated = await sessions.update(id, **self.new_run(harness, choice), switch=kept)
        sessions.changed(id)
        snapshot = await sessions.kinds.started_with(updated)
        needs = await sessions.sources.needs(choice, harness.id, worker, id)
        notice = took_over(harness.name, switch.previous_name)
        opening = Opening(updated, harness, worker, notice=notice, notice_key=switch.key)
        try:
            await sessions.launch(opening, snapshot, needs)
        except Exception as error:
            raise HarnessError(scrub(str(error), needs)) from error
        await sessions.update(id, switch=None)

    @staticmethod
    def new_run(harness: Harness, choice: Choice) -> dict[str, object]:
        starting = choice.starting
        run = AgentRun(
            harness=harness.id,
            source=choice.source.id,
            model=choice.model,
            resolved_model=choice.resolved,
            answered=None,
            effort=starting.effort,
            asked_effort=starting.effort,
            permission_mode=starting.permission_mode,
            compact=starting.compact,
            conversation=None,
            terminal=None,
            launch=None,
            command_instructions=None,
            context=None,
        )
        return {name: getattr(run, name) for name in AgentRun.model_fields}

    async def failed(self, id: str, reason: str) -> None:
        """Keep the switch as failed with the reason, the earlier run put back, and the
        session as interrupted, resumable in its earlier conversation."""
        sessions = self.sessions
        async with sessions.record_lock:
            record = sessions.record(id)
            switch = record.switch
            if switch is None:
                return
            fields: dict[str, object] = {}
            if switch.earlier is not None:
                fields = {name: getattr(switch.earlier, name) for name in AgentRun.model_fields}
            fields["switch"] = switch.model_copy(
                update={"state": "failed", "reason": reason, "earlier": None, "pointer": None}
            )
            await sessions.keep_records({**sessions.records, id: record.model_copy(update=fields)})
        sessions.stopped.add(id)
        sessions.reasons[id] = (f"{switch.name} did not start: {reason}", now())
        place = sessions.sources.place(record.place)
        try:
            await place.discard(handover_launch(id))
        except PlaceError as error:
            log.warning("the handover of session %s was left in its place: %s", id, error)

    async def recover(self, record: SessionRecord) -> None:
        """After a restart: finish a switch whose new agent was launched, undo one whose new
        agent did not start, then open the session again as any other."""
        switch, sessions = record.switch, self.sessions
        if switch is not None and switch.state == "starting" and record.launch is not None:
            notice = took_over(switch.name, switch.previous_name)
            await sessions.chats.notice(record.id, notice, key=switch.key)
            record = await sessions.update(record.id, switch=None)
        elif switch is not None and switch.state != "failed":
            await self.abandon(record, switch)
            record = sessions.record(record.id)
        await session_recovery.recover(sessions, record)

    async def abandon(self, record: SessionRecord, switch: Switch) -> None:
        """A switch the kernel stopped in: a new agent that may have been started is ended,
        and the switch failed."""
        available = self.sessions.sources.available(record)
        if switch.state == "starting" and not isinstance(available, str):
            harness, place = available
            if harness.capabilities.terminal:
                try:
                    worker = await session_worker(self.sessions, place, record)
                    if worker is not None:
                        await remove_terminal(worker, record.id)
                except PlaceError as error:
                    log.warning("the new agent of session %s may still run: %s", record.id, error)
        await self.failed(record.id, INTERRUPTED.format(switch.name))
        self.sessions.stopped.discard(record.id)
        self.sessions.reasons.pop(record.id, None)


def declare(kernel: Namespace, switches: Switches) -> None:
    @kernel.method("sessions.switchChoices")
    async def choices(params: SwitchQuery) -> SwitchChoices:
        """The harnesses a session's agent can be switched to: its own first, then every
        other one, with the model it would start with or why it cannot start in the
        session's place now, such as not installed or not signed in there."""
        return await switches.choices(params.id)

    @kernel.method("sessions.switch", finish_on_disconnect=True)
    async def switch(params: SwitchRequest) -> SessionInfo:
        """Go on with a session in a new conversation of another harness: the same session,
        with its name, kind, folder, place, notes and place in the list.

        Its agent ends first, once confirmed; one that is working or waits for the person
        only with `stopWork`. The new agent starts with the session's instructions and a
        file of the conversation so far, which they point to, and gets the messages that
        waited, once each and in order. When it does not start, the session keeps its
        earlier agent, interrupted and resumable in its own conversation, and the session's
        `switch` says why. A kernel that stops meanwhile finishes or undoes it when it
        starts again.
        """
        return await switches.switch(params)
