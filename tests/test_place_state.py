"""The Place state plugin with stand-in places: the figures of the kernel's computer as the
sidebar's Disk, Memory and CPU, the warnings near the limits of its settings naming the place
(the measuring interval is Qoqpit's own, not a setting),
when a disk fills from its recent growth, a sleeping machine never measured, a place that
does not answer, and nothing shown or measured while the plugin is off."""

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.plugins.place_state.figures import (
    DAY,
    HOUR,
    Cpu,
    Disk,
    Limits,
    Memory,
    PlaceFigures,
    about,
    cpu_indicator,
    disk_indicator,
    full_in,
    kept,
    memory_indicator,
    place_problems,
)
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_lifecycle import FakeManagedPlace
from tests.place_state import (
    GB,
    MEASURE,
    MeasuredPlace,
    in_place_of_this_computer,
    measurer,
    plugin_module,
)

pytestmark = pytest.mark.anyio
LIMITS = Limits(disk=0.9, memory=0.9)
AT = datetime(2026, 12, 8, 15, 30, tzinfo=UTC)


def figures(used: float, *, available: float = 10, full: float | None = None) -> PlaceFigures:
    return PlaceFigures(
        id="local",
        name="This computer",
        state="measured",
        at=AT,
        folder="/workspaces",
        disk=Disk(total=500 * GB, used=int(used * GB), free=int((500 - used) * GB)),
        full_in=full,
        memory=Memory(total=16 * GB, available=int(available * GB)),
        cpu=Cpu(busy=0.23, cores=8, load=1.8),
    )


def hourly(
    hours: int, free: float, *, falls: float, now: float = AT.timestamp()
) -> list[tuple[float, int]]:
    """Hourly readings ending at `now` with `free` gigabytes free, falling by `falls`
    gigabytes an hour."""
    return [
        (now - (hours - 1 - hour) * HOUR, int((free + (hours - 1 - hour) * falls) * GB))
        for hour in range(hours)
    ]


def test_the_disk_and_the_memory_of_the_kernel_s_computer_with_their_figures() -> None:
    roomy = disk_indicator(figures(310), LIMITS)
    memory = memory_indicator(figures(310), LIMITS)

    assert roomy is not None
    assert memory is not None
    assert (roomy.id, roomy.label, roomy.value, roomy.share, roomy.level) == (
        "place-state.disk",
        "Disk",
        "62%",
        0.62,
        "normal",
    )
    assert roomy.detail == (
        "The disk of this computer where sessions start (/workspaces): 310 GB used of 500 GB, "
        "190 GB free."
    )
    assert (memory.label, memory.value, memory.level) == ("Memory", "38%", "normal")
    assert memory.detail == (
        "The memory of this computer: 6.0 GB in use of 16.0 GB, 10.0 GB available."
    )
    container = figures(310).model_copy(
        update={"memory": Memory(total=8 * GB, available=4 * GB, limited=True)}
    )
    shown = memory_indicator(container, LIMITS)
    assert shown is not None
    assert shown.detail.startswith("The memory of this computer, a container with a limit:")


def test_the_processor_shows_how_busy_it_is_without_a_warning() -> None:
    shown = cpu_indicator(figures(310), LIMITS)
    busy = figures(310).model_copy(update={"cpu": Cpu(busy=0.97, cores=1)})
    full = cpu_indicator(busy, LIMITS)
    asleep = figures(310).model_copy(update={"state": "asleep", "reason": "its machine is stopped"})

    assert shown is not None
    assert full is not None
    assert (shown.id, shown.label, shown.value, shown.share, shown.level) == (
        "place-state.cpu",
        "CPU",
        "23%",
        0.23,
        "normal",
    )
    assert shown.detail == (
        "The processor of this computer: 23% busy over a moment on 8 cores, load 1.8 over the "
        "last minute."
    )
    assert (full.value, full.level, full.meaning) == ("97%", "normal", None)
    assert full.detail == "The processor of this computer: 97% busy over a moment on 1 core."
    assert cpu_indicator(figures(310).model_copy(update={"cpu": None}), LIMITS) is None
    assert cpu_indicator(asleep, LIMITS) is None


