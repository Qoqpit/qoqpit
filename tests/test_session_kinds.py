"""Sessions in a kind of agent: the instructions and files they start and resume with."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import answer_lengths, message_envelopes, notes, page_command_records
from qoqpit.kernel.agent_kind_list import OWN_FOLDER
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Launch, LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.kernel.session_kinds import VERSIONS, kind_launch
from qoqpit.kernel.session_records import SESSIONS_FILE
from qoqpit.testing.fake_harness import Ends, FakeHarness
from qoqpit.testing.places import FakePlace
from tests.messages import place as local_place
from tests.sessions import IN_A_TERMINAL, create, refusal, running

pytestmark = pytest.mark.anyio

ANALYST = "---\nname: Analyst\nharness: other\n---\nFind what is really going on.\n"
GUIDE = (
    f"\n\n{message_envelopes.INSTRUCTIONS}\n\n{page_command_records.INSTRUCTIONS}"
    f"\n\n{answer_lengths.RULES}"
)
"""What a session in a place other than the local one is told of its two commands."""


class Noting(FakeHarness):
    """A fake harness that keeps every launch request."""

    def __init__(self, id: str = "fake") -> None:
        super().__init__(id=id, capabilities=IN_A_TERMINAL)
        self.requests: list[LaunchRequest] = []

    async def launch(self, request: LaunchRequest, place: Place) -> Launch:
        self.requests.append(request)
        return await super().launch(request, place)


def write_analyst(data: Path, instructions: str = "Find what is really going on.") -> None:
    folder = data / OWN_FOLDER / "analyst"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "AGENT.md").write_text(f"---\nname: Analyst\n---\n{instructions}\n")
    (folder / "checklist.md").write_text("1. Read the logs.")


def handed(place: FakePlace, session: str) -> dict[str, bytes]:
    prefix = f"{place.LAUNCHES}/{kind_launch(session)}/"
    return {k.removeprefix(prefix): f.data for k, f in place.files.items() if k.startswith(prefix)}


async def end_agent(harness: FakeHarness, place: FakePlace, session: dict[str, Any]) -> None:
    harness.session(session["id"]).play(Ends())
    await place.end(session["terminal"])
    await anyio.wait_all_tasks_blocked()


async def test_a_session_in_a_kind_starts_with_its_instructions_and_files(tmp_path: Path) -> None:
    harness, place = Noting(), FakePlace()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel, kind="analyst")
        files = handed(place, session["id"])

    request = harness.requests[0]
    assert request.instructions == f"Find what is really going on.\n{GUIDE}"
    assert request.kind_folder == f"{place.LAUNCHES}/{kind_launch(session['id'])}"
    assert files == {
        "instructions.md": f"Find what is really going on.\n{GUIDE}".encode(),
        "reference/checklist.md": b"1. Read the logs.",
    }
    assert session["kind"] == "analyst"
    assert len(session["kindVersion"]) == 64
    assert not any(path.endswith("/qoqpit-note") for path in place.files)
    assert any(path.endswith("/qoqpit-message") for path in place.files)
    assert any(path.endswith("/qoqpit-page") for path in place.files)


async def test_the_helpful_assistant_starts_with_its_instructions_and_reference(
    tmp_path: Path,
) -> None:
    harness, place = Noting(), FakePlace()
    folder = BUILT_IN / "basic-agents" / "agents" / "helpful-assistant"
    async with running(tmp_path, harness, place) as kernel:
        listed = (await kernel.call("kernel.agentKinds.list"))["agentKinds"]
        session = await create(kernel, kind="helpful-assistant")
        kept = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})
        files = handed(place, session["id"])

    kind = next(kind for kind in listed if kind["id"] == "helpful-assistant")
    assert kind["name"] == "Helpful assistant"
    assert (kind["plugin"], kind["harness"]) == ("basic-agents", None)
    assert kept["text"].startswith("You are a helpful assistant working for one person.")
    assert "`reporting.md` in your reference material" in kept["text"]
    assert kept["files"] == ["reporting.md"]
    assert harness.requests[0].instructions == f"{kept['text']}{GUIDE}"
    assert files == {
        "instructions.md": f"{kept['text']}{GUIDE}".encode(),
        "reference/reporting.md": (folder / "reporting.md").read_bytes(),
    }


async def test_the_qoqpit_engineer_starts_with_its_instructions_and_reference(
    tmp_path: Path,
) -> None:
    harness, place = Noting(), FakePlace()
    folder = BUILT_IN / "basic-agents" / "agents" / "qoqpit-engineer"
    reference = sorted(p.name for p in folder.iterdir() if p.name != "AGENT.md")
    async with running(tmp_path, harness, place) as kernel:
        listed = (await kernel.call("kernel.agentKinds.list"))["agentKinds"]
        session = await create(kernel, kind="qoqpit-engineer")
        kept = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})
        files = handed(place, session["id"])

    kind = next(kind for kind in listed if kind["id"] == "qoqpit-engineer")
    assert (kind["name"], kind["icon"], kind["state"]) == ("Qoqpit engineer", "wrench", "ready")
    assert kind["use"] == "When Qoqpit itself misbehaves, or should change."
    assert (kind["plugin"], kind["harness"]) == ("basic-agents", None)
    assert "kernel.whereabouts" in kept["text"]
    assert all(f"`{name}`" in kept["text"] for name in reference)
    assert kept["files"] == reference
    assert harness.requests[0].instructions == f"{kept['text']}{GUIDE}"
    assert files == {
        "instructions.md": f"{kept['text']}{GUIDE}".encode(),
        **{f"reference/{name}": (folder / name).read_bytes() for name in reference},
    }


@pytest.mark.parametrize("kind", ["helpful-assistant", "analyst", None])
async def test_a_session_with_commands_gets_their_instructions(
    tmp_path: Path, kind: str | None
) -> None:
    harness, place = Noting(), local_place()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        params = {} if kind is None else {"kind": kind}
        session = await create(kernel, place=place.id, **params)
        kept = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})
        authored = (
            None
            if kind is None
            else (await kernel.call("kernel.agentKinds.instructions", {"id": kind}))["text"]
        )

    request = harness.requests[0]
    text = request.instructions
    assert text is not None
    assert notes.INSTRUCTIONS in text
    assert page_command_records.INSTRUCTIONS in text
    assert text.index(notes.INSTRUCTIONS) < text.index(page_command_records.INSTRUCTIONS)
    assert "You can write first" in text
    assert '`"$QOQPIT_MESSAGES/qoqpit-message" peers`' in text
    assert '`"$QOQPIT_MESSAGES/qoqpit-message" send ' in text
    assert '`"$QOQPIT_MESSAGES/qoqpit-message" --help`' in text
    if authored is not None:
        assert text.startswith(f"{authored}\n\n")
        assert "qoqpit-message" not in authored
    assert kept["text"] == authored
    files = handed(place, session["id"])
    if kind is None:
        assert request.kind_folder is None
        assert files == {}
    else:
        assert request.kind_folder == f"{place.LAUNCHES}/{kind_launch(session['id'])}"
        assert files["instructions.md"].decode() == text
    if kind == "analyst":
        assert files["reference/checklist.md"] == b"1. Read the logs."
    assert any(path.endswith(f"/{notes.COMMAND}") for path in place.files)
    assert any(path.endswith(f"/{message_envelopes.COMMAND}") for path in place.files)
    assert any(path.endswith(f"/{page_command_records.COMMAND}") for path in place.files)


@pytest.mark.parametrize("kind", ["analyst", None])
@pytest.mark.parametrize(
    "commands",
    [
        ("qoqpit-note", "qoqpit-message", "qoqpit-page"),
        ("qoqpit-note",),
        ("qoqpit-message",),
        ("qoqpit-page",),
        (),
    ],
)
async def test_resume_keeps_the_original_command_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str | None, commands: tuple[str, ...]
) -> None:
    harness, place = Noting(), local_place()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        for command in kernel.messages.commands.keys() - set(commands):
            del kernel.messages.commands[command]
        params = {} if kind is None else {"kind": kind}
        session = await create(kernel, place=place.id, **params)
        await end_agent(harness, place, session)
    if not commands:
        file = tmp_path / SESSIONS_FILE
        content = json.loads(file.read_text())
        content["sessions"][0].pop("commandInstructions")
        file.write_text(json.dumps(content))
    monkeypatch.setattr(notes, "INSTRUCTIONS", "Updated guidance.")
    write_analyst(tmp_path, "Something else entirely.")

    async with running(tmp_path, harness, place) as kernel:
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})

    assert resumed["state"] == "idle"
    initial, later = harness.requests
    assert later.instructions == initial.instructions
    for command in ("qoqpit-note", "qoqpit-message", "qoqpit-page"):
        assert (command in (later.instructions or "")) == (command in commands)


async def test_a_resumed_session_keeps_the_instructions_it_started_with(tmp_path: Path) -> None:
    harness, place = Noting(), FakePlace()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel, kind="analyst")
        before = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})
        await end_agent(harness, place, session)
    write_analyst(tmp_path, "Something else entirely.")
    (tmp_path / OWN_FOLDER / "analyst" / "checklist.md").unlink()
    place.files.clear()

    async with running(tmp_path, harness, place) as kernel:
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})
        after = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})
        current = await kernel.call("kernel.agentKinds.instructions", {"id": "analyst"})
        files = handed(place, session["id"])

    assert resumed["state"] == "idle"
    assert resumed["kindVersion"] == session["kindVersion"]
    assert after == before
    assert before == {
        "kind": "analyst",
        "version": session["kindVersion"],
        "text": "Find what is really going on.\n",
        "files": ["checklist.md"],
    }
    assert current == {"text": "Something else entirely.\n"}
    assert harness.requests[-1].instructions == f"Find what is really going on.\n{GUIDE}"
    assert harness.requests[-1].resume == resumed["conversation"]
    assert files["reference/checklist.md"] == b"1. Read the logs."


async def test_a_session_resumes_after_its_kind_is_removed(tmp_path: Path) -> None:
    harness, place = Noting(), FakePlace()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel, kind="analyst")
        await end_agent(harness, place, session)
        for path in (tmp_path / OWN_FOLDER / "analyst").iterdir():
            path.unlink()
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})

    assert resumed["state"] == "idle"
    assert harness.requests[-1].instructions == f"Find what is really going on.\n{GUIDE}"


async def test_a_resume_without_the_kept_version_is_refused(tmp_path: Path) -> None:
    harness, place = Noting(), FakePlace()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel, kind="analyst")
        await end_agent(harness, place, session)
    (tmp_path / VERSIONS / f"{session['kindVersion']}.json").unlink()

    async with running(tmp_path, harness, place) as kernel:
        error = await refusal(kernel, "kernel.sessions.resume", {"id": session["id"]})
        shown = await refusal(kernel, "kernel.sessions.instructions", {"id": session["id"]})

    gone = "the instructions of analyst it started with are gone"
    assert error.data["reason"] == f"the agent did not start: {gone}"
    assert shown.data["reason"] == gone


async def test_a_record_kept_before_versions_resumes_with_its_kind_as_it_is(
    tmp_path: Path,
) -> None:
    harness, place = Noting(), FakePlace()
    async with running(tmp_path, harness, place) as kernel:
        session = await create(kernel, kind="helpful-assistant")
        await end_agent(harness, place, session)
    file = tmp_path / SESSIONS_FILE
    content = json.loads(file.read_text())
    content["sessions"][0].pop("kindVersion")
    file.write_text(json.dumps(content))

    async with running(tmp_path, harness, place) as kernel:
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})
        instructions = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})

    assert resumed["kindVersion"] is None
    assert instructions["version"] == session["kindVersion"]
    assert harness.requests[-1].instructions == f"{instructions['text']}{GUIDE}"


async def test_the_kinds_harness_is_used_unless_one_is_named(tmp_path: Path) -> None:
    fake, other, place = Noting(), Noting("other"), FakePlace()
    (tmp_path / OWN_FOLDER).mkdir()
    (tmp_path / OWN_FOLDER / "analyst.md").write_text(ANALYST)
    params = {"place": "fake", "folder": "/work", "kind": "analyst"}
    async with running(tmp_path, fake, place) as kernel:
        kernel.contributions.add(HARNESSES, "test", other)
        own = await kernel.call("kernel.sessions.create", params)
        named = await kernel.call("kernel.sessions.create", params | {"harness": "fake"})
        error = await refusal(
            kernel,
            "kernel.sessions.create",
            {"place": "fake", "folder": "/", "kind": "helpful-assistant"},
        )

    assert (own["harness"], named["harness"]) == ("other", "fake")
    assert (len(other.requests), len(fake.requests)) == (1, 1)
    assert error.code == INVALID_PARAMS
    assert error.message == "No harness: name one, or a kind that names one"


async def test_a_session_without_a_kind_has_no_instructions() -> None:
    harness = Noting()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        instructions = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})

    assert instructions == {"kind": None, "version": None, "text": None, "files": []}
    assert harness.requests[0].kind_folder is None
    assert session["kindVersion"] is None


async def test_a_failed_kind_is_refused_for_a_new_session(tmp_path: Path) -> None:
    (tmp_path / OWN_FOLDER).mkdir()
    (tmp_path / OWN_FOLDER / "broken.md").write_text("no header\n")
    async with running(tmp_path, Noting(), FakePlace()) as kernel:
        error = await refusal(kernel, "kernel.sessions.create", {"kind": "broken"} | FOLDER)

    assert error.code == REFUSED
    assert error.data["reason"].startswith("the agent kind broken failed: ")


FOLDER = {"harness": "fake", "place": "fake", "folder": "/work"}
WHERE = {"place": "fake", "folder": "/work"}


async def test_a_failed_start_leaves_no_files_in_the_place_nor_a_kept_version(
    tmp_path: Path,
) -> None:
    class Failing(Noting):
        async def launch(self, request: LaunchRequest, place: Place) -> Launch:
            await place.prepare(request.session, {"settings.json": b"{}"})
            raise ValueError("the program is missing")

    place = FakePlace()
    write_analyst(tmp_path)
    async with running(tmp_path, Failing(), place) as kernel:
        error = await refusal(kernel, "kernel.sessions.create", {"kind": "analyst"} | FOLDER)

    assert error.data["reason"] == "the agent did not start: the program is missing"
    assert place.files == {}
    assert list((tmp_path / VERSIONS).iterdir()) == []


async def test_ending_discards_the_kinds_folder_and_removing_forgets_the_version(
    tmp_path: Path,
) -> None:
    harness, place = Noting(), FakePlace()
    write_analyst(tmp_path)
    async with running(tmp_path, harness, place) as kernel:
        first = await create(kernel, kind="analyst")
        second = await create(kernel, kind="analyst")
        version = tmp_path / VERSIONS / f"{first['kindVersion']}.json"
        for session in (first, second):
            await kernel.call("kernel.sessions.end", {"id": session["id"]})
        files_left = dict(place.files)
        await kernel.call("kernel.sessions.remove", {"id": first["id"]})
        kept_while_shared = version.exists()
        await kernel.call("kernel.sessions.remove", {"id": second["id"]})

    assert first["kindVersion"] == second["kindVersion"]
    assert files_left == {}
    assert kept_while_shared
    assert not version.exists()


async def test_a_kernel_without_data_keeps_versions_in_memory() -> None:
    harness, place = Noting(), FakePlace()
    async with running(None, harness, place) as kernel:
        session = await create(kernel, kind="helpful-assistant")
        await end_agent(harness, place, session)
        await kernel.call("kernel.plugins.disable", {"id": "basic-agents"})
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})
        await kernel.call("kernel.sessions.end", {"id": session["id"]})
        await kernel.call("kernel.sessions.remove", {"id": session["id"]})

    assert resumed["state"] == "idle"
    assert harness.requests[-1].instructions == harness.requests[0].instructions


async def test_two_kinds_with_the_same_content_keep_their_own_ids(tmp_path: Path) -> None:
    fake, other, place = Noting(), Noting("other"), FakePlace()
    for id, harness in (("alpha", "other"), ("beta", "fake")):
        folder = tmp_path / OWN_FOLDER / id
        folder.mkdir(parents=True)
        (folder / "AGENT.md").write_text(f"---\nname: {id}\nharness: {harness}\n---\nSame.\n")
        (folder / "notes.md").write_text("Same notes.")

    async def shown(kernel: Kernel, *sessions: dict[str, Any]) -> list[tuple[str, str, str]]:
        seen = []
        for session in sessions:
            got = await kernel.call("kernel.sessions.get", {"id": session["id"]})
            told = await kernel.call("kernel.sessions.instructions", {"id": session["id"]})
            seen.append((got["kind"], told["kind"], got["harness"]))
        return seen

    async with running(tmp_path, fake, place) as kernel:
        kernel.contributions.add(HARNESSES, "test", other)
        a = await kernel.call("kernel.sessions.create", {"kind": "alpha"} | WHERE)
        b = await kernel.call("kernel.sessions.create", {"kind": "beta"} | WHERE)
        before = await shown(kernel, a, b)
        await end_agent(other, place, a)
    async with running(tmp_path, fake, place) as kernel:
        kernel.contributions.add(HARNESSES, "test", other)
        after = await shown(kernel, a, b)
        await kernel.call("kernel.sessions.end", {"id": b["id"]})
        await kernel.call("kernel.sessions.remove", {"id": b["id"]})
        resumed = await kernel.call("kernel.sessions.resume", {"id": a["id"]})
        left = await shown(kernel, a)

    assert a["kindVersion"] == b["kindVersion"]
    assert before == after == [("alpha", "alpha", "other"), ("beta", "beta", "fake")]
    assert left == [("alpha", "alpha", "other")]
    assert (resumed["state"], resumed["harness"]) == ("idle", "other")
    assert other.requests[-1].instructions == f"Same.\n{GUIDE}"
    assert handed(place, a["id"])["reference/notes.md"] == b"Same notes."
