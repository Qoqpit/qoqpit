"""Durable kernel changes through ordinary session and plugin operations."""

import os
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from hashlib import sha256
from json import JSONDecodeError
from pathlib import Path
from uuid import UUID

import anyio
import pytest

from qoqpit.kernel import data, message_records, ssh_place
from qoqpit.kernel.api.table import API_VERSION, INTERNAL_ERROR, REFUSED
from qoqpit.kernel.chat_records import EVENTS, path
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.plugin_manifest import Manifest
from qoqpit.kernel.plugins import BUILT_IN, Plugin, Plugins
from qoqpit.kernel.session_records import SESSIONS_FILE
from qoqpit.kernel.settings import SETTINGS_FILE
from qoqpit.testing.fake_harness import FakeHarness, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, texts
from tests.messages import answering, key
from tests.sessions import create, refusal

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def offline(
    folder: Path,
    harness: FakeHarness,
    place: FakePlace,
    changed: Callable[[Path], None] | None = None,
) -> AsyncIterator[Kernel]:
    kernel = Kernel(folder, data_changed=changed)
    kernel.plugins = Plugins(kernel, [])
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", place)
    async with kernel.running():
        yield kernel


async def test_failed_rename_keeps_the_saved_and_visible_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed: list[Path] = []
    async with offline(tmp_path, FakeHarness(), FakePlace(), changed.append) as kernel:
        session = (await create(kernel, name="Kept name"))["id"]
        ledger = tmp_path / SESSIONS_FILE
        saved = ledger.read_bytes()
        changed.clear()

        def fail_save(*_args: object) -> None:
            raise OSError("the disk is full")

        params = {"id": session, "name": "Another name"}
        with monkeypatch.context() as patch:
            patch.setattr(data, "write_json", fail_save)
            error = await refusal(kernel, "kernel.sessions.rename", params)
            assert error.code == INTERNAL_ERROR

        assert ledger.read_bytes() == saved
        assert (await kernel.call("kernel.sessions.get", {"id": session}))["name"] == "Kept name"
        assert changed == []

        await kernel.call("kernel.sessions.rename", params)
        assert (await kernel.call("kernel.sessions.get", {"id": session}))["name"] == "Another name"
        assert changed == [ledger]

    async with offline(tmp_path, FakeHarness(), FakePlace()) as restarted:
        assert (await restarted.call("kernel.sessions.get", {"id": session}))[
            "name"
        ] == "Another name"


async def visible_texts(kernel: Kernel, session: str, expected: list[str]) -> None:
    with anyio.fail_after(4):
        while texts((await chat(kernel, session))["events"]) != expected:  # noqa: ASYNC110 - query the public API
            await anyio.sleep(0.01)


async def test_event_after_a_torn_log_tail_survives_reload(tmp_path: Path) -> None:
    harness, place = FakeHarness(), FakePlace()
    async with offline(tmp_path, harness, place) as kernel:
        session = (await create(kernel))["id"]
        agent = harness.session(session)
        agent.play(Takes("Already kept"))
        await visible_texts(kernel, session, ["Already kept"])

    log = path(tmp_path, session, EVENTS)
    original = log.read_bytes() + b'{"id":"cut'
    log.write_bytes(original)
    changed: list[Path] = []
    expected = ["Already kept", "First after restart"]
    async with offline(tmp_path, harness, place, changed.append) as restarted:
        agent.play(Takes(expected[-1]))
        await visible_texts(restarted, session, expected)
        assert log.read_bytes().startswith(original + b"\n")
        assert changed.count(log) == 1

    async with offline(tmp_path, FakeHarness("unavailable"), place) as restarted:
        assert texts((await chat(restarted, session))["events"]) == expected