def test_near_the_limit_of_the_settings_each_warns_in_words_and_names_the_place() -> None:
    full = disk_indicator(figures(460, available=0.4), LIMITS)
    tight = memory_indicator(figures(460, available=0.4), LIMITS)
    lower = disk_indicator(figures(460), Limits(disk=0.95, memory=0.9))
    small = disk_indicator(
        figures(1).model_copy(update={"disk": Disk(total=10 * GB, used=8_500_000_000, free=GB)}),
        LIMITS,
    )
    lab = figures(460, available=0.4).model_copy(update={"id": "lab", "name": "Lab"})
    asleep = lab.model_copy(update={"id": "spare", "state": "asleep"})

    assert full is not None
    assert tight is not None
    assert (full.value, full.level, full.meaning) == ("92%", "warning", "Nearly full, 40.0 GB free")
    assert (tight.value, tight.level, tight.meaning) == (
        "98%",
        "warning",
        "Nearly all in use, 400 MB left",
    )
    assert lower is not None
    assert lower.level == "normal"
    assert small is not None
    assert (small.level, small.meaning) == ("warning", "Nearly full, 1.0 GB free")
    problems = place_problems([lab, asleep], LIMITS)
    assert [(problem.source, problem.id, problem.page) for problem in problems] == [
        ("place", "lab.disk", "place-state"),
        ("place", "lab.memory", "place-state"),
    ]
    assert [problem.title for problem in problems] == [
        "Lab: disk nearly full, 40.0 GB free",
        "Lab: memory nearly all in use, 400 MB left",
    ]
    assert problems[0].reason == (
        "The disk of Lab where sessions start (/workspaces): 460 GB used of 500 GB, 40.0 GB free."
    )


def test_the_disk_s_recent_growth_tells_in_about_how_long_it_fills() -> None:
    steady = full_in(hourly(48, 100, falls=1))
    soon = disk_indicator(figures(400, full=2 * DAY), LIMITS)
    later = disk_indicator(figures(310, full=12 * DAY), LIMITS)
    cleaned = hourly(48, 100, falls=1)
    cleaned[30:] = [(at, free + 40 * GB) for at, free in cleaned[30:]]

    assert steady == pytest.approx(100 * HOUR)
    assert full_in(cleaned) == pytest.approx(140 * HOUR, rel=0.05)
    assert full_in(hourly(11, 100, falls=1)) is None
    assert full_in(hourly(20, 100, falls=1)) is None
    assert full_in(hourly(48, 100, falls=0)) is None
    assert full_in(hourly(48, 100, falls=-1)) is None
    assert full_in(hourly(48, 1000, falls=0.001)) is None
    assert full_in([(AT.timestamp(), 0)]) == 0
    assert [about(seconds) for seconds in (600, 4000, 20 * HOUR, 100 * HOUR)] == [
        "less than an hour",
        "about an hour",
        "about 20 hours",
        "about 4 days",
    ]
    assert soon is not None
    assert later is not None
    assert (soon.level, soon.meaning) == ("warning", "Full in about 2 days")
    assert (later.level, later.meaning) == ("normal", None)
    assert later.detail.endswith(" Full in about 12 days at the pace of the last 3 days.")


def test_a_disk_keeps_one_reading_an_hour_for_thirty_days() -> None:
    now = AT.timestamp()
    readings = [(now - 31 * DAY, 9), (now - 2 * HOUR, 8)]

    assert kept(readings, now, 7) == [*readings[1:], (now, 7)]
    assert kept(readings, now - HOUR - 1, 7) == readings
    assert kept([(now - 600, 8)], now, 7) == [(now - 600, 8)]
    assert kept([], now, 7) == [(now, 7)]


async def started(data: Path, *places: Any) -> Kernel:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", FakeHarness())
    await kernel.start()
    local = MeasuredPlace("local", "This computer")
    await in_place_of_this_computer(kernel, local)
    for place in places:
        kernel.contributions.add(PLACES, "test", place)
    return kernel


async def indicators(kernel: Kernel) -> dict[str, dict[str, Any]]:
    listed = (await kernel.call("kernel.indicators.list"))["indicators"]
    return {indicator["id"]: indicator for indicator in listed}


async def problems(kernel: Kernel) -> list[str]:
    listed = (await kernel.call("kernel.problems.list"))["problems"]
    return [problem["title"] for problem in listed]


