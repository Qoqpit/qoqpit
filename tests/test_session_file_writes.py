"""A text file of a session written by the person on its place: in place, only inside the
session's folder and only while it has not changed since it was read, on the local place, on
a place whose commands run as on another computer, and over SSH."""

import base64
import os
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel import session_files
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import PlaceState, launch_files
from qoqpit.testing.fake_harness import FakeHarness
from tests.sessions import create, refusal
from tests.sessions import running as running_fake
from tests.ssh_place import computer, connected
from tests.test_session_files import NOTES, OUTSIDE, ProcessPlace, read, reason, sample
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio

WRITE = "kernel.sessions.files.write"
CHANGED = "the file changed on disk since it was read"
NOT_TEXT = "the file is not text that can be edited"


async def write(kernel: Kernel, id: str, path: str, text: str, base: int) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call(
        WRITE, {"id": id, "path": path, "text": text, "base": base}
    )
    return found


async def modified(kernel: Kernel, id: str, path: str) -> int:
    found: int = (await read(kernel, id, path))["modified"]
    return found


async def check_written(kernel: Kernel, id: str, project: Path) -> None:
    notes = project / "notes.txt"
    notes.chmod(0o640)
    base = await modified(kernel, id, "notes.txt")
    written = await write(kernel, id, "notes.txt", "Nowe: źdźbło\n", base)
    assert notes.read_text() == "Nowe: źdźbło\n"
    assert written == {
        "path": "notes.txt",
        "size": len("Nowe: źdźbło\n".encode()),
        "modified": notes.stat().st_mtime_ns,
    }
    assert notes.stat().st_mode & 0o777 == 0o640
    shown = await read(kernel, id, "notes.txt")
    assert base64.b64decode(shown["data"]).decode() == "Nowe: źdźbło\n"
    # The next save is based on what the last one gave back.
    await write(kernel, id, "notes.txt", "", written["modified"])
    assert notes.read_bytes() == b""
    # Through a link that stays inside, its target is written and the link kept.
    base = await modified(kernel, id, "main-link.py")
    await write(kernel, id, "main-link.py", "print('edited')\n", base)
    assert (project / "src" / "main.py").read_text() == "print('edited')\n"
    assert (project / "main-link.py").is_symlink()


async def check_conflict(kernel: Kernel, id: str, project: Path) -> None:
    readme = project / "README.md"
    base = await modified(kernel, id, "README.md")
    readme.write_text("# Written by the agent\n")
    os.utime(readme, ns=(base + 5_000_000_000, base + 5_000_000_000))
    params = {"id": id, "path": "README.md", "text": "mine", "base": base}
    refused = await refusal(kernel, WRITE, params)
    assert refused.data["reason"] == CHANGED
    assert refused.data["modified"] == readme.stat().st_mtime_ns
    assert readme.read_text() == "# Written by the agent\n"
    # Keep mine: written over the newer file, based on what the refusal said.
    await write(kernel, id, "README.md", "mine\n", refused.data["modified"])
    assert readme.read_text() == "mine\n"


async def check_refusals(kernel: Kernel, id: str, project: Path, outside: Path) -> None:
    secret = (outside / "secret.txt").read_bytes()

    async def refused(path: str, base: int = 1) -> str:
        return await reason(kernel, WRITE, {"id": id, "path": path, "text": "x", "base": base})

    for path in ("outside", "docs/x.txt", "../secret.txt", str(outside / "secret.txt"), "a\0b"):
        assert await refused(path) == OUTSIDE
    for path in (".git/config", "src/.git/HEAD", ".GIT/HEAD", "config-link", "history/HEAD"):
        assert await refused(path) == OUTSIDE
    assert (outside / "secret.txt").read_bytes() == secret
    assert (outside / "elsewhere" / "x.txt").read_text() == "outside too\n"
    assert await refused("src") == "the path is not a file"
    assert await refused("") == "the path is not a file"
    missing = "there is no such file in the session's folder"
    assert await refused("nothing.txt") == missing
    assert await refused("dangling") == missing
    assert not (project / "nothing.txt").exists()
    for path in ("logo.png", "paper.pdf", "drawing.svg", "blob.bin"):
        before = (project / path).read_bytes()
        assert await refused(path, await modified(kernel, id, path)) == NOT_TEXT
        assert (project / path).read_bytes() == before


