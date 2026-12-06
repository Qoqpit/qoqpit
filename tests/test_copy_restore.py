"""Private Git restores through the serving CLI, including process loss."""

import json
import shutil
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.copy_destinations import COPY_DESTINATIONS, CopyFile, CopySnapshot
from qoqpit.kernel.copy_restore import COMPLETE, INTENT, READY, RESTORE, STAGING
from qoqpit.kernel.copy_state import CopyState
from qoqpit.kernel.data_format import FORMAT_FILE, startup_data
from qoqpit.kernel.data_lock import LOCK_FILE, DataFolderInUseError, own_data_folder
from qoqpit.kernel.harnesses import HARNESSES, Usage
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import CAPABILITIES, FakeHarness, Finishes, Says
from qoqpit.testing.places import FakePlace
from tests.copy_support import BACKUP, copy_kernel, git, repository
from tests.kernel import Kernel, StartKernel

SETTINGS = "kernel.settings.set"
BACKUP_KEY = "git-copy.repository"
THEME = "kernel.theme"


@dataclass(frozen=True)
class Kept:
    remote: Path
    note: str
    session: str
    conversation: str
    history: list[str]


async def _revisions(remote: Path) -> list[str]:
    result = await git(remote, "rev-list", BACKUP, check=False)
    return result.stdout.decode().splitlines() if not result.returncode else []


def _read_history(remote: Path) -> list[str]:
    return anyio.run(_revisions, remote)


