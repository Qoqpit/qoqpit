"""A session's files read on its place: the folder's tree and one file's content, never
anything outside the folder, on the local place, on a place whose commands run as on another
computer, and over SSH."""

import base64
import os
import posixpath
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import session_files
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import CommandResult, PlaceState, PlaceUnreachableError
from qoqpit.kernel.session_files import FILES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.sessions import create, refusal
from tests.sessions import running as running_fake
from tests.ssh_place import computer, connected
from tests.test_session_worktrees import git, sample_repo
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio

LIST, READ = "kernel.sessions.files.list", "kernel.sessions.files.read"
OUTSIDE = "the path is outside the session's folder"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>\n'
NOTES = "Notatki: zażółć gęślą jaźń\n".encode()
ROOT = [
    "build",
    "lib",
    "src",
    ".gitignore",
    "blob.bin",
    "config-link",
    "dangling",
    "docs",
    "drawing.svg",
    "history",
    "ignored.txt",
    "logo.png",
    "main-link.py",
    "notes.txt",
    "outside",
    "paper.pdf",
    "README.md",
]


async def sample(folder: Path) -> Path:
    """A repository with one file of each kind, an ignored file and folder, and links that
    point inside, outside and nowhere; beside it, a secret and a folder outside it."""
    (folder / "project" / "src").mkdir(parents=True)
    project = folder / "project"
    await git(project, "init", "-q", "-b", "main")
    (folder / "secret.txt").write_text("not for the page\n")
    (folder / "elsewhere").mkdir()
    (folder / "elsewhere" / "x.txt").write_text("outside too\n")
    (project / ".gitignore").write_text("ignored.txt\nbuild/\n")
    (project / "README.md").write_text("# Title\n\nSome *text*.\n")
    (project / "notes.txt").write_bytes(NOTES)
    (project / "logo.png").write_bytes(PNG)
    (project / "paper.pdf").write_bytes(PDF)
    (project / "drawing.svg").write_bytes(SVG)
    (project / "blob.bin").write_bytes(b"\x00\x01\x02" * 10)
    (project / "ignored.txt").write_text("ignored\n")
    (project / "build").mkdir()
    (project / "build" / "out.o").write_bytes(b"\x00")
    (project / "src" / "main.py").write_text("print('hello')\n")
    (project / "outside").symlink_to(folder / "secret.txt")
    (project / "docs").symlink_to(folder / "elsewhere", target_is_directory=True)
    (project / "dangling").symlink_to(project / "nowhere")
    (project / "main-link.py").symlink_to(project / "src" / "main.py")
    (project / "lib").symlink_to("src", target_is_directory=True)
    (project / "config-link").symlink_to(".git/config")
    (project / "history").symlink_to(".git", target_is_directory=True)
    return project


async def listing(kernel: Kernel, id: str, *folders: str) -> list[dict[str, Any]]:
    found = await kernel.call(LIST, {"id": id, "folders": list(folders)})
    shown: list[dict[str, Any]] = found["folders"]
    return shown


