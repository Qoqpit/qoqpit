"""The page command of agents through the public API (`kernel.pages.command`), with pages that
are connections of their own: each operation's move with what the page needs, reaching only
the pages of the agent's own session, those that show it and those it moved last until the
person moved them; the settings the kernel changes itself on every page; renaming the
agent's own session and no other; a move no page took failing with why; and the operations
listed with the values they take."""

from typing import Any, get_args

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.core import SETTINGS_CHANGED, Kernel
from qoqpit.kernel.note_showing import SHOW
from qoqpit.kernel.page_command_records import PageOp
from tests.messages import answering, key, place
from tests.sessions import create, received, running
from tests.test_pages import FakePage, serving

pytestmark = pytest.mark.anyio

PLAN = "<h1>Plan</h1><p>Read the code.</p>"


async def command(kernel: Kernel, me: str, op: str, value: str | None = None, **more: Any) -> Any:
    params = {"key": me, "op": op, **({} if value is None else {"value": value}), **more}
    with anyio.fail_after(5):
        return await kernel.call("kernel.pages.command", params)


async def refusal(kernel: Kernel, me: str, op: str, value: str | None = None, **more: Any) -> str:
    with pytest.raises(RpcError) as raised:
        await command(kernel, me, op, value, **more)
    assert raised.value.code == REFUSED
    reason: str = raised.value.data["reason"]
    return reason


async def test_each_move_reaches_the_pages_of_the_session_with_what_they_need() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        other = (await create(kernel, place="local", name="Build checks"))["id"]
        me = key(local, mine)
        page = FakePage(kernel, lambda move: (True, f"{move['op']} done."))
        elsewhere = FakePage(kernel)
        await page.show(mine)
        await elsewhere.show(other)

        async with serving(page, elsewhere):
            said = [
                await command(kernel, me, "session", "build CHECKS"),
                await command(kernel, me, "view", "terminal"),
                await command(kernel, me, "view", "Chat", session="Build"),
                await command(kernel, me, "settings", "Voice"),
                await command(kernel, me, "text-size", "16"),
                await command(kernel, me, "voice", "Zosia"),
                await command(kernel, me, "voice", "automatic"),
                await command(kernel, me, "terminal"),
            ]

    assert [(m["op"], m["args"]) for m in page.moves] == [
        ("session", {"session": other, "name": "Build checks"}),
        ("view", {"view": "terminal", "session": mine, "name": "Release notes"}),
        ("view", {"view": "chat", "session": other, "name": "Build checks"}),
        ("settings", {"page": "Voice"}),
        ("textSize", {"size": 16}),
        ("voice", {"voice": "Zosia"}),
        ("voice", {"voice": ""}),
        ("terminal", {}),
    ]
    assert {m["session"] for m in page.moves} == {mine}
    assert elsewhere.moves == []
    assert said[0] == {"said": "session done.", "pages": 1, "kept": False}
    assert [done["said"] for done in said[1:]] == [
        f"{op} done." for op in ("view", "view", "settings", "textSize", "voice", "voice")
    ] + ["terminal done."]


async def test_a_page_moved_by_the_agent_follows_it_until_the_person_moves_it() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        other = (await create(kernel, place="local", name="Build checks"))["id"]
        me = key(local, mine)
        page = FakePage(kernel)
        await page.show(mine)

        async with serving(page):
            await command(kernel, me, "session", "Build checks")
            assert kernel.pages.shown[page.connection].follows == mine
            await page.show(other, follows=mine)
            assert (await command(kernel, me, "view", "terminal"))["pages"] == 1

            await page.show(other, follows=None)
            gone = await refusal(kernel, me, "view", "chat")

    assert gone == "No page accepted the move. No page shows Release notes now. Nothing changed."
    assert len(page.moves) == 2