async def check_limits(
    kernel: Kernel, id: str, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "notes.txt").write_bytes(NOTES)
    base = await modified(kernel, id, "notes.txt")
    with monkeypatch.context() as patched:
        patched.setattr(session_files, "TEXT_LIMIT", len(NOTES) - 1)
        params = {"id": id, "path": "notes.txt", "text": "short", "base": base}
        assert await reason(kernel, WRITE, params) == NOT_TEXT
        params = {"id": id, "path": "notes.txt", "text": "x" * len(NOTES), "base": base}
        assert await reason(kernel, WRITE, params) == "the text is too large to be written"
    assert (project / "notes.txt").read_bytes() == NOTES


async def check_unwritable(kernel: Kernel, id: str, project: Path) -> None:
    if os.geteuid() == 0:
        return  # the superuser writes a file its mode refuses
    locked = project / "locked.txt"
    locked.write_text("locked\n")
    locked.chmod(0o444)
    base = await modified(kernel, id, "locked.txt")
    params = {"id": id, "path": "locked.txt", "text": "x", "base": base}
    assert await reason(kernel, WRITE, params) == "the computer does not let this file be written"
    assert locked.read_text() == "locked\n"


async def check_all(
    kernel: Kernel, id: str, project: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await check_written(kernel, id, project)
    await check_conflict(kernel, id, project)
    await check_refusals(kernel, id, project, outside)
    await check_limits(kernel, id, project, monkeypatch)
    await check_unwritable(kernel, id, project)


async def test_a_local_session_writes_a_text_file_in_its_folder_and_nothing_outside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await sample(tmp_path)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(project))
        await check_all(kernel, session["id"], project, tmp_path, monkeypatch)
    assert not list((tmp_path / "data").rglob("edit-*"))


class StagingPlace(ProcessPlace):
    """A place that runs the kernel's program for files as a process of its own and keeps the
    files of a launch in a folder of its own, as another computer does."""

    def __init__(self, launches: Path) -> None:
        super().__init__()
        self.launches = launches
        self.prepared: list[str] = []

    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        checked = launch_files(launch, files, executable)
        folder = self.launches / launch
        folder.mkdir(parents=True)
        for relative, (data, _mode) in checked.items():
            (folder / relative).write_bytes(data)
        self.prepared.append(launch)
        return str(folder)

    async def discard(self, launch: str) -> None:
        for file in (self.launches / launch).iterdir():
            file.unlink()
        (self.launches / launch).rmdir()


async def test_a_session_on_another_computer_writes_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    project = await sample(remote)
    (tmp_path / "launches").mkdir()
    place = StagingPlace(tmp_path / "launches")
    async with running_fake(tmp_path / "data", FakeHarness(), place) as kernel:
        session = await create(kernel, folder=str(project))
        await check_all(kernel, session["id"], project, remote, monkeypatch)
        assert place.prepared
        # Only the session's message folders stay there while it runs (message_relay.py).
        left = {path.name for path in (tmp_path / "launches").iterdir()}
        assert left == {f"{session['id']}-{part}" for part in ("messages", "outbox", "answers")}
        base = await modified(kernel, session["id"], "README.md")
        place.reachable = PlaceState(reachable=False, reason="the machine is stopped")
        params = {"id": session["id"], "path": "README.md", "text": "x", "base": base}
        assert await reason(kernel, WRITE, params) == "the machine is stopped"


async def test_a_session_on_an_ssh_computer_writes_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    with computer(remote, monkeypatch) as machine:
        project = await sample(machine.home)
        async with connected(tmp_path / "data", machine) as (kernel, place):
            kernel.contributions.add(HARNESSES, "test", FakeHarness())
            session = await create(kernel, place=place.id, folder=str(project))
            await check_all(kernel, session["id"], project, machine.home, monkeypatch)