@pytest.mark.parametrize("original", [b"", b"x" * 64], ids=["empty", "malformed"])
async def test_an_invalid_message_key_is_repaired_when_the_first_agent_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, original: bytes
) -> None:
    marker = tmp_path / message_records.KEY_FILE
    marker.touch(mode=0o600)
    marker.write_bytes(original)
    monkeypatch.setattr(secrets, "token_bytes", lambda size: b"q" * size)
    local, harness = FakePlace("local"), answering()
    changed: list[Path] = []
    async with offline(tmp_path, harness, local, changed.append) as kernel:
        denied = await refusal(
            kernel,
            "kernel.messages.send",
            {"key": "synthetic.invalid", "to": "receiver", "text": "Before repair"},
        )
        assert denied.code == REFUSED
        assert marker.read_bytes() == original
        assert marker not in changed
        sender = (await create(kernel, place="local"))["id"]
        receiver = (await create(kernel, place="local"))["id"]
        identity = key(local, sender)
        sent = await kernel.call(
            "kernel.messages.send", {"key": identity, "to": receiver, "text": "Synthetic handover"}
        )
        assert sent["sender"] == sender
        assert marker.stat().st_size == 64
        assert changed.count(marker) == 1

    changed.clear()
    monkeypatch.setattr(secrets, "token_bytes", lambda size: b"z" * size)
    async with offline(tmp_path, harness, local, changed.append) as restarted:
        assert (await restarted.messages.sender(identity)).id == sender
        assert marker not in changed


def plugin(kernel: Kernel, folder: Path) -> Plugin:
    manifest = Manifest(id="sample", name="Sample", version="1", api=API_VERSION)
    return Plugin(kernel, manifest, folder)


async def test_a_failing_change_listener_leaves_the_setting_kept(tmp_path: Path) -> None:
    written: list[Path] = []

    def changed(path: Path) -> None:
        written.append(path)
        if len(written) == 1:
            raise OSError("the copy destination is unavailable")

    kernel = Kernel(tmp_path, data_changed=changed)
    get = "kernel.settings.get"
    set_value = "kernel.settings.set"
    setting = {"key": "kernel.theme"}
    assert (await kernel.call(set_value, {**setting, "value": "dark"}))["value"] == "dark"
    assert (await kernel.call(get, setting))["value"] == "dark"
    assert (await Kernel(tmp_path).call(get, setting))["value"] == "dark"

    assert (await kernel.call(set_value, {**setting, "value": "light"}))["value"] == "light"
    assert written == [tmp_path / SETTINGS_FILE] * 2
    assert (await Kernel(tmp_path).call(get, setting))["value"] == "light"


@pytest.mark.parametrize("separator", [b"", b" \t"], ids=["trailing-newline", "spaced-bytes"])
async def test_a_legacy_message_secret_still_authenticates_the_installed_command(
    tmp_path: Path, separator: bytes
) -> None:
    secret = bytes(range(32))
    original = separator.join(f"{byte:02x}".encode() for byte in secret) + b"\n"
    marker = tmp_path / message_records.KEY_FILE
    marker.write_bytes(original)
    changed: list[Path] = []
    local = FakePlace("local")
    async with offline(tmp_path, answering(), local, changed.append) as kernel:
        sender = (await create(kernel, place="local"))["id"]
        receiver = (await create(kernel, place="local"))["id"]
        previous_key = message_records.key(secret, sender)
        sent = await kernel.call(
            "kernel.messages.send",
            {"key": previous_key, "to": receiver, "text": "A synthetic message"},
        )
        assert sent["sender"] == sender
        assert key(local, sender) == previous_key
        assert marker.read_bytes() == original
        assert marker not in changed


@pytest.mark.parametrize("ending", [b"\n", b"\r\n"], ids=["lf", "crlf"])
async def test_a_legacy_ssh_machine_id_keeps_the_endpoint_root(
    tmp_path: Path, ending: bytes
) -> None:
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    (plugins / "ssh-place").symlink_to(BUILT_IN / "ssh-place", target_is_directory=True)
    data.write_json(
        tmp_path / SETTINGS_FILE,
        {"shared": {"ssh-place.hosts": '[{"id":"test","name":"Synthetic","host":"stand-in"}]'}},
    )
    marker = tmp_path / "plugin-data" / "ssh-place" / "machine-id"
    marker.parent.mkdir(parents=True)
    original = b"\t" + b"aB" * 16 + b" " + ending
    marker.write_bytes(original)
    legacy = marker.read_text(encoding="ascii")
    expected_root = sha256(f"{legacy}:test:stand-in".encode()).hexdigest()[:32]
    changed: list[Path] = []
    kernel = Kernel(tmp_path, data_changed=changed.append)
    kernel.plugins = Plugins(kernel, [(plugins, True)])
    await kernel.start()
    endpoint = kernel.contributions.of(PLACES)["ssh-test"].implementation
    assert isinstance(endpoint, ssh_place.SshPlace)
    assert endpoint.root == expected_root
    assert endpoint.transport is None
    assert marker.read_bytes() == original
    assert changed == []


