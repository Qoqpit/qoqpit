"""Token use per session, and its cost estimated at list prices.

Each session's replies are kept by their id with their newest figures, in
`usage/<session>.json` of the data directory, so that a reply a harness reports again,
also after a kernel restart, replaces its figures and is never added twice. The cost is
worked out on every reading from the current prices; a model without a price has no cost,
never a cost of zero.
"""

import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from functools import partial
from pathlib import Path

import anyio
import anyio.to_thread
from anyio.abc import TaskGroup
from pydantic import Field, ValidationError

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import DataWriter, KeptFiles, keep_unreadable, read_json, stored_fields
from qoqpit.kernel.harness_context import Context, ContextSession
from qoqpit.kernel.harnesses import AgentState, BackgroundUsage, HarnessSession, Usage
from qoqpit.kernel.prices import KINDS, Prices, PriceSource, Rates
from qoqpit.kernel.session_records import Live, now
from qoqpit.kernel.sessions import Sessions

log = logging.getLogger(__name__)

USAGE_DIR = "usage"
CHANGED = "kernel.usage.changed"
INTERVAL = 1.0
"""Seconds between readings of a working agent's usage, and between two events of one
session."""
LAST_READING = 10
"""Seconds the last reading of a closing session may take."""


class Reply(ApiModel):
    """What is kept of one reply."""

    model: str
    fresh_input: int
    cache_write: int
    cache_read: int
    output: int
    at: datetime
    """When it was written, or when the kernel first saw it if the harness does not say."""
    cache_write_1h: int = Field(
        default=0, alias="cacheWrite1h", exclude_if=lambda count: count == 0
    )
    is_subagent: bool = Field(default=False, exclude_if=lambda value: not value)


class Tokens(ApiModel):
    fresh_input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0
    input: int = 0
    """The input as people see it: fresh input, cache writes and cache reads."""
    cache_write_1h: int = Field(
        default=0,
        alias="cacheWrite1h",
        exclude_if=lambda count: count == 0,
        description="The tokens in cacheWrite known to have a one-hour lifetime.",
    )


class PriceInfo(ApiModel):
    rates: Rates
    source: str
    """Where the price comes from: the person's settings or the shipped table, with its
    date and source."""


class ModelUsage(ApiModel):
    model: str
    """As named in the replies."""
    replies: int
    tokens: Tokens
    price: PriceInfo | None = Field(
        description="The list price per million tokens; null when the model has no price."
    )
    cost: float | None = Field(
        description="An estimate at list prices, in US dollars: the tokens of each kind times "
        "the model's list price for that kind. Null when the model has no price, which is not "
        "a cost of zero."
    )


class SessionUsage(ApiModel):
    """A session's token use, by kind and by model, and its estimated cost."""

    session: str
    tokens: Tokens
    """Every model's tokens together."""
    models: list[ModelUsage]
    """The models that wrote the replies, the most used first."""
    cost: float = Field(
        description="An estimate at list prices, in US dollars, of the priced models' tokens "
        "only; `unpriced` names the models it leaves out. Not a provider's own spending "
        "figure, and never to be added to one."
    )
    unpriced: list[str] = Field(
        description="The models with replies but no price, whose tokens the cost leaves out."
    )
    last_reply: datetime | None
    """When the newest reply was written."""


class Spent(ApiModel):
    """What the sessions' replies of a period cost, an estimate at list prices."""

    cost: float
    tokens: int
    """Their input and output tokens together."""
    sessions: int
    """The sessions with replies in the period."""
    unpriced: list[str]
    """The models with replies but no price, whose tokens the cost leaves out."""


def tokens(replies: list[Reply]) -> Tokens:
    counts = {kind: sum(getattr(reply, kind) for reply in replies) for kind in KINDS}
    return Tokens(
        **counts,
        input=counts["fresh_input"] + counts["cache_write"] + counts["cache_read"],
        cache_write_1h=sum(reply.cache_write_1h for reply in replies),
    )