async def test_terminal_goes_to_one_page_and_the_next_only_after_a_refusal() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        busy = FakePage(kernel, lambda _move: (False, "The person is typing here"))
        opening = FakePage(kernel, lambda _move: (True, "Opened Terminal 1."))
        never = FakePage(kernel)
        await busy.show(mine)
        await opening.show("elsewhere", follows=mine)
        await never.show("further", follows=mine)

        async with serving(busy, opening, never):
            done = await command(kernel, me, "terminal")

    assert done == {"said": "Opened Terminal 1.", "pages": 1, "kept": False}
    assert (len(busy.moves), len(opening.moves), never.moves) == (1, 1, [])


async def test_with_no_page_a_move_fails_and_says_nothing_was_done() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        elsewhere = FakePage(kernel)
        await elsewhere.show("another")

        async with serving(elsewhere):
            reasons = [
                await refusal(kernel, me, "terminal"),
                await refusal(kernel, me, "view", "terminal"),
                await refusal(kernel, me, "session", "Release notes"),
                await refusal(kernel, me, "text-size", "16"),
            ]
        listed = (await kernel.call("kernel.plainTerminals.list"))["terminals"]

    nobody = "No page accepted the move. No page shows Release notes now."
    assert reasons == [f"{nobody} Nothing was opened."] + [f"{nobody} Nothing changed."] * 3
    assert elsewhere.moves == []
    assert listed == []


async def test_a_move_every_page_refused_fails_with_their_reasons() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        kernel.pages.wait = 0.2
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        page = FakePage(kernel, lambda _move: (False, "Release notes has no terminal view"))
        await page.show(mine)

        async with serving(page):
            reason = await refusal(kernel, me, "view", "terminal")

    assert reason == (
        "No page accepted the move: Release notes has no terminal view. Nothing changed."
    )


async def test_theme_speed_and_the_voice_switch_change_as_settings_does_without_a_page() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        anywhere = Connection()
        kernel.events.subscribe(anywhere, [SETTINGS_CHANGED], None)
        said = [
            await command(kernel, me, "theme", "Dark"),
            await command(kernel, me, "speed", "1.25"),
            await command(kernel, me, "voice", "off"),
        ]
        values = [
            (await kernel.call("kernel.settings.get", {"key": name}))["value"]
            for name in ("kernel.theme", "kernel.voiceRate", "kernel.voice")
        ]

    assert values == ["dark", 1.25, False]
    changes = [(event["payload"]["key"], event["payload"]["value"]) for event in received(anywhere)]
    assert changes == [
        ("kernel.theme", "dark"),
        ("kernel.voiceRate", 1.25),
        ("kernel.voice", False),
    ]
    assert [done["said"] for done in said] == [
        "The theme is now dark on every page.",
        "Answers are now read at 1.25\N{MULTIPLICATION SIGN} on every page.",
        "The voice is now off on every page.",
    ]
    assert {done["pages"] for done in said} == {0}


async def test_rename_changes_the_agents_own_session_and_no_other() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        other = (await create(kernel, place="local", name="Build checks"))["id"]
        me = key(local, mine)
        done = await command(kernel, me, "rename", "  Release 4.2 notes ")
        aimed = await refusal(kernel, me, "rename", "Taken over", session=other)
        long = await refusal(kernel, me, "rename", "x" * 201)
        listed = (await kernel.call("kernel.sessions.list"))["sessions"]
        names = {session["id"]: session["name"] for session in listed}

    assert done == {
        "said": "This session is now called 'Release 4.2 notes'.",
        "pages": 0,
        "kept": False,
    }
    assert aimed == "only view takes a session besides its value"
    assert long == "a session's name is one line of at most 200 characters"
    assert names == {mine: "Release 4.2 notes", other: "Build checks"}


@pytest.mark.parametrize("op", ["end", "send", "type", "stop", "change"])
async def test_there_is_no_way_to_end_type_into_or_change_a_session(op: str) -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        with pytest.raises(RpcError) as raised:
            await command(kernel, key(local, mine), op, mine)
    assert raised.value.code == INVALID_PARAMS
    assert op not in get_args(PageOp)