async def test_plugin_entries_are_scoped_and_opt_in_to_copy(tmp_path: Path) -> None:
    changed: list[Path] = []
    store = plugin(Kernel(tmp_path, data_changed=changed.append), tmp_path).store
    folder = tmp_path / "plugin-data" / "sample"
    kept = folder / "kept" / "preferences.json"
    private = folder / "private" / "preferences.json"
    assert await store.read("preferences.json") == {}
    await store.write("preferences.json", {"count": 1}, copy=True)
    await store.write("preferences.json", {"count": 2})
    assert changed == [kept, private]

    restarted = plugin(Kernel(tmp_path, data_changed=changed.append), tmp_path).store
    assert await restarted.read("preferences.json", copy=True) == {"count": 1}
    assert await restarted.read("preferences.json") == {"count": 2}
    with pytest.raises(ValueError, match="plain file name"):
        await restarted.write("../other.json", {})
    (folder / "private" / "alias.json").symlink_to(kept)
    with pytest.raises(ValueError, match="outside the plugin store"):
        await restarted.write("alias.json", {"count": 3})
    await restarted.remove("preferences.json", copy=True)
    await restarted.remove("preferences.json", copy=True)
    assert changed == [kept, private, kept]
    assert not kept.exists()
    private.write_bytes(b'{"cut":')
    with pytest.raises(JSONDecodeError):
        await restarted.read("preferences.json")
    with pytest.raises(JSONDecodeError):
        await restarted.write("preferences.json", {"count": 3})
    assert private.read_bytes() == b'{"cut":'
    assert changed == [kept, private, kept]
    private.write_bytes(b"[]")
    with pytest.raises(TypeError, match="no JSON object"):
        await restarted.write("preferences.json", {"count": 3})
    assert private.read_bytes() == b"[]"
    assert changed == [kept, private, kept]


async def test_plugin_entries_can_be_used_without_a_data_directory(tmp_path: Path) -> None:
    changed: list[Path] = []
    store = plugin(Kernel(data_changed=changed.append), tmp_path).store
    name = "preferences.json"
    assert await store.read(name, copy=True) == {}
    await store.write(name, {"count": 1}, copy=True)
    read = await store.read(name, copy=True)
    read["count"] = 2
    assert await store.read(name, copy=True) == {"count": 1}
    assert await store.read(name) == {}
    await store.remove(name, copy=True)
    assert await store.read(name, copy=True) == {}
    machine = await store.machine_id()
    assert UUID(machine).hex == machine
    assert changed == []
    assert [path async for path in anyio.Path(tmp_path).iterdir()] == []


async def test_a_failed_machine_id_repair_leaves_the_file_and_two_retries_agree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed: list[Path] = []
    kernel = Kernel(tmp_path, data_changed=changed.append)
    store = plugin(kernel, tmp_path).store
    marker = tmp_path / "plugin-data" / "sample" / "machine-id"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b"cut")

    def fail(_descriptor: int) -> None:
        raise OSError("the disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail)
        with pytest.raises(OSError, match="the disk is full"):
            await store.machine_id()
    assert marker.read_bytes() == b"cut"
    assert list(marker.parent.iterdir()) == [marker]
    assert changed == []

    generated = iter([UUID(int=1), UUID(int=2)])
    monkeypatch.setattr(ssh_place, "uuid4", lambda: next(generated))
    found: list[str] = []

    async def get() -> None:
        found.append(await store.machine_id())

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(get)
        tasks.start_soon(get)
    assert found == [UUID(int=1).hex] * 2
    assert marker.read_text() == found[0]
    assert marker.stat().st_mode & 0o777 == 0o600
    assert changed == [marker]
