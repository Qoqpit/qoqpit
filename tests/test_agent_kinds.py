"""Kinds of agents: the person's own folder, failed files, the list, one kind and the event."""

import json
import os
import tracemalloc
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.agent_kind_list import CHANGED, OWN_FOLDER, AgentKinds
from qoqpit.kernel.agent_kinds import REFERENCE_LIMIT, MarkdownAgentKind
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from tests.plugin_folders import write_guide_examples
from tests.sessions import received

pytestmark = pytest.mark.anyio

GUIDE = Path(__file__).parents[1] / "docs" / "agent-kinds.md"
REVIEWER = "---\nname: Reviewer\ndescription: Reviews.\nuse: Before a merge.\n---\nReview it.\n"


def write(data: Path, name: str, text: str | bytes) -> Path:
    path = data / OWN_FOLDER / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)
    return path


async def next_event(connection: Connection) -> dict[str, Any]:
    with anyio.fail_after(5):
        outgoing = await connection.queue.get()
    assert isinstance(outgoing, str)
    event: dict[str, Any] = json.loads(outgoing)["params"]
    return event


async def kinds(kernel: Kernel) -> dict[str, dict[str, Any]]:
    listed = (await kernel.call("kernel.agentKinds.list"))["agentKinds"]
    return {kind["file"] or kind["id"]: kind for kind in listed}


async def test_a_file_dropped_into_the_persons_folder_is_listed_without_a_restart(
    tmp_path: Path,
) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        before = await kinds(kernel)
        path = write(tmp_path, "reviewer.md", REVIEWER)
        after = await kinds(kernel)

    assert str(path) not in before
    assert after[str(path)] == {
        "id": "reviewer",
        "name": "Reviewer",
        "description": "Reviews.",
        "use": "Before a merge.",
        "harness": None,
        "plugin": None,
        "file": str(path),
        "state": "ready",
        "reason": None,
    }
    assert after["helpful-assistant"]["plugin"] == "basic-agents"