class UsageBook:
    """Every session's replies, kept in the data directory, or only in memory without one.

    While it runs, it reads the usage of each session the kernel follows when the session
    is opened, on each change of its state and every `interval` while its agent works.
    It also reads background usage while the agent is idle and reads once more as the
    session closes. The readings of one session are taken one at a time,
    in order, and none is kept once the session is removed.
    """

    def __init__(  # noqa: PLR0913 - the per-kernel store's collaborators
        self,
        data: Path | None,
        prices: Prices,
        publish: Callable[[str, ApiModel], object],
        source_prices: Callable[[str], PriceSource | None] = lambda _id: None,
        answered: Callable[[str, str, str | None], Awaitable[None]] | None = None,
        *,
        writer: DataWriter | None = None,
        measured: Callable[[str, Context], Awaitable[None]] | None = None,
    ) -> None:
        self.data = data
        self.writer = writer or DataWriter()
        self.prices = prices
        self.source_prices = source_prices
        """The prices of a session's model source, by the session's id."""
        self.answered = answered
        """Told the session's id and the model and effort of its newest reply after each
        reading that found a new or changed reply."""
        self.measured = measured
        """Told the session's id and how full its conversation is, as its harness reads it,
        after each reading of a harness that reads it."""
        self.publish = publish
        self.copied: Callable[[str], datetime | None] = lambda _id: None
        """When a side chat began, by its id: the replies its copy of the conversation
        holds from before were counted for its session, and are not counted again."""
        self.interval = INTERVAL
        self.replies: dict[str, dict[str, Reply]] = {}
        self._seen: dict[str, tuple[AgentState, float]] = {}
        self._reading: set[str] = set()
        self._locks: dict[str, anyio.Lock] = {}
        self._gone: set[str] = set()
        self._published: dict[str, float] = {}
        self._due: set[str] = set()
        self._tasks: TaskGroup | None = None

    async def load(self) -> None:
        """Read the kept replies; done before the sessions are opened again."""
        if self.data is not None:
            self.replies = await anyio.to_thread.run_sync(load, self.data / USAGE_DIR)

    @asynccontextmanager
    async def running(self, sessions: Sessions) -> AsyncIterator[None]:
        """Count the usage of the sessions that `sessions` follows, and send the events
        that wait for their turn, while the context lasts."""
        async with anyio.create_task_group() as tasks:
            self._tasks = tasks
            tasks.start_soon(self._count, sessions, tasks)
            try:
                yield
            finally:
                self._tasks = None
                tasks.cancel_scope.cancel()

    async def _count(self, sessions: Sessions, tasks: TaskGroup) -> None:
        while True:
            self._look(sessions.live, tasks)
            await anyio.sleep(self.interval)

    def _look(self, live: Mapping[str, Live], tasks: TaskGroup) -> None:
        """Read new sessions, changes of state and ongoing work, including in the background."""
        at = time.monotonic()
        for id in self._seen.keys() - live.keys():
            del self._seen[id]
        for id, session in live.items():
            state, harness = session.state, session.session
            previous, read_at = self._seen.get(id, (None, -math.inf))
            fresh = (
                previous != state
                or state.activity == "working"
                or (
                    isinstance(harness, BackgroundUsage)
                    and at - read_at >= harness.background_usage_interval
                )
            )
            if fresh and id not in self._reading:
                self._seen[id] = (state, at)
                self._reading.add(id)
                tasks.start_soon(self._take, id, harness)

    def again(self, id: str) -> None:
        """Read the session again at the next look, as something it reports has changed."""
        self._seen.pop(id, None)

    @asynccontextmanager
    async def counting(self, id: str, session: HarnessSession) -> AsyncIterator[None]:
        """Read the session's usage once more when the context ends, before its harness
        closes it, so that the replies of an agent that ended between two readings count."""
        try:
            yield
        finally:
            with anyio.CancelScope(shield=True), anyio.move_on_after(LAST_READING):
                await self._take(id, session)

    async def _take(self, id: str, session: HarnessSession) -> None:
        try:
            async with self._locks.setdefault(id, anyio.Lock()):
                if id not in self._gone:
                    await self._read(id, await session.usage())
                if self.measured is not None and isinstance(session, ContextSession):
                    context = await session.context()
                    if context is not None and id not in self._gone:
                        await self.measured(id, context)
        except Exception as error:  # noqa: BLE001 - a failed reading is tried again at the next look
            log.warning("the usage of session %s could not be read: %s", id, error)
            self._seen.pop(id, None)
        finally:
            self._reading.discard(id)

    async def _read(self, id: str, usages: list[Usage]) -> None:
        if id in self._gone:
            return
        kept = self.replies.get(id, {})
        replies = dict(kept)
        copied = self.copied(id)
        for usage in usages:
            if copied is not None and usage.at is not None and usage.at < copied:
                continue
            known = kept.get(usage.reply)
            at = usage.at or (known.at if known is not None else now())
            fields = {
                "model": usage.model,
                "at": at,
                "cache_write_1h": usage.cache_write_1h,
                "is_subagent": usage.is_subagent,
                **{kind: getattr(usage, kind) for kind in KINDS},
            }
            replies[usage.reply] = (
                Reply.model_validate(fields) if known is None else known.model_copy(update=fields)
            )
        if replies == kept:
            return

        def accept(_: None) -> None:
            self.replies[id] = replies

        if self.data is None:
            accept(None)
        else:
            await self.writer.commit(
                partial(save, self.data / USAGE_DIR, id, replies), accept=accept
            )
        self.announce(id)
        if self.answered is not None:
            main = next((usage for usage in reversed(usages) if not usage.is_subagent), None)
            if main is not None:
                await self.answered(id, main.model, main.effort)

    def announce(self, id: str) -> None:
        """Publish the session's usage now, or once `interval` has passed since its last
        event."""
        if id in self._due:
            return
        wait = self._published.get(id, -math.inf) + self.interval - time.monotonic()
        if wait <= 0 or self._tasks is None:
            self._publish(id)
            return
        self._due.add(id)
        self._tasks.start_soon(self._publish_later, id, wait)

    def announce_all(self) -> None:
        """Publish the usage of every session with replies, as when prices change."""
        for id in list(self.replies):
            self.announce(id)

    async def _publish_later(self, id: str, wait: float) -> None:
        await anyio.sleep(wait)
        self._due.discard(id)
        if id in self.replies and id not in self._gone:
            self._publish(id)

    def _publish(self, id: str) -> None:
        usage = self.usage(id)
        self._published[id] = time.monotonic()
        self.publish(CHANGED, usage)

    def usage(self, id: str) -> SessionUsage:
        replies = list(self.replies.get(id, {}).values())
        by_model: dict[str, list[Reply]] = {}
        for reply in replies:
            by_model.setdefault(reply.model, []).append(reply)
        source = self.source_prices(id)
        models = [self._model(model, kept, source) for model, kept in by_model.items()]
        models.sort(key=lambda usage: (-usage.tokens.input - usage.tokens.output, usage.model))
        return SessionUsage(
            session=id,
            tokens=tokens(replies),
            models=models,
            cost=sum(usage.cost for usage in models if usage.cost is not None),
            unpriced=sorted(usage.model for usage in models if usage.cost is None),
            last_reply=max((reply.at for reply in replies), default=None),
        )

    def spent(self, since: datetime | None) -> Spent:
        """What every session's replies written since `since`, or all of them, cost: an
        estimate at list prices, with their tokens and the models without a price."""
        cost, tokens_used, sessions, unpriced = 0.0, 0, 0, set()
        for id, kept in self.replies.items():
            by_model: dict[str, list[Reply]] = {}
            for reply in kept.values():
                if since is None or reply.at >= since:
                    by_model.setdefault(reply.model, []).append(reply)
            sessions += bool(by_model)
            for model, replies in by_model.items():
                usage = self._model(model, replies, self.source_prices(id))
                tokens_used += usage.tokens.input + usage.tokens.output
                if usage.cost is None:
                    unpriced.add(model)
                else:
                    cost += usage.cost
        return Spent(cost=cost, tokens=tokens_used, sessions=sessions, unpriced=sorted(unpriced))

    def _model(self, model: str, replies: list[Reply], source: PriceSource | None) -> ModelUsage:
        counted, price = tokens(replies), self.prices.price(model, source)
        counts = {kind: getattr(counted, kind) for kind in KINDS}
        counts["cache_write_1h"] = counted.cache_write_1h
        return ModelUsage(
            model=model,
            replies=len(replies),
            tokens=counted,
            price=None if price is None else PriceInfo(rates=price.rates, source=price.source),
            cost=None if price is None else price.cost(counts),
        )

    async def forget(self, id: str) -> None:
        """Drop a removed session's replies, after a reading under way, and take no more."""
        self._gone.add(id)

        def accept(_: None) -> None:
            self.replies.pop(id, None)
            self._published.pop(id, None)

        async with self._locks.setdefault(id, anyio.Lock()):
            if self.data is None:
                accept(None)
            else:
                path = self.data / USAGE_DIR / f"{id}.json"
                await self.writer.commit(lambda files: files.remove(path), accept=accept)
        self._locks.pop(id, None)


