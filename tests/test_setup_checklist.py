"""The set-up checklist (`kernel.setup.list`): the line of each kind of part (a harness, a
place, the data copy and a plugin's own) in each state, worded from what the part reports;
reading it calls no program, runs nothing in a place, wakes no machine and writes nothing;
and the warning sign by Settings lists a broken line but not one only missing."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import setup_methods
from qoqpit.kernel.data_copy import CopyStatus
from qoqpit.kernel.harness_setup import HarnessSetup, harness_line
from qoqpit.kernel.place_lifecycle import MachineState
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.kernel.setup_lines import (
    SETUP,
    SetupButton,
    SetupLine,
    copy_line,
    place_line,
    unused_place,
)
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_lifecycle import FakeManagedPlace
from qoqpit.testing.places import FakePlace
from tests.sessions import running

GUIDE = "https://example.com/guide"
HOW: dict[str, Any] = {"install": "Install it.", "sign_in": "Sign in.", "help": GUIDE}
NOW = datetime(2026, 12, 8, 15, 30, tzinfo=UTC)


def told(line: SetupLine) -> tuple[str, str, str | None]:
    return line.state, line.reason, line.todo


def test_a_harness_line_says_ready_missing_broken_or_unknown_from_what_it_found() -> None:
    def line(found: HarnessSetup | None) -> SetupLine:
        return harness_line("tool", "Tool", found)

    ready = line(HarnessSetup(installed=True, version="2.1.337", login=True, **HOW))
    absent = line(HarnessSetup(installed=False, **HOW))
    traced = line(
        HarnessSetup(installed=True, version="2.1.337", login=True, trace="TOKEN is set", **HOW)
    )
    signed_out = line(HarnessSetup(installed=True, login=False, **HOW))
    broken = line(HarnessSetup(installed=True, problem="/bin/tool cannot be run.", **HOW))
    no_login = line(HarnessSetup(installed=True, version="1.0.121", unknown="it is kept apart."))
    no_program = line(HarnessSetup(installed=None, unknown="the program is not looked for."))

    assert (ready.id, ready.title, ready.button) == ("harness.tool", "Tool", None)
    assert told(ready) == (
        "ready",
        (
            "Installed, version 2.1.337; a login is set up. "
            "Whether it is still valid is not checked here; a session shows it."
        ),
        None,
    )
    assert traced.reason == (
        "Installed, version 2.1.337; a login is set up (TOKEN is set). "
        "Whether it is still valid is not checked here; a session shows it."
    )
    assert told(absent) == ("missing", "Not installed on this computer.", "Install it.")
    assert absent.button == SetupButton(label="Open the guide", url=GUIDE)
    assert told(signed_out) == (
        "missing",
        "Installed, version unknown; no login is set up on this computer.",
        "Sign in.",
    )
    assert told(broken) == ("broken", "/bin/tool cannot be run.", "Install it.")
    assert told(no_login) == (
        "unknown",
        "Installed, version 1.0.121; whether a login is set up is not known: it is kept apart.",
        None,
    )
    assert told(no_program) == (
        "unknown",
        "Whether it is installed is not known: the program is not looked for.",
        None,
    )
    assert told(line(None)) == ("unknown", "Tool does not say whether it is ready.", None)


def test_a_place_line_is_ready_broken_missing_while_unused_or_unknown_while_stopped() -> None:
    def machine(phase: Any) -> MachineState:
        return MachineState(phase=phase, since=NOW, protected=False)

    ready = place_line("lab", "Lab", PlaceState(reachable=True), None, "ssh-place")
    lost = PlaceState(reachable=False, reason="no route to host.")
    broken = place_line("lab", "Lab", lost, machine("running"), "ssh-place")
    stopped = place_line("cloud", "Cloud", None, machine("stopped"), "ona-place")

    assert (ready.id, *told(ready), ready.button) == (
        "place.lab",
        "ready",
        "Reachable.",
        None,
        None,
    )
    assert told(broken) == (
        "broken",
        "Cannot be reached: no route to host.",
        "Check its machine and its connection, then check again.",
    )
    assert broken.button == SetupButton(label="Open its settings", page="ssh-place")
    assert told(unused_place(broken)) == (
        "missing",
        "Not available: no route to host.",
        "Needed only to work there; nothing uses it now.",
    )
    assert unused_place(ready) == ready
    assert told(stopped) == (
        "unknown",
        "Its machine is stopped, and checking does not wake it.",
        "It is checked again once its machine runs.",
    )


def test_the_copy_line_is_missing_broken_unknown_until_the_first_copy_or_ready() -> None:
    def status(**given: Any) -> CopyStatus:
        fields = {"configured": True, "last_success": None, "last_failure": None}
        return CopyStatus(secrets_included=None, omitted=[], **(fields | given))

    unset = copy_line(status(configured=False))
    failed = copy_line(status(last_success=NOW, last_failure="the destination refused it."))
    waiting = copy_line(status())
    copied = copy_line(status(last_success=NOW))

    assert (unset.id, unset.title) == ("copy", "Copy of the data outside this computer")
    assert told(unset) == (
        "missing",
        "No copy is kept: what Qoqpit keeps is only on this computer.",
        "Name a Git repository for the copy in Backups.",
    )
    assert unset.button == SetupButton(label="Open Backups", page="backups")
    assert told(failed)[:2] == ("broken", "The last copy failed: the destination refused it.")
    assert told(waiting)[:2] == ("unknown", "Set up, but no copy has been made yet.")
    assert told(copied) == ("ready", "Copied last on 2026-12-08 at 15:30 UTC.", None)
    assert copied.button is None


class Needs:
    """A stand-in for a plugin's set-up lines, one of each state, or a check that fails or
    never answers."""

    def __init__(self, id: str, how: str = "gives") -> None:
        self.id, self.how = id, how
        self.reads = 0

    async def lines(self) -> Sequence[SetupLine]:
        self.reads += 1
        if self.how == "fails":
            raise RuntimeError("the token file is unreadable")
        if self.how == "hangs":
            await anyio.sleep(10)
        page = SetupButton(label="Open its settings", page="needs")
        return [
            SetupLine(id="needs.ready", title="Queue", state="ready", reason="Set."),
            SetupLine(
                id="needs.token",
                title="Queue token",
                state="missing",
                reason="No token is set.",
                todo="Set the token.",
                button=page,
            ),
            SetupLine(
                id="needs.store",
                title="Queue store",
                state="broken",
                reason="The store refuses writes.",
                todo="Free some room.",
                group="harness",
                owner="someone else",
            ),
        ]


class StoppedMachine(FakeManagedPlace):
    """A managed place whose machine is stopped, counting what would reach it."""

    def __init__(self) -> None:
        super().__init__("cloud", "Cloud machine", lambda _place: None)
        self.machine = self.machine.model_copy(update={"phase": "stopped"})
        self.asked = 0

    async def state(self) -> PlaceState:
        self.asked += 1
        return await super().state()


def files_of(folder: Path) -> dict[str, str]:
    return {
        str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def programs_that_tell_when_run(folder: Path, marker: Path) -> str:
    """A folder of stand-ins named as the harnesses' programs and gh, each of which adds
    its name to `marker` when it is run; checking finds them and must run none. (Codex's
    and Copilot's plugins read their models once as they are enabled.)"""
    folder.mkdir()
    for name in ("claude", "codex", "copilot", "gh"):
        program = folder / name
        program.write_text(f"#!/bin/sh\necho {name} >> {marker}\n")
        program.chmod(0o700)
    return str(folder)


async def models_read(marker: Path) -> None:
    """Wait until Codex's and Copilot's plugins have read their models as they began."""
    for _ in range(250):
        if sorted(ran(marker)) == ["codex", "copilot"]:
            return
        await anyio.sleep(0.02)
    raise AssertionError(ran(marker))


def ran(marker: Path) -> list[str]:
    return marker.read_text().split() if marker.exists() else []


async def lines_of(kernel: Any) -> dict[str, dict[str, Any]]:
    return {line["id"]: line for line in (await kernel.call("kernel.setup.list"))["lines"]}


@pytest.mark.anyio
async def test_the_kernel_lists_every_part_s_line_and_checking_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup_methods, "CHECK_WAIT", 0.2)
    marker = tmp_path / "ran"
    folder = programs_that_tell_when_run(tmp_path / "programs", marker)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.delenv(name, raising=False)
    harness, place, cloud = FakeHarness(), FakePlace(), StoppedMachine()
    lab, spare = FakePlace("lab", "Lab"), FakePlace("spare", "Spare")
    harness.setup = HarnessSetup(installed=True, problem="/bin/fake cannot be run.")
    async with running(tmp_path / "data", harness, place) as kernel:
        kernel.contributions.add(PLACES, "cloud-place", cloud)
        kernel.contributions.add(PLACES, "lab-place", lab)
        kernel.contributions.add(PLACES, "spare-place", spare)
        for id, how in (("needs", "gives"), ("needs-fails", "fails"), ("needs-hangs", "hangs")):
            kernel.contributions.add(SETUP, "needs", Needs(id, how))
        lost = PlaceState(reachable=False, reason="the network is down")
        lab.reachable = spare.reachable = lost
        kernel.place_changed("lab", lost)
        await models_read(marker)
        before = files_of(tmp_path / "data")
        listed = (await kernel.call("kernel.setup.list"))["lines"]
        problems = (await kernel.call("kernel.problems.list"))["problems"]
        after = files_of(tmp_path / "data")

    lines = {line["id"]: line for line in listed}
    assert [line["group"] for line in listed] == sorted(
        (line["group"] for line in listed), key=["harness", "place", "copy", "plugin"].index
    )
    assert {line["id"] for line in listed} >= {
        "harness.claude-code",
        "harness.codex",
        "harness.copilot",
        "harness.fake",
        "place.cloud",
        "place.fake",
        "place.lab",
        "place.spare",
        "copy",
        "needs.ready",
        "needs.token",
        "needs.store",
        "needs-fails",
        "needs-hangs",
        "tasks.github",
        "endpoint-source.endpoint",
    }
    assert (lines["harness.fake"]["state"], lines["harness.fake"]["owner"]) == ("broken", "test")
    assert lines["harness.claude-code"]["reason"] == (
        "Installed, version unknown; no login is set up on this computer."
    )
    assert [lines[f"place.{id}"]["state"] for id in ("fake", "lab", "spare", "cloud")] == [
        "ready",
        "broken",
        "missing",
        "unknown",
    ]
    assert lines["copy"]["state"] == "missing"
    assert lines["needs.token"]["button"] == {
        "label": "Open its settings",
        "page": "needs",
        "url": None,
    }
    assert (lines["needs.store"]["group"], lines["needs.store"]["owner"]) == ("plugin", "needs")
    assert lines["needs-fails"]["state"] == "unknown"
    assert lines["needs-fails"]["reason"] == "Its check failed: the token file is unreadable."
    assert lines["needs-hangs"]["reason"] == "Its check failed: it took too long."
    assert lines["tasks.github"]["state"] == "missing"
    assert lines["endpoint-source.endpoint"]["state"] == "missing"

    assert [(problem["source"], problem["id"]) for problem in problems] == [
        ("place", "lab"),
        ("setup", "harness.fake"),
        ("setup", "needs.store"),
    ]
    assert problems[1] == {
        "source": "setup",
        "id": "harness.fake",
        "title": "Fake",
        "reason": "/bin/fake cannot be run.",
        "page": "setup",
    }

    assert sorted(ran(marker)) == ["codex", "copilot"]
    assert place.runs == []
    assert harness.sessions == {}
    assert (cloud.asked, cloud.machine.phase) == (0, "stopped")
    assert after == before


@pytest.mark.anyio
async def test_the_list_is_read_anew_each_time_from_the_parts() -> None:
    harness, needs = FakeHarness(), Needs("needs")
    async with running(None, harness, FakePlace()) as kernel:
        kernel.contributions.add(SETUP, "needs", needs)
        first = await lines_of(kernel)
        harness.setup = HarnessSetup(installed=True, login=False, sign_in="Sign in.")
        second = await lines_of(kernel)

    assert first["harness.fake"]["state"] == "ready"
    assert told(SetupLine(**second["harness.fake"])) == (
        "missing",
        "Installed, version unknown; no login is set up on this computer.",
        "Sign in.",
    )
    assert needs.reads == 2