async def test_values_the_operations_do_not_take_are_refused_with_what_they_take() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        await create(kernel, place="local", name="Release plan")
        me = key(local, mine)
        reasons = [
            await refusal(kernel, me, "theme", "blue"),
            await refusal(kernel, me, "view", "summary"),
            await refusal(kernel, me, "speed", "3"),
            await refusal(kernel, me, "text-size", "50"),
            await refusal(kernel, me, "session", "Budget"),
            await refusal(kernel, me, "session", "Release"),
            await refusal(kernel, me, "settings"),
            await refusal(kernel, me, "note", "Budget"),
        ]

    assert reasons[:4] == [
        "'blue' is not one of: system, light, dark",
        "'summary' is not one of: chat, terminal, both, note",
        "'3' is not one of: 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2",
        "'50' is not one of: 12, 13, 14, 15, 16, 18, 20",
    ]
    assert reasons[4] == (
        "there is no session named 'Budget'; there are: Release notes, Release plan"
    )
    assert reasons[5].startswith("more than one session is named so: Release notes (")
    assert reasons[6] == "say what to settings: settings <page>"
    assert reasons[7] == "this session holds no note named 'Budget'; it holds: none"


async def test_a_note_is_shown_by_its_title_or_kept_while_no_page_shows_the_session() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        me = key(local, mine)
        await kernel.call(
            "kernel.notes.create", {"title": "Release checklist", "content": PLAN, "key": me}
        )
        kept = await command(kernel, me, "note", "release checklist")
        kernel.pages.kept.clear()
        page = FakePage(kernel, lambda move: (True, f"Opened {move['args']['title']}."))
        await page.show(mine)
        async with serving(page):
            shown = await command(kernel, me, "note", "checklist")

    assert kept == {
        "said": (
            "No page shows Release notes now; 'Release checklist' opens when it is next opened."
        ),
        "pages": 0,
        "kept": True,
    }
    assert shown == {"said": "Opened Release checklist.", "pages": 1, "kept": False}
    assert [(m["op"], m["args"]) for m in page.moves] == [
        (SHOW, {"note": "release-checklist", "title": "Release checklist"})
    ]


async def test_the_operations_are_listed_with_the_values_they_take_now() -> None:
    local = place()
    async with running(None, answering(), local) as kernel:
        mine = (await create(kernel, place="local", name="Release notes"))["id"]
        other = (await create(kernel, place="local", name="Build checks"))["id"]
        me = key(local, mine)
        await kernel.call("kernel.notes.create", {"title": "Plan", "content": PLAN, "key": me})
        await kernel.call(
            "kernel.notes.create", {"title": "Theirs", "content": PLAN, "session": other}
        )
        listed = (await kernel.call("kernel.pages.commands", {"key": me}))["operations"]

    by_name = {operation["name"]: operation for operation in listed}
    assert list(by_name) == list(get_args(PageOp))
    assert by_name["session"]["values"] == ["Release notes", "Build checks"]
    assert by_name["note"]["values"] == ["Plan"]
    assert by_name["view"]["usage"] == "view chat|terminal|both|note [<session>]"
    assert by_name["theme"]["values"] == ["system", "light", "dark"]
    assert by_name["speed"]["values"][:3] == ["0.8", "0.9", "1"]
    assert by_name["voice"]["values"][:3] == ["on", "off", "automatic"]
    assert "Voice" in by_name["settings"]["values"]
    assert by_name["terminal"] == {
        "name": "terminal",
        "usage": "terminal",
        "about": "Open a plain terminal beside this session, in its folder, and show it in "
        "the terminal view.",
        "values": [],
    }


async def test_a_key_that_names_no_session_moves_nothing() -> None:
    async with running(None, answering(), place()) as kernel:
        page = FakePage(kernel)
        await page.show("s1")
        reason = await refusal(kernel, "not-a-key", "view", "chat")
        with pytest.raises(RpcError):
            await kernel.call("kernel.pages.commands", {"key": "not-a-key"})
    assert reason == "the message key names no session"
    assert page.moves == []