async def test_the_list_is_published_when_a_file_changes_with_no_request(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        connection = Connection()
        await kernel.agent_kinds.refresh()
        kernel.events.subscribe(connection, [CHANGED], None)
        path = write(tmp_path, "reviewer.md", REVIEWER)
        added = await next_event(connection)
        path.unlink()
        gone = await next_event(connection)

    assert "reviewer" in [kind["id"] for kind in added["payload"]["agentKinds"]]
    assert "reviewer" not in [kind["id"] for kind in gone["payload"]["agentKinds"]]


async def test_a_plugin_withdrawing_its_kinds_changes_the_list(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    async with kernel.running():
        connection = Connection()
        await kernel.agent_kinds.refresh()
        kernel.events.subscribe(connection, [CHANGED], None)
        await kernel.call("kernel.plugins.disable", {"id": "basic-agents"})
        await kernel.agent_kinds.refresh()
        await kernel.agent_kinds.refresh()

    events = received(connection)
    assert len(events) == 1
    assert "helpful-assistant" not in [kind["id"] for kind in events[0]["payload"]["agentKinds"]]


@pytest.mark.parametrize(
    ("name", "text", "reason"),
    [
        ("plain.md", "Just text.\n", "no front matter between --- lines"),
        ("open.md", "---\nname: Open\nText.\n", "no front matter between --- lines"),
        ("colour.md", "---\nname: C\ncolour: red\n---\nText.\n", "takes only id, name"),
        ("line.md", "---\nname: C\nnot a field\n---\nText.\n", "takes only id, name"),
        ("nameless.md", "---\ndescription: D\n---\nText.\n", "the front matter has no name"),
        ("empty.md", "---\nname: Empty\n---\n\n", "no instructions after the front matter"),
        ("Odd Name.md", "---\nname: Odd\n---\nText.\n", "'Odd Name' is not an agent kind id"),
        ("bad-id.md", "---\nid: Bad_Id\nname: B\n---\nText.\n", "'Bad_Id' is not an agent kind"),
        ("rig.md", "---\nname: R\nharness: Big Rig\n---\nText.\n", "'Big Rig' is not a harness"),
        ("bytes.md", b"---\nname: B\n---\n\xff\xfe\n", "can't decode"),
    ],
)
async def test_a_broken_file_is_listed_as_failed_and_the_others_work(
    tmp_path: Path, name: str, text: str | bytes, reason: str
) -> None:
    kernel = Kernel(tmp_path)
    path = write(tmp_path, name, text)
    write(tmp_path, "reviewer.md", REVIEWER)
    await kernel.start()

    listed = await kinds(kernel)
    detail = await kernel.call("kernel.agentKinds.get", {"id": listed[str(path)]["id"]})
    with pytest.raises(RpcError) as raised:
        await kernel.call("kernel.agentKinds.instructions", {"id": listed[str(path)]["id"]})
    good = await kernel.call("kernel.agentKinds.instructions", {"id": "reviewer"})

    assert listed[str(path)]["state"] == "failed"
    assert reason in listed[str(path)]["reason"]
    assert str(path) in listed[str(path)]["reason"]
    assert (detail["state"], detail["instructions"], detail["version"]) == ("failed", None, None)
    assert raised.value.code == REFUSED
    assert good == {"text": "Review it.\n"}


async def test_an_id_already_given_fails_the_persons_later_file(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    taken = write(tmp_path, "mine.md", "---\nid: helpful-assistant\nname: Mine\n---\nMine.\n")
    first = write(tmp_path, "a.md", "---\nid: twin\nname: A\n---\nA.\n")
    second = write(tmp_path, "b.md", "---\nid: twin\nname: B\n---\nB.\n")
    await kernel.start()

    listed = await kinds(kernel)

    assert (
        listed[str(taken)]["reason"] == "the id helpful-assistant is already given by basic-agents"
    )
    assert listed[str(first)]["state"] == "ready"
    assert listed[str(second)]["reason"] == f"the id twin is already given by {first}"
    assert (await kernel.call("kernel.agentKinds.instructions", {"id": "twin"}))["text"] == "A.\n"


async def test_a_folder_kind_brings_its_reference_material(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    write_guide_examples(tmp_path / OWN_FOLDER, GUIDE)
    write(tmp_path, "release-notes/.hidden", "left out")
    write(tmp_path, "release-notes/examples/one.txt", "Added: dark mode.")
    await kernel.start()

    detail = await kernel.call("kernel.agentKinds.get", {"id": "release-notes"})
    reviewer = await kernel.call("kernel.agentKinds.get", {"id": "reviewer"})

    assert detail["state"] == "ready"
    assert detail["files"] == ["examples/one.txt", "style.md"]
    assert detail["instructions"].startswith("Write the release notes")
    assert len(detail["version"]) == 64
    assert (reviewer["state"], reviewer["files"]) == ("ready", [])


async def test_a_new_version_comes_with_a_changed_reference_file(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    write(tmp_path, "notes/AGENT.md", "---\nname: Notes\n---\nTake notes.\n")
    style = write(tmp_path, "notes/style.md", "Short.")
    await kernel.start()

    before = await kernel.call("kernel.agentKinds.get", {"id": "notes"})
    style.write_text("Long.")
    os.utime(style, ns=(1, 1))
    after = await kernel.call("kernel.agentKinds.get", {"id": "notes"})

    assert before["instructions"] == after["instructions"]
    assert before["version"] != after["version"]


@pytest.mark.parametrize(
    ("first", "second", "state"), [(600_000, 400_000, "ready"), (600_000, 400_001, "failed")]
)
async def test_reference_material_up_to_the_limit_in_all_is_taken(
    tmp_path: Path, first: int, second: int, state: str
) -> None:
    assert first + second - REFERENCE_LIMIT in (0, 1)
    kernel = Kernel(tmp_path)
    write(tmp_path, "big/AGENT.md", "---\nname: Big\n---\nRead it all.\n")
    write(tmp_path, "big/a.bin", b"a" * first)
    write(tmp_path, "big/b.bin", b"b" * second)
    await kernel.start()

    detail = await kernel.call("kernel.agentKinds.get", {"id": "big"})

    assert detail["state"] == state
    if state == "failed":
        assert f"more than {REFERENCE_LIMIT} bytes of reference files" in detail["reason"]
    else:
        assert detail["files"] == ["a.bin", "b.bin"]


def test_a_huge_reference_file_is_refused_without_being_read_whole(tmp_path: Path) -> None:
    path = write(tmp_path, "huge/AGENT.md", "---\nname: Huge\n---\nRead it.\n")
    with (path.parent / "disk.img").open("wb") as huge:
        huge.truncate(1 << 40)
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match=f"more than {REFERENCE_LIMIT} bytes"):
            MarkdownAgentKind.read(path)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 3 * REFERENCE_LIMIT


def test_a_reference_file_leading_outside_the_folder_fails_the_kind(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("not for the agent")
    path = write(tmp_path, "linked/AGENT.md", "---\nname: Linked\n---\nRead.\n")
    (path.parent / "secret.txt").symlink_to(secret)

    with pytest.raises(ValueError, match="leads outside the kind's folder"):
        MarkdownAgentKind.read(path)


async def test_an_unknown_kind_is_invalid_params() -> None:
    kernel = Kernel()
    await kernel.start()

    with pytest.raises(RpcError) as raised:
        await kernel.call("kernel.agentKinds.get", {"id": "nobody"})

    assert raised.value.code == INVALID_PARAMS
    assert (await kinds(kernel)).keys() == {
        "helpful-assistant",
        "issue-analyst",
        "qoqpit-engineer",
    }


async def test_an_unreadable_folder_is_logged_and_followed_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class Unreadable(AgentKinds):
        async def refresh(self) -> list[Any]:
            raise PermissionError("no access")

    kernel = Kernel(tmp_path)
    kinds = Unreadable(tmp_path, kernel.contributions, kernel.events.publish)
    with anyio.move_on_after(0.2):
        await kinds.watch(interval=0.05)

    assert "could not be read: no access" in caplog.text
