"""Kept records remain intact when an older kernel writes another record."""

import json
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.table import INTERNAL_ERROR, INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Usage
from qoqpit.kernel.note_records import KEPT_VERSIONS
from qoqpit.testing.fake_harness import FakeHarness, Says
from qoqpit.testing.places import FakePlace
from tests.messages import key, message, place
from tests.sessions import create, listed, refusal, running
from tests.test_settings import example_kernel
from tests.test_usage import running as counting
from tests.test_usage import usage_of

pytestmark = pytest.mark.anyio
AT = "2026-03-04T05:06:07Z"


def keep(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def stored_session(id: str) -> dict[str, Any]:
    return {
        "id": id,
        "name": id,
        "harness": "fake",
        "place": "fake",
        "folder": "/work",
        "created": AT,
        "active": AT,
        "ended": AT,
    }


async def test_new_fields_and_unreadable_sessions_survive_a_rename(tmp_path: Path) -> None:
    path = tmp_path / "sessions.json"
    future = {
        **stored_session("future"),
        "new": {"a": [1, False, None]},
        "launch": {"command": ["fake"], "folder": "/work", "more": [4]},
    }
    broken = {"id": "broken", "active": {"invalid": True}, "text": "synthetic private data"}
    keep(path, {"sessions": [stored_session("old"), broken, future], "envelope": {"other": 7}})
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        assert {session["id"] for session in await listed(kernel)} == {"old", "future"}
        changed = await kernel.call("kernel.sessions.rename", {"id": "future", "name": "Changed"})
        assert changed["name"] == "Changed"
        assert "new" not in changed
    result = json.loads(path.read_text())
    assert result["envelope"] == {"other": 7}
    assert broken in result["sessions"]
    saved = next(entry for entry in result["sessions"] if entry["id"] == "future")
    assert saved["new"] == future["new"]
    assert saved["launch"]["more"] == [4]


async def test_new_fields_and_unreadable_messages_survive_another_write(tmp_path: Path) -> None:
    path = tmp_path / "messages.json"
    local, harness = place(), FakeHarness()
    async with running(tmp_path, harness, local) as kernel:
        sender = (await create(kernel, place="local"))["id"]
        recipient = (await create(kernel, place="local"))["id"]
    known = {
        "sender": sender,
        "recipient": recipient,
        "state": "delivered",
        "sent": AT,
        "text": "Keep",
        "offers": 1,
    }
    future = {"id": "future-message", **known, "new": {"metadata": [2, False]}}
    broken = {"id": "broken-message", **known, "state": "future-state"}
    keep(path, {"messages": [{"id": "old-message", **known}, broken, future], "envelope": [9]})
    async with running(tmp_path, harness, local) as kernel:
        found = (await kernel.call("kernel.messages.list", {"session": recipient}))["messages"]
        assert {entry["id"] for entry in found} == {"old-message", "future-message"}
        assert all("new" not in entry for entry in found)
        updated = await message(kernel, "read", key=key(local, recipient), id="future-message")
        assert updated["state"] == "read"
        assert "new" not in updated
        with pytest.raises(RpcError) as error:
            await message(
                kernel, "send", key=key(local, sender), to=recipient, text="New", id=broken["id"]
            )
        assert error.value.code == REFUSED
    result = json.loads(path.read_text())
    assert result["envelope"] == [9]
    assert broken in result["messages"]
    saved = next(entry for entry in result["messages"] if entry["id"] == "future-message")
    assert saved["new"] == future["new"]


@pytest.mark.parametrize("kept", [b'{"waiting":[{"text":"a waiting message"}]}', b'{"waiting": ['])
async def test_unreadable_chat_kept_state_is_left_in_place(tmp_path: Path, kept: bytes) -> None:
    harness, local = FakeHarness(), FakePlace()
    async with running(tmp_path, harness, local) as kernel:
        session = await create(kernel)
    id = session["id"]
    path = tmp_path / "chats" / f"{id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(kept)
    async with running(tmp_path, harness, local) as kernel:
        page = await kernel.call("kernel.sessions.chat", {"id": id})
        assert page["waiting"] == []
        error = await refusal(kernel, "kernel.sessions.send", {"id": id, "text": "New"})
        assert error.code == REFUSED
        assert harness.session(id).received == []
    assert path.read_bytes() == kept


@pytest.mark.parametrize("kept", [b'{"title":2}', b"{truncated"])
async def test_an_unreadable_note_reserves_its_id(tmp_path: Path, kept: bytes) -> None:
    path = tmp_path / "notes" / "taken.json"
    path.parent.mkdir()
    path.write_bytes(kept)
    kernel = Kernel(tmp_path)
    async with kernel.running():
        assert (await kernel.call("kernel.notes.list"))["notes"] == []
        params = {"title": "Taken", "content": "<p>Synthetic</p>"}
        error = await refusal(kernel, "kernel.notes.create", {**params, "id": "taken"})
        assert error.code == REFUSED
        created = await kernel.call("kernel.notes.create", params)
        assert created["id"] == "taken-2"
    assert path.read_bytes() == kept


async def test_the_api_ignores_new_keys_once_but_still_checks_known_fields(
    caplog: pytest.LogCaptureFixture,
) -> None:
    kernel = Kernel()
    async with kernel.running():
        known = await kernel.call("kernel.info")
        for _ in range(2):
            assert await kernel.call("kernel.info", {"newOptional": "private value"}) == known
        with pytest.raises(RpcError) as error:
            await kernel.call("kernel.sessions.get", {"id": [1], "newOptional": True})
        assert error.value.code == INVALID_PARAMS
        assert [issue["loc"] for issue in error.value.data] == [["id"]]
    info = [rec for rec in caplog.records if "kernel.info" in rec.getMessage()]
    assert len(info) == 1
    assert "newOptional" in info[0].getMessage()
    assert "private value" not in caplog.text


async def test_chat_keeps_unknown_fields_when_another_message_is_written(tmp_path: Path) -> None:
    harness, local = FakeHarness(), FakePlace()
    async with running(tmp_path, harness, local) as kernel:
        id = (await create(kernel))["id"]
    path = tmp_path / "chats" / f"{id}.json"
    future = {
        "id": "future",
        "kind": "message",
        "at": AT,
        "waiting": True,
        "text": "Stored",
        "sender": {"kind": "person", "metadata": [1]},
        "optional": {"value": 2},
    }
    keep(path, {"waiting": [future], "newState": ["kept"]})
    async with running(tmp_path, harness, local) as kernel:
        before = (await kernel.call("kernel.sessions.chat", {"id": id}))["waiting"]
        assert [event["text"] for event in before] == ["Stored"]
        assert "optional" not in before[0]
        assert "metadata" not in before[0]["sender"]
        await kernel.call("kernel.sessions.send", {"id": id, "text": "New"})
    record = json.loads(path.read_text())
    assert record["newState"] == ["kept"]
    saved = next(event for event in record["waiting"] if event["id"] == "future")
    assert saved["optional"] == future["optional"]
    assert saved["sender"] == {"kind": "person", "session": None, "metadata": [1]}


async def test_a_second_unreadable_collection_does_not_replace_the_first_copy(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sessions.json"
    files = [b'{"sessions": {"wrong": true}}', b"{truncated"]
    for original in files:
        path.write_bytes(original)
        async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
            await create(kernel)
    names = ("sessions.json.unreadable", "sessions.json.unreadable.2")
    observed = [(tmp_path / name).read_bytes() for name in names]
    assert observed == files


async def test_usage_keeps_unreadable_replies_and_new_fields_after_counting(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with counting(tmp_path, harness) as (kernel, _):
        id = (await create(kernel))["id"]
    path = tmp_path / "usage" / f"{id}.json"
    future = {
        "model": "fake",
        "at": AT,
        "freshInput": 1,
        "cacheRead": 0,
        "cacheWrite": 0,
        "output": 1,
        "additional": {"count": [3]},
    }
    broken = {"model": "private value"}
    keep(path, {"replies": {"r1": future, "bad": broken}, "metadata": 7})
    async with counting(tmp_path, harness) as (kernel, _):
        harness.session(id).play(
            Says(
                "An updated reply", Usage("r1", "fake", cache_write=2, cache_write_1h=1, output=2)
            ),
            Says("A new reply", Usage("r2", "fake", output=3)),
        )
        usage = await usage_of(kernel, id, lambda value: value["tokens"]["output"] == 5)
        assert usage["models"][0]["replies"] == 2
        assert usage["tokens"]["cacheWrite1h"] == 1
    saved = json.loads(path.read_text())
    assert saved["metadata"] == 7
    assert saved["replies"]["bad"] == broken
    assert saved["replies"]["r1"]["additional"] == future["additional"]
    assert saved["replies"]["r1"]["cacheWrite1h"] == 1


async def test_settings_keep_new_sections_and_unreadable_entries(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    previous = {"devices": {"bad": "future device record"}, "metadata": {"new": 4}}
    keep(path, previous)
    kernel = Kernel(tmp_path)
    await kernel.start()
    await kernel.call("kernel.settings.set", {"key": "kernel.theme", "value": "dark"})
    assert json.loads(path.read_text()) == {**previous, "shared": {"kernel.theme": "dark"}}


async def test_a_note_retains_a_new_field_on_write(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        note = await kernel.call("kernel.notes.create", {"title": "Keep", "content": "<p>Body</p>"})
    path = tmp_path / "notes" / f"{note['id']}.json"
    newer = {"index": [3, None, False]}
    keep(path, {**note, "new": newer})
    kernel = Kernel(tmp_path)
    async with kernel.running():
        result = await kernel.call(
            "kernel.notes.write", {"id": note["id"], "base": 1, "content": "<p>Updated</p>"}
        )
        assert "new" not in result
    assert json.loads(path.read_text())["new"] == newer


def fail_version_backup(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    hardlink_to = Path.hardlink_to

    def link(backup: Path, source: Path | str) -> None:
        if source == path:
            raise PermissionError("cannot preserve the unreadable version")
        hardlink_to(backup, source)

    monkeypatch.setattr(Path, "hardlink_to", link)


@pytest.mark.parametrize("can_backup", [True, False])
async def test_a_note_write_preserves_the_unreadable_version_it_would_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, can_backup: bool
) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        note = await kernel.call(
            "kernel.notes.create", {"title": "Keep", "content": "<p>First</p>"}
        )
        path = tmp_path / "note-versions" / note["id"] / "2.json"
        original, earlier = b'{"version":2,"content":"\xff', b"older damaged version\r\n"
        if not can_backup:
            original = path.with_name("1.json").read_bytes()
        path.write_bytes(original)
        old_backup = path.with_suffix(".json.unreadable")
        old_backup.write_bytes(earlier)
        update = {"id": note["id"], "base": 1, "content": "<p>Second</p>"}
        if can_backup:
            written = await kernel.call("kernel.notes.write", update)
            assert (written["version"], written["content"]) == (2, update["content"])
            assert path.with_suffix(".json.unreadable.2").read_bytes() == original
        else:
            fail_version_backup(monkeypatch, path)
            failed = await refusal(kernel, "kernel.notes.write", update)
            assert failed.code == INTERNAL_ERROR
            assert await kernel.call("kernel.notes.get", {"id": note["id"]}) == note
            assert path.read_bytes() == original
        assert old_backup.read_bytes() == earlier


@pytest.mark.parametrize("can_backup", [True, False])
async def test_note_rotation_preserves_an_unreadable_version_and_forgets_readable_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, can_backup: bool
) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        note = await kernel.call(
            "kernel.notes.create", {"title": "Keep", "content": "<p>First</p>"}
        )
        folder = tmp_path / "note-versions" / note["id"]
        path = folder / "1.json"
        original, earlier = b'{"version": 1, "written": null}\n', b"earlier damaged version\n"
        path.write_bytes(original)
        old_backup = path.with_suffix(".json.unreadable")
        old_backup.write_bytes(earlier)
        assert (await kernel.call("kernel.notes.versions", {"id": note["id"]}))["versions"] == []
        if not can_backup:
            fail_version_backup(monkeypatch, path)
        for base in range(1, KEPT_VERSIONS + 2):
            written = await kernel.call(
                "kernel.notes.write",
                {"id": note["id"], "base": base, "content": f"<p>{base + 1}</p>"},
            )
            assert written["version"] == base + 1
        assert (await kernel.call("kernel.notes.get", {"id": note["id"]}))[
            "version"
        ] == KEPT_VERSIONS + 2
        assert not (folder / "2.json").exists()
        if can_backup:
            assert not path.exists()
            path = path.with_suffix(".json.unreadable.2")
        assert path.read_bytes() == original
        assert old_backup.read_bytes() == earlier


async def test_a_note_id_remains_reserved_after_an_older_reader_moved_it_aside(
    tmp_path: Path,
) -> None:
    path = tmp_path / "notes" / "taken.json.unreadable"
    path.parent.mkdir()
    path.write_text("{truncated")
    kernel = Kernel(tmp_path)
    async with kernel.running():
        result = await kernel.call(
            "kernel.notes.create", {"title": "Taken", "content": "<p>Synthetic</p>"}
        )
        assert result["id"] == "taken-2"
    assert path.read_text() == "{truncated"


async def test_a_deleted_note_record_from_a_newer_kernel_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "deleted-notes.json"
    future = {"id": "future", "metadata": [2]}
    keep(path, {"ids": ["old", future], "metadata": 5})
    kernel = Kernel(tmp_path)
    async with kernel.running():
        note = await kernel.call("kernel.notes.create", {"title": "Keep", "content": "<p>Body</p>"})
        await kernel.call("kernel.notes.delete", {"id": note["id"]})
    assert json.loads(path.read_text()) == {"ids": [note["id"], "old", future], "metadata": 5}


@pytest.mark.parametrize("old", [{"replies": {"r1": {"model": "bad"}}}, {"replies": [1]}])
async def test_usage_keeps_unreadable_data_when_a_new_reply_needs_the_same_space(
    tmp_path: Path, old: dict[str, Any]
) -> None:
    harness = FakeHarness()
    async with counting(tmp_path, harness) as (kernel, _):
        id = (await create(kernel))["id"]
    path = tmp_path / "usage" / f"{id}.json"
    keep(path, old)
    async with counting(tmp_path, harness) as (kernel, _):
        harness.session(id).play(Says("A new reply", Usage("r1", "fake", output=3)))
        await usage_of(kernel, id, lambda value: value["tokens"]["output"] == 3)
    assert json.loads(path.with_suffix(".json.unreadable").read_text()) == old
    assert json.loads(path.read_text())["replies"]["r1"]["output"] == 3


async def test_a_device_write_keeps_an_unreadable_record_for_the_same_device(
    tmp_path: Path,
) -> None:
    path = tmp_path / "settings.json"
    previous = {"devices": {"laptop": "future device record"}}
    keep(path, previous)
    kernel = example_kernel(tmp_path)
    params = {"key": "example.fontSize", "value": 18, "device": "laptop"}
    assert (await kernel.call("kernel.settings.set", params))["value"] == 18
    assert json.loads(path.with_suffix(".json.unreadable").read_text()) == previous


async def test_a_secret_write_keeps_older_unrecognized_data_off_the_wire(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "secrets.json"
    previous = {"example.serviceKey": {"unknown": "synthetic-old-data"}}
    keep(path, previous)
    kernel = example_kernel(tmp_path)
    result = await kernel.call(
        "kernel.settings.set", {"key": "example.serviceKey", "value": "synthetic-new-data"}
    )
    assert result["value"] is None
    assert "synthetic-old-data" not in caplog.text
    assert "synthetic-new-data" not in caplog.text
    assert json.loads(path.with_suffix(".json.unreadable").read_text()) == previous