async def read(kernel: Kernel, id: str, path: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call(READ, {"id": id, "path": path})
    return found


async def reason(kernel: Kernel, method: str, params: dict[str, Any]) -> str:
    found: str = (await refusal(kernel, method, params)).data["reason"]
    return found


async def check_tree(kernel: Kernel, id: str) -> None:
    folders = await listing(kernel, id, "", "src", "lib", "docs", "notes.txt", "no", "history")
    root, src, lib, docs, file, gone, history = folders
    assert [entry["name"] for entry in root["entries"]] == ROOT
    assert not root["truncated"]
    entries = {entry["name"]: entry for entry in root["entries"]}
    kinds = {name: entry["kind"] for name, entry in entries.items() if entry["kind"] != "file"}
    assert kinds == {
        "build": "folder",
        "lib": "folder",
        "src": "folder",
        "config-link": "link",
        "dangling": "link",
        "docs": "link",
        "history": "link",
        "outside": "link",
    }
    assert {name for name, entry in entries.items() if entry["ignored"]} == {
        "build",
        "ignored.txt",
    }
    assert (entries["notes.txt"]["size"], entries["src"]["size"]) == (len(NOTES), None)
    assert entries["outside"]["size"] is None
    assert entries["main-link.py"]["size"] == len("print('hello')\n")
    assert src["entries"] == [
        {
            "name": "main.py",
            "path": "src/main.py",
            "kind": "file",
            "size": 15,
            "modified": src["entries"][0]["modified"],
            "ignored": False,
        }
    ]
    assert [entry["path"] for entry in lib["entries"]] == ["lib/main.py"]
    assert (docs["error"], file["error"], gone["error"]) == ("outside", "missing", "missing")
    assert history["error"] == "outside"
    for folder in ("..", "src/../..", "/etc", ".git", ".git/refs", "src/.git", ".GIT"):
        assert await reason(kernel, LIST, {"id": id, "folders": [folder]}) == OUTSIDE


async def check_boundary(kernel: Kernel, id: str, outside: Path) -> None:
    for path in ("outside", "docs/x.txt", "../secret.txt", str(outside / "secret.txt"), "a\0b"):
        assert await reason(kernel, READ, {"id": id, "path": path}) == OUTSIDE
    versioned = (".git", ".git/config", "src/.git/HEAD", ".GIT/HEAD")
    for path in (*versioned, "config-link", "history/HEAD"):
        assert await reason(kernel, READ, {"id": id, "path": path}) == OUTSIDE
    assert await reason(kernel, READ, {"id": id, "path": "src"}) == "the path is not a file"
    assert await reason(kernel, READ, {"id": id, "path": ""}) == "the path is not a file"
    missing = "there is no such file in the session's folder"
    assert await reason(kernel, READ, {"id": id, "path": "dangling"}) == missing
    assert await reason(kernel, READ, {"id": id, "path": "nothing.txt"}) == missing


async def check_kinds(kernel: Kernel, id: str) -> None:
    shown = {
        path: await read(kernel, id, path)
        for path in ("notes.txt", "README.md", "logo.png", "paper.pdf", "drawing.svg", "blob.bin")
    }
    assert {path: (each["kind"], each["mime"]) for path, each in shown.items()} == {
        "notes.txt": ("text", "text/plain"),
        "README.md": ("text", "text/plain"),
        "logo.png": ("image", "image/png"),
        "paper.pdf": ("pdf", "application/pdf"),
        "drawing.svg": ("image", "image/svg+xml"),
        "blob.bin": ("binary", "application/octet-stream"),
    }
    assert base64.b64decode(shown["notes.txt"]["data"]) == NOTES
    assert base64.b64decode(shown["logo.png"]["data"]) == PNG
    assert base64.b64decode(shown["paper.pdf"]["data"]) == PDF
    assert base64.b64decode(shown["drawing.svg"]["data"]) == SVG
    blob = shown["blob.bin"]
    assert (blob["size"], blob["large"], blob["data"]) == (30, False, None)
    linked = await read(kernel, id, "main-link.py")
    assert linked["path"] == "main-link.py"
    assert base64.b64decode(linked["data"]) == b"print('hello')\n"


async def check_limits(kernel: Kernel, id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_files, "TEXT_LIMIT", len(NOTES) - 1)
    monkeypatch.setattr(session_files, "MEDIA_LIMIT", min(len(PNG), len(PDF)) - 1)
    for path, content in (("notes.txt", NOTES), ("logo.png", PNG), ("paper.pdf", PDF)):
        shown = await read(kernel, id, path)
        assert (shown["size"], shown["large"], shown["data"]) == (len(content), True, None)
    monkeypatch.setattr(session_files, "ENTRY_LIMIT", 3)
    (root,) = await listing(kernel, id, "")
    assert ([entry["name"] for entry in root["entries"]], root["truncated"]) == (ROOT[:3], True)


async def test_a_local_session_shows_its_folder_and_nothing_outside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await sample(tmp_path)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(project))
        await check_tree(kernel, session["id"])
        await check_boundary(kernel, session["id"], tmp_path)
        await check_kinds(kernel, session["id"])
        (project / "added.txt").write_text("new\n")
        (root,) = await listing(kernel, session["id"], "")
        assert "added.txt" in [entry["name"] for entry in root["entries"]]
        await check_limits(kernel, session["id"], monkeypatch)


