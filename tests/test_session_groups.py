"""The person's order of the sessions and their groups, kept by the kernel: the same on every
page, kept over a restart, with a new session at the end or in the group it was started in,
an ended session in its place and a removed one gone, and plain terminals among them."""

from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data import write_json
from qoqpit.kernel.session_groups import SESSION_GROUPS, SESSION_GROUPS_CHANGED
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.sessions import IN_A_TERMINAL, create, listed, received, refusal, running

pytestmark = pytest.mark.anyio


async def groups(kernel: Kernel, method: str, **params: Any) -> Any:
    return await kernel.call(f"kernel.sessionGroups.{method}", params)


async def made(kernel: Kernel, *names: str, **params: str) -> list[str]:
    return [(await create(kernel, name=name, **params))["id"] for name in names]


def page(kernel: Kernel) -> Connection:
    connection = Connection()
    kernel.events.subscribe(connection, [SESSION_GROUPS_CHANGED], None)
    return connection


async def shape(kernel: Kernel, arranged: dict[str, Any] | None = None) -> list[Any]:
    """The list by the sessions' names: a name, or a group as (name, open, names)."""
    terminals = (await kernel.call("kernel.plainTerminals.list"))["terminals"]
    names = {each["id"]: each["name"] for each in [*await listed(kernel), *terminals]}
    units = (arranged or await groups(kernel, "list"))["units"]
    return [
        (u["group"]["name"], u["group"]["open"], [names[id] for id in u["group"]["sessions"]])
        if u["group"]
        else names[u["session"]]
        for u in units
    ]


async def test_sessions_keep_the_persons_order_and_groups_and_every_page_sees_the_same() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        one, two = page(kernel), page(kernel)
        a, b, c, d = await made(kernel, "A", "B", "C", "D")
        assert await shape(kernel) == ["A", "B", "C", "D"]

        work = await groups(kernel, "create", name="Work", sessions=[c, a], before=b)
        assert (work["name"], work["sessions"]) == ("Work", [c, a])
        await groups(kernel, "place", session=d, before=work["id"])
        await groups(kernel, "place", session=b, group=work["id"], before=a)
        assert await shape(kernel) == ["D", ("Work", True, ["C", "B", "A"])]

        await made(kernel, "E")
        await made(kernel, "F", group=work["id"])
        await groups(kernel, "place", session=d, before=work["id"])
        await groups(kernel, "place", session=b, group=work["id"], before=b)
        await groups(kernel, "move", id=work["id"], before=work["id"])

        arranged = await groups(kernel, "list")
        assert await shape(kernel, arranged) == ["D", ("Work", True, ["C", "B", "A", "F"]), "E"]
        seen = [[event["payload"] for event in received(each)] for each in (one, two)]
        assert seen[0] == seen[1]
        assert len(seen[0]) == 4
        assert seen[0][-1] == arranged
        assert [s["name"] for s in await listed(kernel)] == ["A", "B", "C", "D", "E", "F"]


async def test_a_group_folds_is_renamed_moved_and_dissolved_keeping_its_sessions() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        a, b, c = await made(kernel, "A", "B", "C")
        group = (await groups(kernel, "create", name="Work", sessions=[b], before=b))["id"]
        empty = (await groups(kernel, "create", name="Empty"))["id"]

        folded = await groups(kernel, "change", id=group, open=False)
        renamed = await groups(kernel, "change", id=group, name="Done")
        assert (folded["open"], renamed["name"], renamed["open"]) == (False, "Done", False)
        await groups(kernel, "move", id=group, before=a)
        assert await shape(kernel) == [("Done", False, ["B"]), "A", "C", ("Empty", True, [])]
        await groups(kernel, "move", id=empty, before=c)
        await groups(kernel, "place", session=a, group=empty)
        await groups(kernel, "move", id=group)
        assert await shape(kernel) == [("Empty", True, ["A"]), "C", ("Done", False, ["B"])]

        await groups(kernel, "dissolve", id=empty)
        await groups(kernel, "place", session=b)
        assert await shape(kernel) == ["A", "C", ("Done", False, []), "B"]


