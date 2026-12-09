"""The pages open on the kernel and the moves agents make on the pages of their own session.

A page tells the kernel which session it shows and which session's agent moved it last, the
one it follows until the person navigates on it by a click or a key. Those pages belong to
the session: an agent's move (`move`) reaches them, and only them, as an event of
`kernel.pages.moves` on their own connection, never kept for another; each page says whether
it took the move (`kernel.pages.answer`), and nothing is reported as done that no page took.
A move that may wait (`keep`) is kept for the session while no page of it is open, one per
session, and handed once to the first page that shows the session next.
"""

import secrets
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import anyio
from pydantic import Field, JsonValue

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.session_records import refused

if TYPE_CHECKING:
    from qoqpit.kernel.api.events import Connection, EventHub

MOVES = "kernel.pages.moves"
WAIT = 10.0
"""Seconds a page has to say whether it took a move."""
SAID = 300
"""Characters of what a page says of a move, at most."""
NO_PAGE = "no open page shows this session"


class PageShows(ApiModel):
    session: str | None = None
    """The session the page shows; None for none."""
    follows: str | None = None
    """The session whose agent moved the page last, until the person moved it by a click or
    a key since; None for none."""


class PageMove(ApiModel):
    id: str
    session: str
    """The session whose agent makes the move."""
    op: str
    """What the page is to do, such as `note`; the page refuses one it does not know."""
    args: dict[str, JsonValue] = Field(default_factory=dict)
    kept: bool = False
    """The move was kept for the session while no page of it was open."""


class PageAnswer(ApiModel):
    move: str
    """The id of the move."""
    taken: bool
    said: str = Field(default="", max_length=SAID)
    """What the page did, or why it did not take the move."""


class Moved(ApiModel):
    pages: int
    """How many pages took the move; 0 when it was kept."""
    kept: bool = False
    """No page of the session was open, so the move waits for the session to be opened."""
    said: list[str] = Field(default_factory=list)
    """What each page that took it said."""


@dataclass
class _Offer:
    connection: "Connection"
    move: PageMove
    answered: anyio.Event = field(default_factory=anyio.Event)
    answer: PageAnswer | None = None


@dataclass
class Pages:
    events: "EventHub"
    shown: dict["Connection", PageShows] = field(default_factory=dict)
    kept: dict[str, PageMove] = field(default_factory=dict)
    """The move kept for each session, while no page of it is open."""
    offers: dict[tuple[str, "Connection"], _Offer] = field(default_factory=dict)
    """The moves offered and not yet answered, by the move's id and the page."""
    wait: float = WAIT

    def _open(self) -> dict["Connection", PageShows]:
        """The pages still open; a kept move offered to a page gone goes to the next."""
        for connection in [c for c in self.shown if c.closed.is_set()]:
            del self.shown[connection]
        for key in [key for key, offer in self.offers.items() if offer.connection.closed.is_set()]:
            if self.offers[key].move.kept:
                del self.offers[key]
        return self.shown

    def show(self, connection: "Connection", shows: PageShows) -> None:
        """Keep what the page shows; a move kept for the session it shows now goes to it."""
        self._open()[connection] = shows
        kept = None if shows.session is None else self.kept.get(shows.session)
        if kept is not None and not any(move == kept.id for move, _ in self.offers):
            self._offer(connection, kept)

    def belonging(self, session: str) -> list["Connection"]:
        """The open pages of the session: those that show it first, then those it moved
        last and that the person has not moved since."""
        found = [(c, s) for c, s in self._open().items() if session in (s.session, s.follows)]
        return [c for c, s in sorted(found, key=lambda pair: pair[1].session != session)]

    def answer(self, connection: "Connection", answer: PageAnswer) -> None:
        """Take a page's answer to a move offered to it; any other is ignored."""
        offer = self.offers.get((answer.move, connection))
        if offer is None or offer.answer is not None:
            return
        offer.answer = answer
        offer.answered.set()
        session = offer.move.session
        if answer.taken and connection in self.shown:
            self.shown[connection] = self.shown[connection].model_copy(update={"follows": session})
        if offer.move.kept:
            del self.offers[answer.move, connection]
            if self.kept.get(session) == offer.move:
                del self.kept[session]

    def _offer(self, connection: "Connection", move: PageMove) -> _Offer:
        offer = _Offer(connection, move)
        self.offers[move.id, connection] = offer
        self.events.publish(MOVES, move, to={connection})
        return offer

    async def move(
        self,
        session: str,
        op: str,
        args: Mapping[str, JsonValue],
        *,
        keep: bool = False,
        one: bool = False,
    ) -> Moved:
        """Offer the move to the pages of the session and say how many took it. With `one`,
        to one page at a time, the next only after a refusal, so that at most one carries
        it out. Without a page of the session, a move to `keep` waits for one; any other,
        and one that every page refused, is refused with the pages' reasons."""
        move = PageMove(id=secrets.token_hex(8), session=session, op=op, args=dict(args))
        pages = self.belonging(session)
        if not pages:
            if not keep:
                raise refused(f"no page took it: {NO_PAGE}", session=session)
            self.kept[session] = move.model_copy(update={"kept": True})
            return Moved(pages=0, kept=True)
        answers = await self._answers(move, pages, one=one)
        taken = [a.said for a in answers if a is not None and a.taken]
        if taken:
            if (kept := self.kept.get(session)) is not None and kept.op == op:
                del self.kept[session]
            return Moved(pages=len(taken), said=taken)
        reasons = [a.said.rstrip(".") or "it said not why" for a in answers if a is not None]
        if len(reasons) < len(answers):
            reasons.append(f"a page did not say within {self.wait:g} seconds whether it took it")
        raise refused("no page took it: " + "; ".join(dict.fromkeys(reasons)), session=session)

    async def _answers(
        self, move: PageMove, pages: Collection["Connection"], *, one: bool
    ) -> list[PageAnswer | None]:
        try:
            if not one:
                return await self._wait([self._offer(connection, move) for connection in pages])
            answers: list[PageAnswer | None] = []
            for connection in pages:
                answers += await self._wait([self._offer(connection, move)])
                if answers[-1] is None or answers[-1].taken:
                    break
            return answers
        finally:
            for key in [key for key in self.offers if key[0] == move.id]:
                del self.offers[key]

    async def _wait(self, offers: list[_Offer]) -> list[PageAnswer | None]:
        """The answers of the pages offered a move, None for one silent within the wait."""
        with anyio.move_on_after(self.wait):
            for offer in offers:
                await offer.answered.wait()
        return [offer.answer for offer in offers]