async def test_a_session_in_a_worktree_shows_the_worktree(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        tree = Path(session["folder"])
        assert tree != repo
        (tree / "only-here.txt").write_text("in the worktree\n")
        (root,) = await listing(kernel, session["id"], "")
        names = [entry["name"] for entry in root["entries"]]
        assert names == [".gitignore", "only-here.txt", "sample.txt"]
        assert (tree / ".git").is_file()
        assert await reason(kernel, READ, {"id": session["id"], "path": ".git"}) == OUTSIDE
        shown = await read(kernel, session["id"], "only-here.txt")
        assert base64.b64decode(shown["data"]) == b"in the worktree\n"


def program() -> dict[str, Any]:
    """The kernel's program for files, its parts loaded without running it."""
    parts: dict[str, Any] = {"__name__": "files"}
    exec(FILES, parts)  # noqa: S102 - the kernel's own program, loaded to test its parts
    return parts


def test_a_link_changed_after_it_was_resolved_is_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "src").mkdir(parents=True)
    (tmp_path / "secret.txt").write_text("secret\n")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "x.txt").write_text("outside\n")
    (root / "src" / "b.txt").write_text("inside\n")
    for name in ("first", "second", "third"):
        (root / name).symlink_to("src/b.txt")
    # Each link was resolved inside; then a name on the way became a link to outside.
    (root / "src" / "a.txt").symlink_to(tmp_path / "secret.txt")
    (root / "moved").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    resolved = {"first": "src/a.txt", "second": "moved/x.txt", "third": "src/b.txt"}
    parts = program()
    assert [parts["located"](str(root), path) for path in (".git/config", "src/.git", "src")] == [
        None,
        None,
        "src",
    ]
    parts["located"] = lambda _root, relative: resolved[posixpath.normpath(relative)]
    with os.scandir(root) as items:
        found = {
            item.name: parts["entry"](str(root), ".", "", item)[0]
            for item in items
            if item.name in resolved
        }
    kinds = {name: (found[name]["kind"], found[name]["size"]) for name in resolved}
    assert kinds == {"first": ("link", None), "second": ("link", None), "third": ("file", 7)}
    for name, code in (("first", 5), ("second", 2)):  # outside; a folder on the way is gone
        with pytest.raises(SystemExit) as refused:
            parts["reading"](str(root), name, 100, 100)
        assert refused.value.code == code
    shown = parts["reading"](str(root), "third", 100, 100)
    assert base64.b64decode(shown["data"]) == b"inside\n"


class ProcessPlace(FakePlace):
    """A place that runs the kernel's program for files as a process of its own, the way
    another computer runs it; its other commands stay the fake's."""

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command[:4]) != ["python3", "-I", "-c", FILES]:
            return await super().run(command, time_limit, folder)
        if not self.reachable.reachable:
            raise PlaceUnreachableError(self.reachable.reason or "the place is unreachable")
        self.runs.append((tuple(command), folder))
        with anyio.fail_after(time_limit):
            done = await anyio.run_process(command, cwd=folder, check=False)
        return CommandResult(done.returncode, done.stdout, done.stderr, timed_out=False)


async def test_a_session_on_another_computer_is_read_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    project = await sample(remote)
    place = ProcessPlace()
    async with running_fake(tmp_path / "data", FakeHarness(), place) as kernel:
        session = await create(kernel, folder=str(project))
        await check_tree(kernel, session["id"])
        await check_boundary(kernel, session["id"], remote)
        await check_kinds(kernel, session["id"])
        await check_limits(kernel, session["id"], monkeypatch)
        assert any(FILES in command for command, _ in place.runs)
        place.reachable = PlaceState(reachable=False, reason="the machine is stopped")
        params = {"id": session["id"], "path": "notes.txt"}
        assert await reason(kernel, READ, params) == "the machine is stopped"
        params = {"id": session["id"], "folders": [""]}
        assert await reason(kernel, LIST, params) == "the machine is stopped"


async def test_a_session_on_an_ssh_computer_is_read_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    with computer(remote, monkeypatch) as machine:
        project = await sample(machine.home)
        async with connected(tmp_path / "data", machine) as (kernel, place):
            kernel.contributions.add(HARNESSES, "test", FakeHarness())
            session = await create(kernel, place=place.id, folder=str(project))
            await check_tree(kernel, session["id"])
            await check_boundary(kernel, session["id"], machine.home)
            await check_kinds(kernel, session["id"])
