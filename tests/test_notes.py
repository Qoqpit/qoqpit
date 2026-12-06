"""Notes through the public API: written by agents as the sessions their keys name, based on
the version read, held by sessions, refused when they hold what a note may not, and kept
with their versions across a restart."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import data
from qoqpit.kernel import notes as note_store
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INTERNAL_ERROR, INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.data import write_json
from qoqpit.kernel.note_records import KEPT_VERSIONS, NOTES, VERSIONS
from qoqpit.kernel.notes import NOTES_CHANGED, NOTES_REMOVED
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.messages import answering, key, place
from tests.sessions import create, received, refusal, running

pytestmark = pytest.mark.anyio

PLAN = "<h1>Plan</h1><p>Read the code.</p><svg viewBox='0 0 4 4'><circle r='2'/></svg>"


async def notes(kernel: Kernel, method: str, **params: Any) -> Any:
    return await kernel.call(f"kernel.notes.{method}", params)


async def two(kernel: Kernel) -> tuple[str, str]:
    planner = await create(kernel, place="local", name="Planner")
    worker = await create(kernel, place="local", name="Worker")
    return planner["id"], worker["id"]


def watching(kernel: Kernel) -> Connection:
    connection = Connection()
    kernel.events.subscribe(connection, [NOTES_CHANGED, NOTES_REMOVED], None)
    return connection


@pytest.fixture
def local() -> FakePlace:
    return place()


@pytest.fixture
def harness() -> FakeHarness:
    return answering()


async def test_an_agent_creates_a_note_its_session_holds_and_writes_it_from_the_version_read(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner, worker = await two(kernel)
        page = watching(kernel)
        created = await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        assert (created["id"], created["version"], created["holders"]) == ("plan", 1, [planner])
        assert created["writer"] == planner

        written = await notes(
            kernel, "write", key=key(local, planner), id="plan", content="<p>Done.</p>", base=1
        )
        assert (written["version"], written["content"], written["writer"]) == (
            2,
            "<p>Done.</p>",
            planner,
        )
        assert await notes(kernel, "list", session=worker) == {"notes": []}
        (listed,) = (await notes(kernel, "list", session=planner))["notes"]
        assert listed == {k: v for k, v in written.items() if k != "content"}
        events = received(page)
        assert [(e["payload"]["change"], e["payload"]["note"]["version"]) for e in events] == [
            ("created", 1),
            ("written", 2),
        ]
        assert all("content" not in e["payload"]["note"] for e in events)


async def test_a_write_based_on_an_old_version_is_refused_and_the_note_is_unchanged(
    tmp_path: Path, harness: FakeHarness, local: FakePlace, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = datetime(2026, 12, 6, 10, tzinfo=UTC)
    monkeypatch.setattr(note_store, "now", lambda: clock)
    note_id = {"id": "plan"}
    async with running(tmp_path, harness, local) as kernel:
        planner, worker = await two(kernel)
        mine = key(local, planner)
        await notes(kernel, "create", key=mine, title="Plan", content=PLAN)
        clock += timedelta(hours=1)
        await notes(kernel, "write", key=mine, content="<p>Second.</p>", base=1, **note_id)
        listener = watching(kernel)
        actions = (
            ("rename", {"title": "New title"}, "renamed", [planner]),
            ("attach", {"session": worker}, "attached", [planner, worker]),
            ("detach", {"session": worker}, "detached", [planner]),
        )

        for action, params, event, holders in actions:
            clock += timedelta(hours=1)
            changed = await notes(kernel, action, **note_id, **params)
            stale = await refusal(
                kernel, "kernel.notes.write", {**note_id, "content": "<p>Lost?</p>", "base": 1}
            )
            assert stale.code == REFUSED
            assert stale.data["version"] == "2"
            assert (
                'written by session "Planner" at 2026-12-06T11:00:00+00:00'
                in (stale.data["reason"])
            )
            assert await notes(kernel, "get", **note_id) == changed
            assert (changed["title"], changed["holders"]) == ("New title", holders)
            assert (changed["version"], changed["content"], changed["writer"]) == (
                2,
                "<p>Second.</p>",
                planner,
            )
            assert changed["written"] == "2026-12-06T11:00:00Z"
            assert changed["updated"] == clock.isoformat().replace("+00:00", "Z")
            (notice,) = received(listener)
            assert notice["payload"]["change"] == event
            assert notice["payload"]["note"] == {k: v for k, v in changed.items() if k != "content"}

        assert [v["written"] for v in (await notes(kernel, "versions", **note_id))["versions"]] == [
            "2026-12-06T10:00:00Z",
            "2026-12-06T11:00:00Z",
        ]
        clock += timedelta(hours=1)
        third = await notes(kernel, "write", key=mine, content="<p>Third.</p>", base=2, **note_id)
        assert (third["version"], third["written"], third["updated"]) == (
            3,
            "2026-12-06T15:00:00Z",
            "2026-12-06T15:00:00Z",
        )


async def test_of_writes_based_on_one_version_at_once_only_one_is_kept(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner, worker = await two(kernel)
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        await notes(kernel, "attach", id="plan", session=worker)
        outcomes: dict[str, str] = {}

        async def write(name: str, session: str) -> None:
            try:
                await notes(
                    kernel,
                    "write",
                    key=key(local, session),
                    id="plan",
                    content=f"<p>{name}</p>",
                    base=1,
                )
                outcomes[name] = "kept"
            except RpcError as error:
                outcomes[name] = error.data["reason"].split(":")[0]

        async with anyio.create_task_group() as tasks:
            for number in range(6):
                tasks.start_soon(write, f"w{number}", (planner, worker)[number % 2])

        kept = [name for name, outcome in outcomes.items() if outcome == "kept"]
        assert len(kept) == 1
        assert set(outcomes.values()) == {"kept", "the note plan was written again after version 1"}
        note = await notes(kernel, "get", id="plan")
        assert (note["version"], note["content"]) == (2, f"<p>{kept[0]}</p>")
        assert [v["version"] for v in (await notes(kernel, "versions", id="plan"))["versions"]] == [
            1,
            2,
        ]


async def test_a_note_held_by_two_sessions_stays_with_the_one_it_is_not_detached_from(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner, worker = await two(kernel)
        page = watching(kernel)
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)
        attached = await notes(kernel, "attach", id="plan", session=worker)
        again = await notes(kernel, "attach", id="plan", session=worker)
        assert attached["holders"] == again["holders"] == [planner, worker]
        for session in (planner, worker):
            assert [n["id"] for n in (await notes(kernel, "list", session=session))["notes"]] == [
                "plan"
            ]

        await notes(kernel, "detach", id="plan", session=planner)

        assert (await notes(kernel, "list", session=planner))["notes"] == []
        assert [n["holders"] for n in (await notes(kernel, "list", session=worker))["notes"]] == [
            [worker]
        ]
        refused = await refusal(kernel, "kernel.notes.detach", {"id": "plan", "session": planner})
        assert refused.data["reason"] == f"the session {planner} does not hold the note"
        changes = [(e["payload"]["change"], e["payload"]["session"]) for e in received(page)]
        assert changes == [("created", None), ("attached", worker), ("detached", planner)]
        unknown = await refusal(kernel, "kernel.notes.attach", {"id": "plan", "session": "nobody"})
        assert unknown.code == INVALID_PARAMS


async def test_a_session_writes_only_the_notes_it_holds_while_a_holder_is_kept(
    tmp_path: Path, harness: FakeHarness, local: FakePlace
) -> None:
    async with running(tmp_path, harness, local) as kernel:
        planner, worker = await two(kernel)
        await notes(kernel, "create", key=key(local, planner), title="Plan", content=PLAN)

        refused = await refusal(
            kernel,
            "kernel.notes.write",
            {"key": key(local, worker), "id": "plan", "content": "<p>Mine</p>", "base": 1},
        )
        assert refused.data["reason"] == (
            'the note plan is held by "Planner", not by this session; ask the person to attach it '
            "to this session, or create a note of its own"
        )

        await kernel.call("kernel.sessions.end", {"id": planner})
        written = await notes(
            kernel, "write", key=key(local, worker), id="plan", content="<p>Mine</p>", base=1
        )
        assert written["holders"] == [planner, worker]
        by_client = await notes(kernel, "write", id="plan", content="<p>Client</p>", base=2)
        assert (by_client["writer"], by_client["version"]) == (None, 3)
        forged = await refusal(
            kernel,
            "kernel.notes.write",
            {"key": f"{worker}.forged", "id": "plan", "content": "<p>x</p>", "base": 3},
        )
        assert forged.data["reason"] == "the message key names no session"


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("<p>a</p><script>alert(1)</script>", "the element <script>"),
        (
            "<img src='https://example.com/a.png'>",
            "an outside image: src='https://example.com/a.png' on <img>",
        ),
        (
            "<img src='data:image/png;base64,AA==' onerror='alert(1)'>",
            "the event handler onerror on <img>",
        ),
        (
            "<a href='javascript:alert(1)'>x</a>",
            "an outside resource: href='javascript:alert(1)' on <a>",
        ),
        (
            "<p style='background:url(https://e.com/b.png)'>x</p>",
            "a style that loads 'https://e.com/b.png'",
        ),
        ("<style>@import url(x.css);</style>", "a style that imports another style sheet"),
        ("<style>p{background:url('//e.com/x')}</style>", "a style that loads '//e.com/x'"),
        (
            "<meta http-equiv='refresh' content='0;url=https://e.com'>",
            "<meta http-equiv>, which can make the frame load another page",
        ),
        ("<iframe src='https://e.com'></iframe>", "the element <iframe>"),
        ("<svg><foreignObject><p>x</p></foreignObject></svg>", "the element <foreignobject>"),
        (
            "<svg><use href='https://e.com/s.svg#a'/></svg>",
            "an outside resource: href='https://e.com/s.svg#a' on <use>",
        ),
        (
            "<svg><image xlink:href='http://e.com/a.png'/></svg>",
            "an outside image: xlink:href='http://e.com/a.png' on <image>",
        ),
        ("<form action='/x'></form>", "the element <form>"),
        (
            "<img srcset='data:image/png;base64,AA== 1x'>",
            "an outside image: srcset='data:image/png;base64,AA== 1x' on <img>",
        ),
        ("<p>" + "x" * 5_000_000 + "</p>", "more than 5,000,000 characters"),
    ],
)
async def test_a_note_holding_a_script_or_an_outside_resource_is_refused_with_the_reason(
    content: str, problem: str
) -> None:
    kernel = Kernel()
    refused = await refusal(kernel, "kernel.notes.create", {"title": "Bad", "content": content})
    assert refused.code == REFUSED
    assert refused.data["reason"] == f"a note may not hold {problem}"
    assert await notes(kernel, "list") == {"notes": []}
    created = await notes(kernel, "create", title="Good", content=PLAN)
    bad = await refusal(
        kernel, "kernel.notes.write", {"id": created["id"], "content": content, "base": 1}
    )
    assert bad.data["problems"] == problem
    assert (await notes(kernel, "get", id=created["id"]))["version"] == 1


async def test_a_note_may_hold_diagrams_tables_pictures_of_its_own_and_links() -> None:
    kernel = Kernel()
    content = (
        "<!doctype html><html><head><meta charset='utf-8'><title>T</title><style>"
        ".box{fill:url(#fade)} p{color:#333}</style></head><body><table><tr><th>A</th></tr>"
        "</table><img src='data:image/png;base64,iVBORw0KGgo=' alt='dot'>"
        "<svg viewBox='0 0 10 10'><defs><linearGradient id='fade'><stop offset='0'/>"
        "</linearGradient><marker id='m'><path d='M0 0L2 1z'/></marker></defs>"
        "<use href='#m'/><rect class='box' width='5' height='5' style='fill:url(#fade)'/>"
        "<text x='1' y='9'>label</text></svg><a href='https://example.com/'>out</a>"
        "<a href='#top'>up</a><a href='mailto:a@b.c'>mail</a><details open><summary>S</summary>"
        "</details></body></html>"
    )
    created = await notes(kernel, "create", title="Rich", content=content)
    assert created["content"] == content


async def test_notes_and_their_versions_survive_a_restart(
    tmp_path: Path, harness: FakeHarness, local: FakePlace, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = datetime(2026, 12, 6, 10, tzinfo=UTC)
    monkeypatch.setattr(note_store, "now", lambda: clock)
    async with running(tmp_path, harness, local) as kernel:
        planner, worker = await two(kernel)
        mine = key(local, planner)
        await notes(kernel, "create", key=mine, title="Plan Zażółć", content="<p>v1</p>")
        clock = clock.replace(hour=11)
        for version in range(1, KEPT_VERSIONS + 4):
            await notes(
                kernel,
                "write",
                key=mine,
                id="plan-zazolc",
                content=f"<p>v{version + 1}</p>",
                base=version,
            )
        clock = clock.replace(hour=12)
        await notes(kernel, "attach", id="plan-zazolc", session=worker)
        await notes(kernel, "create", title="Other", content="<p>o</p>")
        await notes(kernel, "delete", id="other")
        before = await notes(kernel, "get", id="plan-zazolc")

    async with running(tmp_path, harness, local) as kernel:
        assert await notes(kernel, "get", id="plan-zazolc") == before
        assert before["written"] == "2026-12-06T11:00:00Z"
        assert before["updated"] == "2026-12-06T12:00:00Z"
        versions = (await notes(kernel, "versions", id="plan-zazolc"))["versions"]
        assert [v["version"] for v in versions] == list(range(5, KEPT_VERSIONS + 5))
        assert {v["writer"] for v in versions} == {planner}
        old = await notes(kernel, "get", id="plan-zazolc", version=5)
        assert (old["content"], old["version"], old["holders"]) == (
            "<p>v5</p>",
            5,
            [planner, worker],
        )
        assert old["written"] == old["updated"] == "2026-12-06T11:00:00Z"
        forgotten = await refusal(kernel, "kernel.notes.get", {"id": "plan-zazolc", "version": 4})
        assert forgotten.data["reason"] == "version 4 of the note is not kept; it is at version 24"
        assert [n["id"] for n in (await notes(kernel, "list"))["notes"]] == ["plan-zazolc"]
        written = await notes(
            kernel, "write", key=mine, id="plan-zazolc", content="<p>next</p>", base=24
        )
        assert written["version"] == 25
    assert sorted(p.name for p in (tmp_path / NOTES).iterdir()) == ["plan-zazolc.json"]
    assert len(list((tmp_path / VERSIONS / "plan-zazolc").iterdir())) == KEPT_VERSIONS
    assert not (tmp_path / VERSIONS / "other").exists()


async def test_a_note_file_that_cannot_be_read_is_left_out(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    await notes(kernel, "create", title="Kept", content="<p>k</p>")
    await notes(kernel, "write", id="kept", base=1, content="<p>Current</p>")
    (tmp_path / NOTES / "broken.json").write_text(json.dumps({"id": "broken"}))
    (tmp_path / VERSIONS / "kept" / "1.json").write_text(json.dumps({"version": 1}))
    (tmp_path / VERSIONS / "kept" / "2.json").write_text("{}")
    (tmp_path / VERSIONS / "kept" / "9.json").write_text("{}")
    again = Kernel(tmp_path)
    await again.notes.load()
    assert [n["id"] for n in (await notes(again, "list"))["notes"]] == ["kept"]
    assert (await notes(again, "versions", id="kept"))["versions"] == []
    current = await notes(again, "get", id="kept")
    assert (current["version"], current["content"], current["written"]) == (
        2,
        "<p>Current</p>",
        None,
    )
    stale = await refusal(
        again, "kernel.notes.write", {"id": "kept", "content": "<p>Lost?</p>", "base": 1}
    )
    assert "version 2, written by another client." in stale.data["reason"]


async def test_a_deleted_note_id_cannot_be_given_again_even_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = Kernel(tmp_path)
    original = await notes(first, "create", title="Plan", content="<p>Original.</p>")
    unlink = Path.unlink

    def fail_note_cleanup(path: Path, *, missing_ok: bool = False) -> None:
        if path == tmp_path / NOTES / "plan.json":
            raise OSError("the deleted note file could not be removed")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_note_cleanup)
        await notes(first, "delete", id=original["id"])
    second = await notes(first, "create", title="Plan", content="<p>Second.</p>")
    assert second["id"] == "plan-2"
    await notes(first, "delete", id=second["id"])

    restarted = Kernel(tmp_path)
    async with restarted.running():
        assert await notes(restarted, "list") == {"notes": []}
        third = await notes(restarted, "create", title="Plan", content="<p>Third.</p>")
        assert third["id"] == "plan-3"
        reused = await refusal(
            restarted, "kernel.notes.create", {"id": "plan", "title": "Plan", "content": PLAN}
        )
        assert reused.code == REFUSED
        stale = await refusal(
            restarted,
            "kernel.notes.write",
            {"id": original["id"], "base": original["version"], "content": PLAN},
        )
        assert stale.code == INVALID_PARAMS
        assert await notes(restarted, "get", id=third["id"]) == third


async def test_a_failed_write_leaves_every_committed_version_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed: list[Path] = []
    kernel = Kernel(tmp_path, data_changed=changed.append)
    await notes(kernel, "create", title="Plan", content="<p>1</p>")
    for version in range(2, KEPT_VERSIONS + 1):
        await notes(kernel, "write", id="plan", base=version - 1, content=f"<p>{version}</p>")

    def fail_note_write(path: Path, content: dict[str, Any]) -> None:
        if path == tmp_path / NOTES / "plan.json":
            raise OSError("the current note could not be saved")
        write_json(path, content)

    with monkeypatch.context() as patch:
        patch.setattr(data, "write_json", fail_note_write)
        changed.clear()
        failed = await refusal(
            kernel, "kernel.notes.write", {"id": "plan", "base": KEPT_VERSIONS, "content": PLAN}
        )
        assert failed.code == INTERNAL_ERROR
        assert changed == [tmp_path / VERSIONS / "plan" / f"{KEPT_VERSIONS + 1}.json"]

    restarted = Kernel(tmp_path)
    async with restarted.running():
        assert (await notes(restarted, "get", id="plan"))["version"] == KEPT_VERSIONS
        kept = (await notes(restarted, "versions", id="plan"))["versions"]
        assert [version["version"] for version in kept] == list(range(1, KEPT_VERSIONS + 1))
        written = await notes(
            restarted, "write", id="plan", base=KEPT_VERSIONS, content="<p>Retry.</p>"
        )
        assert written["version"] == KEPT_VERSIONS + 1
        kept = (await notes(restarted, "versions", id="plan"))["versions"]
        assert [version["version"] for version in kept] == list(range(2, KEPT_VERSIONS + 2))


async def test_a_note_is_renamed_created_once_per_id_and_deleted() -> None:
    kernel = Kernel()
    page = watching(kernel)
    first = await notes(kernel, "create", title="Plan", content="<p>a</p>")
    second = await notes(kernel, "create", title="Plan", content="<p>b</p>")
    third = await notes(kernel, "create", title="!!!", content="<p>c</p>")
    assert [first["id"], second["id"], third["id"]] == ["plan", "plan-2", "note"]
    again = await notes(kernel, "create", title="Plan", content="<p>a</p>", id="plan")
    assert again == first
    taken = await refusal(
        kernel, "kernel.notes.create", {"title": "X", "content": "<p>x</p>", "id": "plan"}
    )
    assert taken.data["reason"] == "there is a note plan already"

    renamed = await notes(kernel, "rename", id="plan", title="Better plan")
    same = await notes(kernel, "rename", id="plan", title="Better plan")
    assert (renamed["title"], renamed["version"], same["updated"]) == (
        "Better plan",
        1,
        renamed["updated"],
    )
    await notes(kernel, "delete", id="plan")
    gone = await refusal(kernel, "kernel.notes.get", {"id": "plan"})
    assert gone.code == INVALID_PARAMS
    held = await refusal(kernel, "kernel.notes.list", {"session": "nobody"})
    assert held.code == INVALID_PARAMS
    events = [(e["topic"], e["payload"].get("change")) for e in received(page)]
    assert events == [
        (NOTES_CHANGED, "created"),
        (NOTES_CHANGED, "created"),
        (NOTES_CHANGED, "created"),
        (NOTES_CHANGED, "renamed"),
        (NOTES_REMOVED, None),
    ]