async def test_the_plugin_measures_the_places_it_can_reach_and_warns_by_settings(
    tmp_path: Path,
) -> None:
    lab, quiet = MeasuredPlace("lab", "Lab"), MeasuredPlace("quiet", "Quiet")
    kernel = await started(tmp_path, lab, quiet)
    local = kernel.contributions.of(PLACES)["local"].implementation
    assert isinstance(local, MeasuredPlace)
    lab.set(used=95)
    quiet.set(used=99)
    await kernel.call("kernel.terminals.start", {"place": "lab", "name": "work", "command": ["sh"]})
    await measurer(kernel).round()
    shown = await indicators(kernel)
    found = {place["id"]: place for place in (await kernel.call("place-state.places"))["places"]}

    assert (shown["place-state.disk"]["value"], shown["place-state.disk"]["level"]) == (
        "50%",
        "normal",
    )
    assert shown["place-state.memory"]["value"] == "25%"
    assert shown["place-state.cpu"]["value"] == "25%"
    assert list(shown)[-1] == "kernel.spending"
    assert await problems(kernel) == ["Lab: disk nearly full, 5.0 GB free"]
    assert (local.measured, lab.measured, quiet.measured) == (1, 1, 0)
    assert (found["lab"]["state"], found["lab"]["folder"]) == ("measured", "/workspaces")
    assert found["lab"]["disk"] == {"total": 100 * GB, "used": 95 * GB, "free": 5 * GB}
    assert found["lab"]["diskWarning"] == "Nearly full, 5.0 GB free"
    assert found["lab"]["diskDetail"].startswith("The disk of Lab where sessions start")
    assert found["lab"]["memoryWarning"] is None
    assert (found["quiet"]["state"], found["quiet"]["disk"]) == ("unused", None)
    assert found["quiet"]["reason"] == (
        "nothing runs there; it is measured while a session or terminal does"
    )

    await kernel.call("kernel.settings.set", {"key": "place-state.diskLimit", "value": 50})
    local_disk = (await indicators(kernel))["place-state.disk"]
    assert (local_disk["level"], local_disk["meaning"]) == ("warning", "Nearly full, 50.0 GB free")
    assert "This computer: disk nearly full, 50.0 GB free" in await problems(kernel)
    for name in ("sidebarDisk", "sidebarMemory", "sidebarCpu"):
        await kernel.call("kernel.settings.set", {"key": f"place-state.{name}", "value": False})
    assert list(await indicators(kernel)) == ["kernel.spending"]
    listed = (await kernel.call("kernel.settings.list"))["settings"]
    assert [s["key"] for s in listed if s["key"].startswith("place-state.")] == [
        "place-state.enabled",
        "place-state.diskLimit",
        "place-state.memoryLimit",
        "place-state.sidebarDisk",
        "place-state.sidebarMemory",
        "place-state.sidebarCpu",
    ]


async def test_the_disk_s_growth_is_kept_hourly_and_tells_when_it_fills(tmp_path: Path) -> None:
    kernel = await started(tmp_path)
    local = kernel.contributions.of(PLACES)["local"].implementation
    assert isinstance(local, MeasuredPlace)
    local.set(used=80)
    parts = measurer(kernel)
    await parts.round()
    first = (await kernel.call("place-state.places"))["places"][0]
    parts.history["local"] = hourly(40, 20.25, falls=0.25, now=time.time() - HOUR)
    await parts.round()
    shown = (await indicators(kernel))["place-state.disk"]
    kept_file = tmp_path / "plugin-data" / "place-state" / "private" / "disk-history.json"

    assert first["fullIn"] is None
    assert shown["level"] == "normal"
    assert shown["detail"].endswith(" Full in about 3 days at the pace of the last 3 days.")
    assert kept_file.exists()
    assert len(parts.history["local"]) == 41


async def test_a_sleeping_machine_is_never_measured_and_its_figures_stay(tmp_path: Path) -> None:
    changed: list[Any] = []
    spare = FakeManagedPlace("spare", "Spare", changed.append)
    kernel = await started(tmp_path, spare)
    await spare.settle("running")
    await kernel.call(
        "kernel.terminals.start", {"place": "spare", "name": "work", "command": ["sh"]}
    )
    await measurer(kernel).round()
    running = len(spare.runs)
    await spare.settle("stopped")
    await measurer(kernel).round()
    found = {place["id"]: place for place in (await kernel.call("place-state.places"))["places"]}

    assert running == 1
    assert len(spare.runs) == running
    assert found["spare"]["state"] == "asleep"
    assert found["spare"]["reason"] == "its machine is stopped, and is not started to be measured"


