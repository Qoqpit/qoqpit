"""The moves agents make on the pages of their own session, through the public API, with
pages that are connections of their own: which pages belong to a session (those that show
it, and those its agent moved last until the person moved them), a move sent to those alone
and never replayed, each page's answer, no page, every page refusing or silent, one page at
a time, and a move kept while no page of the session is open, handed once to the next."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.rpc import answer_request
from qoqpit.kernel.api.table import NEEDS_WEBSOCKET, REFUSED, Caller, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.pages import MOVES, Moved
from tests.sessions import received

pytestmark = pytest.mark.anyio

Answer = Callable[[dict[str, Any]], tuple[bool, str] | None]


def taking(said: str = "Done.") -> Answer:
    return lambda _move: (True, said)


class FakePage:
    """A page on a connection of its own: it says what it shows and answers each move it is
    offered as `answer` says, or not at all for None."""

    def __init__(self, kernel: Kernel, answer: Answer | None = None) -> None:
        self.kernel = kernel
        self.answer = answer or taking()
        self.connection = Connection()
        self.moves: list[dict[str, Any]] = []
        kernel.events.subscribe(self.connection, [MOVES], None)

    async def call(self, method: str, **params: Any) -> Any:
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        response = await answer_request(self.kernel.table, request, Caller(self.connection))
        assert response is not None
        assert "result" in response, response
        return response["result"]

    async def show(self, session: str | None, follows: str | None = None) -> None:
        await self.call("kernel.pages.show", session=session, follows=follows)

    async def serve(self) -> None:
        while True:
            self.connection.queue.put_nowait(await self.connection.queue.get())
            for event in received(self.connection):
                move = event["payload"]
                self.moves.append(move)
                answer = self.answer(move)
                if answer is not None:
                    taken, said = answer
                    await self.call("kernel.pages.answer", move=move["id"], taken=taken, said=said)


async def until(done: Callable[[], object]) -> None:
    with anyio.fail_after(5):
        while True:
            if done():
                return
            await anyio.sleep(0.01)


@asynccontextmanager
async def serving(*pages: FakePage) -> AsyncIterator[None]:
    async with anyio.create_task_group() as tasks:
        for page in pages:
            tasks.start_soon(page.serve)
        yield
        tasks.cancel_scope.cancel()


async def move(kernel: Kernel, session: str, **options: Any) -> Moved:
    with anyio.fail_after(5):
        return await kernel.pages.move(session, "note", {"note": "plan"}, **options)


async def refusal(kernel: Kernel, session: str, **options: Any) -> str:
    with pytest.raises(RpcError) as raised:
        await move(kernel, session, **options)
    assert raised.value.code == REFUSED
    reason: str = raised.value.data["reason"]
    return reason


async def test_a_move_reaches_only_the_pages_of_its_session_and_is_never_replayed() -> None:
    kernel = Kernel()
    mine, other, nothing = FakePage(kernel), FakePage(kernel), FakePage(kernel)
    await mine.show("s1")
    await other.show("s2")
    await nothing.show(None)

    async with serving(mine, other, nothing):
        moved = await move(kernel, "s1")

    assert moved == Moved(pages=1, said=["Done."])
    assert [(m["session"], m["op"], m["args"], m["kept"]) for m in mine.moves] == [
        ("s1", "note", {"note": "plan"}, False)
    ]
    assert other.moves == nothing.moves == []
    assert all(event.topic != MOVES for event in kernel.events.history)
    late = Connection()
    kernel.events.subscribe(late, [MOVES], 0)
    assert received(late) == []


async def test_a_page_follows_the_session_whose_move_it_took_until_the_person_moves_it() -> None:
    kernel = Kernel()
    page = FakePage(kernel)
    await page.show("s1")
    async with serving(page):
        await move(kernel, "s1")
        await page.show("s2", follows="s1")
        assert (await move(kernel, "s1")).pages == 1

        await page.show("s2", follows=None)
        assert await refusal(kernel, "s1") == "no page took it: no open page shows this session"

        await move(kernel, "s2")
    assert kernel.pages.belonging("s2") == [page.connection]
    assert kernel.pages.shown[page.connection].follows == "s2"


async def test_without_a_page_a_move_is_refused_unless_it_is_kept_for_the_next_page() -> None:
    kernel = Kernel()
    gone = FakePage(kernel)
    await gone.show("s1")
    gone.connection.close("closed")

    assert await refusal(kernel, "s1") == "no page took it: no open page shows this session"
    assert await move(kernel, "s1", keep=True) == Moved(pages=0, kept=True)
    assert await move(kernel, "s1", keep=True) == Moved(pages=0, kept=True)

    elsewhere, first, second = FakePage(kernel), FakePage(kernel), FakePage(kernel)
    async with serving(elsewhere, first, second):
        await elsewhere.show("s2", follows="s1")
        await first.show("s1")
        await until(lambda: not kernel.pages.kept)
        await second.show("s1")
        await anyio.sleep(0.05)

    assert elsewhere.moves == second.moves == []
    assert [(m["op"], m["kept"]) for m in first.moves] == [("note", True)]
    assert kernel.pages.offers == {}


async def test_a_kept_move_waits_for_another_page_when_the_one_offered_it_closes() -> None:
    kernel = Kernel()
    await move(kernel, "s1", keep=True)
    silent, next_page = FakePage(kernel, lambda _move: None), FakePage(kernel)
    async with serving(silent, next_page):
        await silent.show("s1")
        await until(lambda: silent.moves)
        silent.connection.close("closed")
        await next_page.show("s1")
        await until(lambda: not kernel.pages.kept)

    assert [m["kept"] for m in next_page.moves] == [True]


async def test_a_move_every_page_refuses_or_leaves_unanswered_is_refused_with_why() -> None:
    kernel = Kernel()
    kernel.pages.wait = 0.2
    busy = FakePage(kernel, lambda _move: (False, "The person is editing the note."))
    other = FakePage(kernel, lambda _move: (False, "This page shows another note"))
    silent = FakePage(kernel, lambda _move: None)
    for page in (busy, other):
        await page.show("s1")
    async with serving(busy, other, silent):
        assert await refusal(kernel, "s1") == (
            "no page took it: The person is editing the note; This page shows another note"
        )
        await silent.show("s1")
        assert await refusal(kernel, "s1") == (
            "no page took it: The person is editing the note; This page shows another note; "
            "a page did not say within 0.2 seconds whether it took it"
        )
    assert kernel.pages.offers == {}


async def test_one_page_at_a_time_asks_the_next_only_after_a_refusal() -> None:
    kernel = Kernel()
    refusing = FakePage(kernel, lambda _move: (False, "No room here"))
    taking_page, never = FakePage(kernel, taking("Opened.")), FakePage(kernel)
    await refusing.show("s1")
    await taking_page.show("s2", follows="s1")
    await never.show("s3", follows="s1")

    async with serving(refusing, taking_page, never):
        moved = await move(kernel, "s1", one=True)

    assert moved == Moved(pages=1, said=["Opened."])
    assert (len(refusing.moves), len(taking_page.moves), never.moves) == (1, 1, [])


async def test_only_the_page_offered_a_move_answers_it_and_only_over_the_websocket() -> None:
    kernel = Kernel()
    kernel.pages.wait = 0.2
    page, stranger = FakePage(kernel, lambda _move: None), FakePage(kernel)
    await page.show("s1")

    async def answer_for_it() -> None:
        await until(lambda: page.moves)
        await stranger.call("kernel.pages.answer", move=page.moves[0]["id"], taken=True)

    async with serving(page), anyio.create_task_group() as tasks:
        tasks.start_soon(answer_for_it)
        reason = await refusal(kernel, "s1")
    assert reason.endswith("a page did not say within 0.2 seconds whether it took it")
    for method in ("kernel.pages.show", "kernel.pages.answer"):
        with pytest.raises(RpcError) as raised:
            await kernel.call(method, {"move": "x", "taken": True})
        assert raised.value.code == NEEDS_WEBSOCKET