def load(folder: Path) -> dict[str, dict[str, Reply]]:
    """The readable replies kept in `folder`, by session."""
    kept = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        entries = read_json(path).get("replies", {})
        if not isinstance(entries, dict):
            log.warning("the usage in %s/%s is unreadable", USAGE_DIR, path.name)
            continue
        replies = {}
        for id, entry in entries.items():
            if (reply := _read_reply(entry)) is None:
                log.warning(
                    "the usage in %s/%s is unreadable for reply %r", USAGE_DIR, path.name, id
                )
            else:
                replies[id] = reply
        if replies:
            kept[path.stem] = replies
    return kept


def _read_reply(entry: object) -> Reply | None:
    try:
        return Reply.model_validate(entry, extra="allow")
    except ValidationError:
        return None


def save(folder: Path, id: str, replies: dict[str, Reply], files: KeptFiles) -> None:
    path = folder / f"{id}.json"
    content = read_json(path)
    entries = content.get("replies", {})
    if not isinstance(entries, dict):
        keep_unreadable(path, move=False)
        entries = {}
    elif any(_read_reply(entries[key]) is None for key in replies.keys() & entries.keys()):
        keep_unreadable(path, move=False)
    updated = {key: stored_fields(reply) for key, reply in replies.items()}
    files.json(path, {**content, "replies": {**entries, **updated}})