async def test_a_place_that_does_not_answer_keeps_its_figures_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = MeasuredPlace("lab", "Lab")
    kernel = await started(tmp_path, lab)
    local = kernel.contributions.of(PLACES)["local"].implementation
    assert isinstance(local, MeasuredPlace)
    monkeypatch.setattr(plugin_module(kernel), "ANSWER_WAIT", 0.2)
    await kernel.call("kernel.terminals.start", {"place": "lab", "name": "work", "command": ["sh"]})
    await measurer(kernel).round()
    reasons = {}
    for answer in ("hangs", "late", "fails"):
        lab.answer = local.answer = answer
        with anyio.fail_after(5):
            await measurer(kernel).round()
        found = {p["id"]: p for p in (await kernel.call("place-state.places"))["places"]}
        reasons[answer] = (found["lab"]["state"], found["lab"]["reason"], found["lab"]["disk"])
    shown = await indicators(kernel)
    lab.reachable = local.reachable = PlaceState(reachable=False, reason="the network is down")
    await measurer(kernel).round()
    lost = await indicators(kernel)

    disk = {"total": 100 * GB, "used": 50 * GB, "free": 50 * GB}
    assert reasons == {
        "hangs": ("failed", "it did not answer within 0.2 s", disk),
        "late": ("failed", "the measurement took longer than 10 s", disk),
        "fails": ("failed", "the measurement failed: PermissionError: [Errno 13] denied", disk),
    }
    assert (shown["place-state.disk"]["value"], shown["place-state.disk"]["share"]) == (
        "unavailable",
        None,
    )
    assert shown["place-state.disk"]["detail"] == (
        "This computer could not be measured: the measurement failed: "
        "PermissionError: [Errno 13] denied."
    )
    assert lost["place-state.memory"]["detail"] == (
        "This computer could not be measured: the network is down."
    )
    assert await problems(kernel) == []


async def test_the_sidebar_s_first_reading_measures_at_once_while_the_kernel_runs(
    tmp_path: Path,
) -> None:
    kernel = await started(tmp_path)
    local = kernel.contributions.of(PLACES)["local"].implementation
    assert isinstance(local, MeasuredPlace)
    before = await indicators(kernel)
    async with kernel.running():
        shown = await indicators(kernel)
        with anyio.fail_after(5):
            while "place-state.disk" not in shown:
                await anyio.sleep(0.05)
                shown = await indicators(kernel)
        again = await indicators(kernel)

    assert list(before) == ["kernel.spending"]
    assert local.measured == 1
    assert shown["place-state.disk"]["value"] == "50%"
    assert again == shown


async def test_with_the_plugin_off_nothing_shows_and_nothing_is_measured(tmp_path: Path) -> None:
    lab = MeasuredPlace("lab", "Lab")
    kernel = await started(tmp_path, lab)
    local = kernel.contributions.of(PLACES)["local"].implementation
    assert isinstance(local, MeasuredPlace)
    local.set(used=99)
    async with kernel.running():
        await kernel.call("kernel.plugins.disable", {"id": "place-state"})
        shown = await indicators(kernel)
        warned = await problems(kernel)
        settings = (await kernel.call("kernel.settings.list"))["settings"]
        active = set(kernel.plugins.jobs.active)

    assert list(shown) == ["kernel.spending"]
    assert warned == []
    assert local.measured == 0
    assert "place-state" not in active
    assert [s["key"] for s in settings if s["key"].startswith("place-state.")] == [
        "place-state.enabled"
    ]


def test_the_measuring_script_reads_this_computer_s_disk_and_memory(tmp_path: Path) -> None:
    ran = subprocess.run(
        [sys.executable, "-I", "-c", MEASURE],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    found = json.loads(ran.stdout)

    assert found["folder"] == str(tmp_path)
    assert set(found["disk"]) == {"total", "used", "free"}
    assert found["disk"]["used"] + found["disk"]["free"] <= found["disk"]["total"]
    assert found["memory"] is None or 0 <= found["memory"]["available"] <= found["memory"]["total"]
