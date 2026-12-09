"""A session's folder kept as one full path, taken from its place's home folder as its agent's
terminal takes it: on the local place, where a kernel started from another working folder
reads the same files; on a stand-in remote place; over SSH; for a plain terminal; and for a
record kept with a relative folder, which is settled once."""

import base64
import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.full_folders import FULL_FOLDER
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.places import own_tmux
from tests.sessions import IN_A_TERMINAL, create, refusal
from tests.sessions import running as running_fake
from tests.ssh_place import computer, connected
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio

LIST, READ = "kernel.sessions.files.list", "kernel.sessions.files.read"
OPTIONS = "kernel.sessions.workspaceOptions"


async def names(kernel: Any, id: str) -> list[str]:
    found = await kernel.call(LIST, {"id": id, "folders": [""]})
    return [entry["name"] for entry in found["folders"][0]["entries"]]


async def text(kernel: Any, id: str, path: str) -> str:
    found = await kernel.call(READ, {"id": id, "path": path})
    return base64.b64decode(found["data"]).decode()


async def until_listed(kernel: Any, id: str, name: str) -> None:
    with anyio.fail_after(10):
        while name not in await names(kernel, id):  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.05)


def kept(data: Path) -> list[dict[str, Any]]:
    sessions: list[dict[str, Any]] = json.loads((data / "sessions.json").read_text())["sessions"]
    return sessions


def rewrite(data: Path, folder: str) -> None:
    """Keep every record with `folder`, as a record kept before full paths was."""
    saved = json.loads((data / "sessions.json").read_text())
    for session in saved["sessions"]:
        session["folder"] = folder
        if session.get("launch"):
            session["launch"]["folder"] = folder
    (data / "sessions.json").write_text(json.dumps(saved))


async def test_on_the_local_place_the_agent_and_the_files_use_one_full_path_from_home(
    tmp_path: Path,
) -> None:
    home = Path.home().resolve()
    data, checkout, other = tmp_path / "data", tmp_path / "checkout", tmp_path / "other"
    checkout.mkdir()
    other.mkdir()
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ["sh", "-c", "pwd > where.txt; exec cat"]
    with own_tmux(data), pytest.MonkeyPatch.context() as patched:
        patched.chdir(checkout)
        async with running(data, harness) as (kernel, _place):
            options = await kernel.call(OPTIONS, {"place": "local", "folder": "proby"})
            session = await create(kernel, place="local", folder="proby")
            await until_listed(kernel, session["id"], "where.txt")
            where = await text(kernel, session["id"], "where.txt")
            await kernel.call("kernel.sessions.end", {"id": session["id"]})
        patched.chdir(other)
        async with running(data, FakeHarness()) as (kernel, _place):
            again = await names(kernel, session["id"])
            tilde = await create(kernel, place="local", folder="~/proby")

    assert options == {"worktree": False, "folder": str(home / "proby")}
    assert session["folder"] == tilde["folder"] == str(home / "proby")
    assert where.strip() == str(home / "proby")
    assert again == ["where.txt"]
    assert not (checkout / "proby").exists()
    assert {record["folder"] for record in kept(data)} == {str(home / "proby")}


async def test_a_local_record_kept_with_a_relative_folder_is_read_from_home_and_kept_full(
    tmp_path: Path,
) -> None:
    home = Path.home().resolve()
    (home / "proby").mkdir()
    (home / "proby" / "plan.md").write_text("# Plan\n")
    data, checkout = tmp_path / "data", tmp_path / "checkout"
    checkout.mkdir()
    async with running(data, FakeHarness()) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(home / "proby"))
    rewrite(data, "proby")
    with pytest.MonkeyPatch.context() as patched:
        patched.chdir(checkout)
        async with running(data, FakeHarness()) as (kernel, _place):
            found = await names(kernel, session["id"])
            shown = await kernel.call("kernel.sessions.get", {"id": session["id"]})

    assert found == ["plan.md"]
    assert shown["folder"] == str(home / "proby")
    [record] = kept(data)
    assert (record["folder"], record["launch"]["folder"]) == (str(home / "proby"),) * 2