def _wait(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "the requested change did not arrive"
        time.sleep(0.03)


def _launcher(mode: str = "quick") -> tuple[str, ...]:
    script = Path(__file__).resolve().with_name("copy_restore_launch.py")
    return sys.executable, str(script), mode


def _value(kernel: Kernel, key: str) -> Any:
    return kernel.call("kernel.settings.get", {"key": key})["result"]["value"]


@pytest.fixture
def kept(tmp_path: Path) -> Kept:
    async def seed() -> Kept:
        remote = await repository(tmp_path)
        source = tmp_path / "source"
        kernel = copy_kernel(tmp_path, source)
        harness = FakeHarness(
            capabilities=replace(CAPABILITIES, terminal=True),
            answer=lambda _: [
                Says("Kept response", Usage("kept-reply", "fake-small", 3, 0, 0, 2)),
                Finishes(),
            ],
        )
        kernel.contributions.add(HARNESSES, "test", harness)
        kernel.contributions.add(PLACES, "test", FakePlace("kept-place"))
        kernel.copies.delay = 0.25
        with startup_data(source):
            async with kernel.running():
                await kernel.call(SETTINGS, {"key": THEME, "value": "dark"})
                note = await kernel.call(
                    "kernel.notes.create", {"title": "Kept note", "content": "<p>First</p>"}
                )
                await kernel.call(
                    "kernel.notes.write", {"id": note["id"], "base": 1, "content": "<p>Second</p>"}
                )
                session = await kernel.call(
                    "kernel.sessions.create",
                    {
                        "harness": "fake",
                        "place": "kept-place",
                        "folder": str(tmp_path),
                        "name": "Session kept in Git",
                    },
                )
                await kernel.call(
                    "kernel.sessions.send", {"id": session["id"], "text": "Kept question"}
                )
                with anyio.fail_after(10):
                    while True:
                        chat = await kernel.call("kernel.sessions.chat", {"id": session["id"]})
                        if any(event["text"] == "Kept response" for event in chat["events"]):
                            break
                        await anyio.sleep(0.02)
                await kernel.call(SETTINGS, {"key": BACKUP_KEY, "value": str(remote)})
                with anyio.fail_after(10):
                    while not (history := await _revisions(remote)):  # noqa: ASYNC110 - poll the real Git ref
                        await anyio.sleep(0.03)
        return Kept(remote, note["id"], session["id"], session["conversation"], history)

    return anyio.run(seed)


def _assert_read(kernel: Kernel, kept: Kept) -> None:
    assert _value(kernel, THEME) == "dark"
    result = kernel.call("kernel.notes.get", {"id": kept.note})["result"]
    assert result["content"] == "<p>Second</p>"
    result = kernel.call("kernel.notes.get", {"id": kept.note, "version": 1})["result"]
    assert result["content"] == "<p>First</p>"
    session = kernel.call("kernel.sessions.get", {"id": kept.session})["result"]
    assert session["name"] == "Session kept in Git"
    assert session["conversation"] == kept.conversation
    assert session["state"] in {"interrupted", "unknown"}
    texts = [
        event["text"]
        for event in kernel.call("kernel.sessions.chat", {"id": kept.session})["result"]["events"]
    ]
    assert "Kept question" in texts
    assert "Kept response" in texts
    assert json.loads((kernel.data / FORMAT_FILE).read_bytes())["version"] == 1


def test_normal_start_reads_a_git_copy_through_the_api(
    start_kernel: StartKernel, kept: Kept
) -> None:
    restored = start_kernel("--restore-from", str(kept.remote))
    _assert_read(restored, kept)
    assert not (restored.data / RESTORE).exists()
    assert not (restored.data / COMPLETE).exists()
    assert _read_history(kept.remote) == kept.history
    assert restored.stop() == 0


def test_interrupted_install_resumes_under_the_same_lock(
    start_kernel: StartKernel, kept: Kept
) -> None:
    interrupted = start_kernel(
        "--restore-from", str(kept.remote), command=_launcher("interrupt-install"), wait=False
    )
    assert interrupted.process.wait(timeout=10) == -signal.SIGKILL
    lock = interrupted.data / LOCK_FILE
    inode = lock.stat().st_ino
    files = [
        p
        for p in interrupted.data.rglob("*")
        if p.is_file() and p.relative_to(interrupted.data).parts[0] not in {RESTORE, LOCK_FILE}
    ]
    assert len(files) == 1
    assert (interrupted.data / RESTORE / READY).is_file()
    assert _read_history(kept.remote) == kept.history
    with own_data_folder(interrupted.data):
        assert lock.stat().st_ino == inode

    restored = start_kernel()
    _assert_read(restored, kept)
    assert lock.stat().st_ino == inode
    assert lock.read_text().strip() == str(restored.process.pid)
    with pytest.raises(DataFolderInUseError), own_data_folder(restored.data):
        pytest.fail("another kernel could lock the restored data folder")
    assert not (restored.data / RESTORE).exists()
    assert _read_history(kept.remote) == kept.history
    assert restored.stop() == 0


def test_an_existing_data_folder_refuses_a_restore(
    tmp_path: Path, start_kernel: StartKernel, kept: Kept
) -> None:
    folder = tmp_path / "data"
    folder.mkdir()
    settings = folder / "settings.json"
    settings.write_text('{"shared":{"kernel.theme":"light"}}')
    existing = settings.read_bytes()
    refused = start_kernel("--restore-from", str(kept.remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "already contains data" in refused.log.read_text()
    assert settings.read_bytes() == existing
    assert not (folder / RESTORE).exists()
    assert _read_history(kept.remote) == kept.history


def test_restart_checks_the_completed_journal_before_clearing_it(
    start_kernel: StartKernel, kept: Kept
) -> None:
    interrupted = start_kernel(
        "--restore-from", str(kept.remote), command=_launcher("interrupt-cleanup"), wait=False
    )
    assert interrupted.process.wait(timeout=10) == -signal.SIGKILL
    finished = interrupted.data / COMPLETE
    ready = finished / READY
    contents = ready.read_bytes()
    identity = (interrupted.data / LOCK_FILE).stat().st_ino
    settings = interrupted.data / "settings.json"
    assert json.loads(settings.read_text())["shared"][THEME] == "dark"

    ready.write_text("{}")
    refused = start_kernel(wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "completed restore journal has no installation record" in refused.log.read_text()
    assert finished.is_dir()

    ready.write_bytes(contents)
    unexpected = finished / "unrelated"
    unexpected.write_text("kept")
    refused = start_kernel(wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "completed restore journal contains unexpected data" in refused.log.read_text()
    assert unexpected.read_text() == "kept"
    assert _read_history(kept.remote) == kept.history

    unexpected.unlink()
    restored = start_kernel()
    _assert_read(restored, kept)
    assert (restored.data / LOCK_FILE).stat().st_ino == identity
    assert not finished.exists()
    assert _read_history(kept.remote) == kept.history
    assert restored.stop() == 0


def test_interrupted_restore_requires_the_original_address_to_be_known(
    tmp_path: Path, start_kernel: StartKernel, kept: Kept
) -> None:
    journal = tmp_path / "data" / RESTORE
    journal.mkdir(parents=True)
    refused = start_kernel(wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "Give the original backup address" in refused.log.read_text()

    intent = journal / INTENT
    intent.write_text('{"address":0}')
    refused = start_kernel(wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "restore journal has no valid backup address" in refused.log.read_text()
    assert not (refused.data / "settings.json").exists()

    intent.unlink()
    restored = start_kernel("--restore-from", str(kept.remote))
    _assert_read(restored, kept)
    assert not journal.exists()
    assert _read_history(kept.remote) == kept.history
    assert restored.stop() == 0


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("changed-data", "A staged file changed after it was read"),
        ("bad-checksum", "restore journal contains an invalid file checksum"),
        ("missing-entries", "restore journal is incomplete"),
        ("different-address", "Finish the interrupted restore from its original backup address"),
        ("symlink", "restore journal must contain regular files"),
    ],
)
def test_restore_refuses_an_unsafe_continuation(
    tmp_path: Path, start_kernel: StartKernel, kept: Kept, case: str, message: str
) -> None:
    interrupted = start_kernel(
        "--restore-from", str(kept.remote), command=_launcher("interrupt-install"), wait=False
    )
    assert interrupted.process.wait(timeout=10) == -signal.SIGKILL
    journal = interrupted.data / RESTORE
    ready = journal / READY
    staged = journal / STAGING / "settings.json"
    assert not (interrupted.data / "settings.json").exists()
    arguments: tuple[str, ...] = ()
    if case == "changed-data":
        staged.write_text('{"shared":{"kernel.theme":"light"}}')
    elif case == "bad-checksum":
        entries = json.loads(ready.read_text())
        entries["files"]["settings.json"] = "invalid"
        ready.write_text(json.dumps(entries))
    elif case == "missing-entries":
        ready.write_text("{}")
    elif case == "different-address":
        arguments = ("--restore-from", str(tmp_path / "other.git"))
    else:
        other_file = tmp_path / "outside.json"
        other_file.write_bytes(staged.read_bytes())
        staged.unlink()
        staged.symlink_to(other_file)

    refused = start_kernel(*arguments, wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert message in refused.log.read_text()
    assert not (refused.data / "settings.json").exists()
    assert (refused.data / RESTORE / READY).is_file()
    assert _read_history(kept.remote) == kept.history


@pytest.mark.parametrize(
    ("private_files", "message"),
    [
        ({"salt": b"short", "secrets.json": b"x" * 28}, "encrypted copy header is invalid"),
        ({"salt": b"x" * 16, "other.json": b"x" * 28}, "encrypted copy contains invalid files"),
    ],
)
def test_restore_refuses_invalid_encrypted_copy_metadata(
    tmp_path: Path, start_kernel: StartKernel, private_files: dict[str, bytes], message: str
) -> None:
    async def keep_invalid_copy() -> Path:
        remote = await repository(tmp_path)
        writer = copy_kernel(tmp_path, tmp_path / "writer")
        await writer.start()
        destination = writer.contributions.of(COPY_DESTINATIONS)["git"].implementation
        files = {
            PurePosixPath("private-copy-v1", name): CopyFile(content)
            for name, content in private_files.items()
        }
        files[PurePosixPath("settings.json")] = CopyFile(b'{"shared":{"kernel.theme":"dark"}}')
        await destination.keep(str(remote), CopySnapshot(uuid4().hex, files), expected=None)
        return remote

    remote = anyio.run(keep_invalid_copy)
    history = _read_history(remote)
    refused = start_kernel("--restore-from", str(remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert message in refused.log.read_text()
    assert not (refused.data / "settings.json").exists()
    assert not (refused.data / "secrets.json").exists()
    assert _read_history(remote) == history


def test_a_failed_download_keeps_startup_closed_until_the_same_copy_returns(
    tmp_path: Path, start_kernel: StartKernel, kept: Kept
) -> None:
    offline = tmp_path / "offline.git"
    kept.remote.rename(offline)
    refused = start_kernel("--restore-from", str(kept.remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert (refused.data / RESTORE).is_dir()
    assert not (refused.data / "settings.json").exists()
    assert "Git could not access the copy" in refused.log.read_text()
    refused_again = start_kernel(wait=False)
    assert refused_again.process.wait(timeout=10) == 1
    assert "Git could not access the copy" in refused_again.log.read_text()
    assert _read_history(offline) == kept.history
    offline.rename(kept.remote)
    restored = start_kernel()
    _assert_read(restored, kept)
    assert _read_history(kept.remote) == kept.history
    assert restored.stop() == 0


def test_a_future_copy_format_leaves_the_data_folder_unpopulated(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    async def keep_future_format() -> Path:
        remote = await repository(tmp_path)
        writer = copy_kernel(tmp_path, tmp_path / "writer")
        await writer.start()
        destination = writer.contributions.of(COPY_DESTINATIONS)["git"].implementation
        snapshot = CopySnapshot(
            uuid4().hex,
            {
                PurePosixPath(FORMAT_FILE): CopyFile(b'{"version": 2}\n'),
                PurePosixPath("settings.json"): CopyFile(b'{"shared":{"kernel.theme":"dark"}}'),
            },
        )
        await destination.keep(str(remote), snapshot, expected=None)
        return remote

    remote = anyio.run(keep_future_format)
    history = _read_history(remote)
    refused = start_kernel("--restore-from", str(remote), wait=False)
    assert refused.process.wait(timeout=10) == 1
    assert "Use a newer Qoqpit" in refused.log.read_text()
    assert not (refused.data / FORMAT_FILE).exists()
    assert not (refused.data / "settings.json").exists()
    assert _read_history(remote) == history


@pytest.mark.parametrize("old_destination_empty", [False, True])
def test_a_different_restore_address_preserves_settings_until_the_user_chooses(
    tmp_path: Path, start_kernel: StartKernel, kept: Kept, *, old_destination_empty: bool
) -> None:
    restored_from = tmp_path / "moved.git"
    shutil.copytree(kept.remote, restored_from)
    old_history = kept.history
    if old_destination_empty:
        anyio.run(git, kept.remote, "update-ref", "-d", BACKUP)
        old_history = []
    restored = start_kernel("--restore-from", str(restored_from), command=_launcher())
    assert _value(restored, BACKUP_KEY) == str(kept.remote)
    restored.call(SETTINGS, {"key": THEME, "value": "light"})
    _wait(lambda: "Choose a backup repository" in restored.log.read_text())
    assert _read_history(kept.remote) == old_history
    assert _read_history(restored_from) == kept.history
    restored.call(SETTINGS, {"key": BACKUP_KEY, "value": str(restored_from)})
    _wait(lambda: len(_read_history(restored_from)) > len(kept.history))
    assert _read_history(kept.remote) == old_history
    assert _read_history(restored_from)[1:] == kept.history
    assert _value(restored, THEME) == "light"
    assert restored.stop() == 0


def _after_push(start_kernel: StartKernel, remote: Path) -> list[str]:
    interrupted = start_kernel(command=_launcher("interrupt-push"))
    interrupted.call(SETTINGS, {"key": THEME, "value": "dark"})
    interrupted.call(SETTINGS, {"key": BACKUP_KEY, "value": str(remote)})
    assert interrupted.process.wait(timeout=10) == -signal.SIGKILL
    current = _read_history(remote)
    assert len(current) == 1
    state = CopyState.read(interrupted.data)
    assert state is not None
    [position] = state.destinations.values()
    assert position.revision is None
    assert position.pending == current[0]
    return current


def test_restart_accepts_the_write_git_already_kept(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    remote = anyio.run(repository, tmp_path)
    accepted = _after_push(start_kernel, remote)
    restarted = start_kernel(command=_launcher())
    assert _value(restarted, THEME) == "dark"
    restarted.call(SETTINGS, {"key": THEME, "value": "light"})
    _wait(lambda: len(_read_history(remote)) > 1)
    assert _read_history(remote)[1:] == accepted
    assert restarted.stop() == 0


def test_restart_refuses_a_later_revision_from_another_writer(
    tmp_path: Path, start_kernel: StartKernel
) -> None:
    remote = anyio.run(repository, tmp_path)
    accepted = _after_push(start_kernel, remote)

    async def advance() -> None:
        writer = tmp_path / "other-writer"
        branch = BACKUP.removeprefix("refs/heads/")
        await git(
            tmp_path, "clone", "--branch", branch, "--single-branch", str(remote), str(writer)
        )
        settings = "data/settings.json"
        (writer / settings).write_text('{"shared":{"kernel.theme":"light"}}')
        await git(writer, "add", settings)
        await git(
            writer,
            "-c",
            "user.name=Other Writer",
            "-c",
            "user.email=other-writer@example.invalid",
            "commit",
            "-m",
            "Change the theme in a later copy",
        )
        await git(writer, "push", "origin", f"HEAD:{BACKUP}")

    anyio.run(advance)
    later = _read_history(remote)
    assert later[1:] == accepted
    assert later[0] != accepted[0]
    before_manifest = anyio.run(git, remote, "show", f"{accepted[0]}:copy.json").stdout
    after_manifest = anyio.run(git, remote, "show", f"{later[0]}:copy.json").stdout
    assert before_manifest == after_manifest
    changes = anyio.run(git, remote, "diff", "--name-only", accepted[0], later[0]).stdout
    assert changes.splitlines() == [b"data/settings.json"]
    restarted = start_kernel(command=_launcher())
    restarted.call(SETTINGS, {"key": THEME, "value": "system"})
    assert _value(restarted, THEME) == "system"
    _wait(lambda: "destination moved" in restarted.log.read_text())
    assert _read_history(remote) == later
    assert restarted.stop() == 0