async def test_an_ended_session_keeps_its_place_a_removed_one_leaves_and_a_restart_keeps_all(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        a, b, _ = await made(kernel, "A", "B", "C")
        group = (await groups(kernel, "create", name="Zażółć", sessions=[b, a]))["id"]
        await kernel.call("kernel.sessions.end", {"id": a})
        assert await shape(kernel) == ["C", ("Zażółć", True, ["B", "A"])]
        await kernel.call("kernel.sessions.end", {"id": b})
        await kernel.call("kernel.sessions.remove", {"id": b})
        assert await shape(kernel) == ["C", ("Zażółć", True, ["A"])]
        before = await groups(kernel, "list")

    async with running(tmp_path, harness, place) as kernel:
        assert await groups(kernel, "list") == before
        await made(kernel, "D")
        await made(kernel, "E", group=group)
        assert await shape(kernel) == ["C", ("Zażółć", True, ["A", "E"]), "D"]


async def test_a_call_naming_what_is_not_there_is_refused_and_changes_nothing() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        a, b = await made(kernel, "A", "B")
        group = (await groups(kernel, "create", name="Work", sessions=[a]))["id"]
        before = await groups(kernel, "list")
        calls: list[tuple[str, dict[str, Any]]] = [
            ("place", {"session": "gone"}),
            ("place", {"session": b, "group": "gone"}),
            ("place", {"session": b, "before": "gone"}),
            ("place", {"session": b, "before": a}),
            ("place", {"session": b, "group": group, "before": "gone"}),
            ("create", {"name": "New", "sessions": ["gone"]}),
            ("create", {"name": "New", "before": a}),
            ("create", {"name": " "}),
            ("move", {"id": "gone"}),
            ("move", {"id": group, "before": a}),
            ("change", {"id": "gone", "name": "Other"}),
            ("dissolve", {"id": "gone"}),
        ]
        for method, params in calls:
            refused = await refusal(kernel, f"kernel.sessionGroups.{method}", params)
            assert refused.code == INVALID_PARAMS, (method, params)
        start = {"harness": "fake", "place": "fake", "folder": "/work", "group": "gone"}
        refused = await refusal(kernel, "kernel.sessions.create", start)
        assert refused.code == INVALID_PARAMS
        assert await groups(kernel, "list") == before
        assert len(await listed(kernel)) == 2


async def test_a_groups_file_that_cannot_be_read_starts_without_the_unreadable_groups(
    tmp_path: Path,
) -> None:
    harness, place = FakeHarness(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        a, b = await made(kernel, "A", "B")
    write_json(
        tmp_path / SESSION_GROUPS,
        {
            "groups": [{"id": "g1", "name": "Kept", "sessions": [b, "gone"]}, {"id": 3}, "x"],
            "order": ["group:g1", "gone", 7, a, "group:missing"],
        },
    )
    async with running(tmp_path, harness, place) as kernel:
        assert await shape(kernel) == [("Kept", True, ["B"]), "A"]


async def test_plain_terminals_take_places_in_the_order_and_groups_and_leave_when_ended() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        (a,) = await made(kernel, "A")
        work = (await groups(kernel, "create", name="Work"))["id"]
        start = {"place": "fake", "folder": "/w"}
        logs = await kernel.call("kernel.plainTerminals.start", start | {"name": "Logs"})
        (b,) = await made(kernel, "B")
        shell = await kernel.call(
            "kernel.plainTerminals.start", start | {"name": "Shell", "group": work}
        )
        assert await shape(kernel) == ["A", ("Work", True, ["Shell"]), "Logs", "B"]

        await groups(kernel, "place", session=logs["id"], group=work)
        await groups(kernel, "create", name="Pair", sessions=[b, shell["id"]], before=a)
        assert await shape(kernel) == [
            ("Pair", True, ["B", "Shell"]),
            "A",
            ("Work", True, ["Logs"]),
        ]

        await kernel.call("kernel.plainTerminals.end", {"id": logs["id"]})
        assert await shape(kernel) == [("Pair", True, ["B", "Shell"]), "A", ("Work", True, [])]
        error = await refusal(kernel, "kernel.sessionGroups.place", {"session": logs["id"]})
        assert error.code == INVALID_PARAMS
        unknown = start | {"group": "gone"}
        error = await refusal(kernel, "kernel.plainTerminals.start", unknown)
        assert error.code == INVALID_PARAMS
        terminals = (await kernel.call("kernel.plainTerminals.list"))["terminals"]
        assert [each["name"] for each in terminals] == ["Shell"]