async def test_a_missing_folder_is_refused_with_its_full_path(tmp_path: Path) -> None:
    gone = Path.home().resolve() / "gone"
    gone.mkdir()
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        session = await create(kernel, place="local", folder="gone")
        gone.rmdir()
        refused = await refusal(kernel, LIST, {"id": session["id"], "folders": [""]})

    assert refused.data == {
        "reason": "the session's folder is not there",
        "id": session["id"],
        "missing": str(gone),
    }


async def test_on_a_stand_in_remote_place_a_folder_is_taken_from_its_home(
    tmp_path: Path,
) -> None:
    place = FakePlace()
    data = tmp_path / "data"
    async with running_fake(data, FakeHarness(), place) as kernel:
        options = await kernel.call(OPTIONS, {"place": "fake", "folder": "~/proby/"})
        relative = await create(kernel, folder="proby")
        tilde = await create(kernel, folder="~")
        full = await create(kernel, folder="/srv/work")
        terminal = await kernel.call(
            "kernel.plainTerminals.start", {"place": "fake", "folder": "notes"}
        )

    assert options == {"worktree": False, "folder": "/fake/home/proby"}
    assert relative["folder"] == "/fake/home/proby"
    assert tilde["folder"] == "/fake/home"
    assert full["folder"] == "/srv/work"
    assert terminal["folder"] == "/fake/home/notes"
    assert [record["folder"] for record in kept(data)] == [
        "/fake/home/proby",
        "/fake/home",
        "/srv/work",
    ]


async def test_a_remote_record_kept_with_a_relative_folder_is_settled_once(
    tmp_path: Path,
) -> None:
    place = FakePlace()
    data = tmp_path / "data"
    async with running_fake(data, FakeHarness(), place) as kernel:
        session = await create(kernel, folder="/fake/home/proby")
    rewrite(data, "proby")
    async with running_fake(data, FakeHarness(), place) as kernel:
        shown = {"folder": "proby"}
        with anyio.fail_after(5):
            while shown["folder"] == "proby":
                shown = await kernel.call("kernel.sessions.get", session)
                await anyio.sleep(0.02)
    settled = [command for command, _ in place.runs if FULL_FOLDER in command]
    async with running_fake(data, FakeHarness(), place) as kernel:
        shown = await kernel.call("kernel.sessions.get", session)

    assert shown["folder"] == "/fake/home/proby"
    assert settled == [("python3", "-I", "-c", FULL_FOLDER, "proby")]
    assert [command for command, _ in place.runs if FULL_FOLDER in command] == settled
    [record] = kept(data)
    assert (record["folder"], record["launch"]["folder"]) == ("/fake/home/proby",) * 2


async def test_a_place_that_cannot_tell_the_full_path_refuses_the_start(
    tmp_path: Path,
) -> None:
    class Silent(FakePlace):
        HOME = "relative"

    async with running_fake(tmp_path / "data", FakeHarness(), Silent()) as kernel:
        refused = await refusal(
            kernel, "kernel.sessions.create", {"harness": "fake", "place": "fake", "folder": "x"}
        )
        listed = await kernel.call("kernel.sessions.list")

    assert refused.data["reason"] == "Fake place could not find the folder x: it gave no full path"
    assert listed["sessions"] == []


async def test_over_ssh_a_folder_is_taken_from_the_places_starting_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    with computer(remote, monkeypatch) as machine:
        home = machine.home.resolve()
        (home / "proby").mkdir()
        (home / "proby" / "plan.md").write_text("# Plan\n")
        async with connected(tmp_path / "data", machine) as (kernel, place):
            kernel.contributions.add(HARNESSES, "test", FakeHarness())
            options = await kernel.call(OPTIONS, {"place": place.id, "folder": "proby"})
            session = await create(kernel, place=place.id, folder="proby")
            tilde = await create(kernel, place=place.id, folder="~/proby")
            found = await names(kernel, session["id"])

    assert options == {"worktree": False, "folder": str(home / "proby")}
    assert session["folder"] == tilde["folder"] == str(home / "proby")
    assert found == ["plan.md"]
