"""Groups of notes through the public API: made, named, folded, moved and dissolved, notes
put into them and taken out, newest change first, the same for every client, and kept
across a restart."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel import notes as note_store
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data import write_json
from qoqpit.kernel.note_groups import GROUPS, NOTE_GROUPS_CHANGED
from tests.sessions import received, refusal

pytestmark = pytest.mark.anyio


async def groups(kernel: Kernel, method: str, **params: Any) -> Any:
    return await kernel.call(f"kernel.noteGroups.{method}", params)


async def notes(kernel: Kernel, *titles: str, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Create a note of each title, a minute apart, the first the oldest."""
    ids = []
    for minute, title in enumerate(titles):
        at = datetime(2026, 12, 8, 9, minute, tzinfo=UTC)
        monkeypatch.setattr(note_store, "now", lambda at=at: at)
        created = await kernel.call(
            "kernel.notes.create", {"title": title, "content": f"<p>{title}</p>"}
        )
        ids.append(created["id"])
    return ids


def page(kernel: Kernel) -> Connection:
    connection = Connection()
    kernel.events.subscribe(connection, [NOTE_GROUPS_CHANGED], None)
    return connection


def shape(arranged: dict[str, Any]) -> list[Any]:
    """The groups as (name, open, notes), then the loose notes."""
    named = [(g["name"], g["open"], g["notes"]) for g in arranged["groups"]]
    return [*named, arranged["loose"]]


async def test_notes_go_into_named_groups_newest_change_first_and_every_page_sees_the_same(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel = Kernel()
    one, two = page(kernel), page(kernel)
    plan, review, log, draft = await notes(
        kernel, "Plan", "Review", "Log", "Draft", monkeypatch=monkeypatch
    )
    assert shape(await groups(kernel, "list")) == [[draft, log, review, plan]]

    work = await groups(kernel, "create", name="Work", notes=[plan, review])
    assert (work["name"], work["open"], work["notes"]) == ("Work", True, [review, plan])
    later = await groups(kernel, "create", name="Later", notes=[log])
    first = await groups(kernel, "create", name="First", before=work["id"])
    await groups(kernel, "place", note=draft, group=later["id"])
    await groups(kernel, "place", note=review, group=later["id"])
    monkeypatch.setattr(note_store, "now", lambda: datetime(2026, 12, 8, 10, tzinfo=UTC))
    await kernel.call("kernel.notes.rename", {"id": plan, "title": "Plan, renamed"})
    await groups(kernel, "place", note=plan, group=later["id"])

    arranged = await groups(kernel, "list")
    assert shape(arranged) == [
        ("First", True, []),
        ("Work", True, []),
        ("Later", True, [plan, draft, log, review]),
        [],
    ]
    seen = [[e["payload"] for e in received(connection)] for connection in (one, two)]
    assert seen[0] == seen[1]
    assert len(seen[0]) == 6
    assert seen[0][-1] == arranged
    assert first["notes"] == []


async def test_a_group_folds_is_renamed_moved_and_dissolved_keeping_its_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel = Kernel()
    plan, review = await notes(kernel, "Plan", "Review", monkeypatch=monkeypatch)
    work = await groups(kernel, "create", name="Work", notes=[plan])
    other = await groups(kernel, "create", name="Other", notes=[review])

    folded = await groups(kernel, "change", id=work["id"], open=False)
    renamed = await groups(kernel, "change", id=work["id"], name="Done")
    assert (folded["open"], renamed["name"], renamed["open"]) == (False, "Done", False)
    await groups(kernel, "move", id=work["id"])
    assert [g["name"] for g in (await groups(kernel, "list"))["groups"]] == ["Other", "Done"]
    await groups(kernel, "move", id=work["id"], before=other["id"])
    await groups(kernel, "move", id=work["id"], before=work["id"])
    assert [g["name"] for g in (await groups(kernel, "list"))["groups"]] == ["Done", "Other"]

    await groups(kernel, "dissolve", id=work["id"])
    assert shape(await groups(kernel, "list")) == [("Other", True, [review]), [plan]]
    await groups(kernel, "place", note=review)
    assert shape(await groups(kernel, "list")) == [("Other", True, []), [review, plan]]


async def test_a_deleted_note_leaves_its_group_and_unknown_names_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel = Kernel()
    plan, review = await notes(kernel, "Plan", "Review", monkeypatch=monkeypatch)
    work = await groups(kernel, "create", name="Work", notes=[plan, review])
    await kernel.call("kernel.notes.delete", {"id": plan})
    assert shape(await groups(kernel, "list")) == [("Work", True, [review]), []]

    for method, params in [
        ("place", {"note": plan, "group": work["id"]}),
        ("place", {"note": review, "group": "nothing"}),
        ("create", {"name": "New", "notes": [plan]}),
        ("create", {"name": "New", "before": "nothing"}),
        ("change", {"id": "nothing", "open": False}),
        ("move", {"id": work["id"], "before": "nothing"}),
        ("dissolve", {"id": "nothing"}),
        ("create", {"name": " "}),
        ("change", {"id": work["id"], "name": "two\nlines"}),
    ]:
        error = await refusal(kernel, f"kernel.noteGroups.{method}", params)
        assert error.code == INVALID_PARAMS, (method, params)
    assert shape(await groups(kernel, "list")) == [("Work", True, [review]), []]


async def test_the_groups_and_their_order_survive_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        plan, review, log = await notes(kernel, "Plan", "Review", "Log", monkeypatch=monkeypatch)
        work = await groups(kernel, "create", name="Work", notes=[plan, log])
        await groups(kernel, "create", name="Zażółć", notes=[review], before=work["id"])
        await groups(kernel, "change", id=work["id"], open=False)
        before = await groups(kernel, "list")
        await kernel.call("kernel.notes.delete", {"id": plan})

    restarted = Kernel(tmp_path)
    async with restarted.running():
        after = await groups(restarted, "list")
        assert shape(after) == [("Zażółć", True, [review]), ("Work", False, [log]), []]
        assert [g["id"] for g in after["groups"]] == [g["id"] for g in before["groups"]]


async def test_a_groups_file_that_cannot_be_read_starts_without_the_unreadable_groups(
    tmp_path: Path,
) -> None:
    write_json(
        tmp_path / GROUPS,
        {"groups": [{"id": "a1", "name": "Kept", "open": False}, {"id": 3}, "nonsense"]},
    )
    kernel = Kernel(tmp_path)
    async with kernel.running():
        assert shape(await groups(kernel, "list")) == [("Kept", False, []), []]
    (tmp_path / GROUPS).write_text("{not json")
    kernel = Kernel(tmp_path)
    async with kernel.running():
        assert shape(await groups(kernel, "list")) == [[]]
    assert (tmp_path / f"{GROUPS}.unreadable").exists()
