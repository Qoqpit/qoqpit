"""The public API of the pages: what a page shows, the moves agents make on it and its
answers (`kernel.pages.*`)."""

from qoqpit.kernel.api.table import NEEDS_WEBSOCKET, Caller, Namespace, RpcError
from qoqpit.kernel.pages import PageAnswer, PageMove, Pages, PageShows


def declare(kernel: Namespace, pages: Pages) -> None:
    kernel.topic(
        "pages.moves",
        PageMove,
        "A move an agent makes on the pages of its own session, sent only to the pages that "
        "belong to that session, on their own connection, and never replayed; each answers "
        "with kernel.pages.answer whether it took it.",
    )

    @kernel.method("pages.show")
    async def show(params: PageShows, caller: Caller) -> None:
        """Say which session this page shows and which session's agent moved it last, the
        one it follows until the person moves it by a click or a key (WebSocket only).

        The page then belongs to those sessions: their agents' moves reach it as events of
        kernel.pages.moves, while its connection is open. A move kept for the session it
        shows, made while no page of it was open, comes to it once.
        """
        if caller.connection is None:
            raise RpcError(NEEDS_WEBSOCKET, "A page says what it shows over the WebSocket")
        pages.show(caller.connection, params)

    @kernel.method("pages.answer")
    async def answer(params: PageAnswer, caller: Caller) -> None:
        """Say whether this page took a move offered to it, and what it did or why not
        (WebSocket only); an answer to a move not offered to this page is ignored."""
        if caller.connection is None:
            raise RpcError(NEEDS_WEBSOCKET, "A page answers a move over the WebSocket")
        pages.answer(caller.connection, params)
