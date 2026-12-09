"""An agent opens a note its session holds on the pages of its session and points at a part
of it, through the public API, with pages that are connections of their own: the note found
by its id, title or words of its title among the session's own, refused for one the session
does not hold, the page's move with what it needs, kept while no page shows the session,
and a point or clear refused with no page."""

from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.note_showing import CLEAR, POINT, SHOW
from tests.messages import answering, key, place
from tests.sessions import create, running
from tests.test_pages import FakePage, serving

pytestmark = pytest.mark.anyio

PLAN = "<h1>Plan</h1><h2>Export</h2><p>The table fits on one page.</p>"


async def refused(kernel: Kernel, method: str, **params: Any) -> str:
    with pytest.raises(RpcError) as raised:
        await kernel.call(method, params)
    assert raised.value.code == REFUSED
    reason: str = raised.value.data["reason"]
    return reason


async def test_a_note_the_session_holds_opens_on_its_page_by_id_title_or_words() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        other = (await create(kernel, place="local", name="Build checks"))["id"]
        me = key(local, mine)
        for title, session in (("Release checklist", mine), ("Old plan", mine), ("Theirs", other)):
            await kernel.call(
                "kernel.notes.create", {"title": title, "content": PLAN, "session": session}
            )
        page = FakePage(kernel, lambda move: (True, f"Opened {move['args']['title']}."))
        await page.show(mine)

        async with serving(page):
            with anyio.fail_after(5):
                by_title = await kernel.call(
                    "kernel.notes.open", {"key": me, "note": "release CHECKLIST"}
                )
                by_id = await kernel.call("kernel.notes.open", {"key": me, "note": "old-plan"})
                by_words = await kernel.call("kernel.notes.open", {"key": me, "note": "checkl"})
            ambiguous = await refused(kernel, "kernel.notes.open", key=me, note="l")
            theirs = await refused(kernel, "kernel.notes.open", key=me, note="Theirs")
            unknown = await refused(kernel, "kernel.notes.open", key=me, note="Budget")

        assert by_title == {
            "id": "release-checklist",
            "title": "Release checklist",
            "pages": 1,
            "kept": False,
            "said": "'Release checklist' is open beside the chat on 1 page",
        }
        assert (by_id["id"], by_words["id"]) == ("old-plan", "release-checklist")
        assert [(m["op"], m["args"]) for m in page.moves] == [
            (SHOW, {"note": "release-checklist", "title": "Release checklist"}),
            (SHOW, {"note": "old-plan", "title": "Old plan"}),
            (SHOW, {"note": "release-checklist", "title": "Release checklist"}),
        ]
        assert ambiguous == (
            "more than one note this session holds is named so: "
            "release-checklist (Release checklist), old-plan (Old plan)"
        )
        assert theirs == "this session does not hold the note 'Theirs'"
        assert unknown == (
            "this session holds no note named 'Budget'; it holds: 'Release checklist', 'Old plan'"
        )


async def test_with_no_page_of_the_session_a_note_is_kept_and_a_point_is_refused() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        await kernel.call("kernel.notes.create", {"title": "Plan", "content": PLAN, "key": me})
        elsewhere = FakePage(kernel)
        await elsewhere.show("another")

        kept = await kernel.call("kernel.notes.open", {"key": me, "note": "Plan"})
        point = await refused(kernel, "kernel.notes.point", key=me, part="Export")
        clear = await refused(kernel, "kernel.notes.clearPoint", key=me)

        assert (kept["pages"], kept["kept"]) == (0, True)
        assert kept["said"] == "no page shows this session now; 'Plan' opens when it is next opened"
        assert point == clear == "no page took it: no open page shows this session"
        assert elsewhere.moves == []
        assert kernel.pages.kept[mine].args == {"note": "plan", "title": "Plan"}


async def test_a_point_names_the_part_and_the_note_and_a_clear_takes_the_frame_away() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        await kernel.call("kernel.notes.create", {"title": "Plan", "content": PLAN, "key": me})
        await kernel.call("kernel.notes.create", {"title": "Theirs", "content": PLAN})
        page = FakePage(kernel, lambda move: (True, f"{move['op']} done."))
        await page.show(mine)

        async with serving(page):
            with anyio.fail_after(5):
                pointed = await kernel.call(
                    "kernel.notes.point", {"key": me, "part": "  Export ", "note": "plan"}
                )
                anywhere = await kernel.call("kernel.notes.point", {"key": me, "part": "#top"})
                cleared = await kernel.call("kernel.notes.clearPoint", {"key": me})
            theirs = await refused(kernel, "kernel.notes.point", key=me, part="x", note="Theirs")
            with pytest.raises(RpcError):
                await kernel.call("kernel.notes.point", {"key": me, "part": "x" * 301})

        assert (pointed, cleared) == (
            {"pages": 1, "said": "notePoint done."},
            {"pages": 1, "said": "noteClear done."},
        )
        assert anywhere["pages"] == 1
        assert [(m["op"], m["args"]) for m in page.moves] == [
            (POINT, {"part": "Export", "note": "plan"}),
            (POINT, {"part": "#top", "note": None}),
            (CLEAR, {}),
        ]
        assert theirs == "this session does not hold the note 'Theirs'"


async def test_a_key_that_names_no_session_moves_nothing() -> None:
    async with running(None, answering(), place()) as kernel:
        reason = await refused(kernel, "kernel.notes.open", key="not-a-key", note="Plan")
    assert reason == "the message key names no session"
