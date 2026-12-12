"""Measure the disk, the memory and the processor of each place once a minute (`INTERVAL`), and
show them: the kernel's own computer as the sidebar's Disk, Memory and CPU, and a warning by
Settings, naming the place, for any place near a limit.

A place is measured through the place contract: measure.py is run there with
`kernel.places.run`. A machine that does not run is not measured, so it is never started
for it, and a remote place only while a session or a terminal runs in it, so measuring
never opens a connection of its own nor keeps an idle machine awake. A place that does not
answer within its time is left with its earlier figures and the reason. The first round
comes one interval after the kernel starts, or at once when the sidebar first asks.
"""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
from pydantic import JsonValue

from qoqpit.plugin_api import (
    INDICATORS,
    PROBLEMS,
    Indicator,
    NoParams,
    Plugin,
    Problem,
    RpcError,
    Setting,
)

from .figures import (
    LOCAL,
    History,
    Limits,
    Measured,
    PlaceFigures,
    PlaceFiguresList,
    State,
    cpu_indicator,
    disk_indicator,
    full_in,
    kept,
    measured,
    memory_indicator,
    place_problems,
    shown,
)

log = logging.getLogger(__name__)
MEASURE = Path(__file__).with_name("measure.py").read_text(encoding="utf-8")
TIME_LIMIT = 10.0
"""Seconds the measurement may run in a place."""
ANSWER_WAIT = TIME_LIMIT + 5
"""Seconds a place has to answer before it counts as not answering."""
FIRST_WAIT = 4.0
"""Seconds the sidebar's first reading waits for the first round, within the kernel's five."""
HISTORY = "disk-history.json"

INTERVAL = 60
"""Seconds between two readings of each place's disk and memory: Qoqpit's own, not a
setting."""
DISK_LIMIT = Setting(
    name="diskLimit",
    value_type=int,
    default=90,
    label="Disk warning",
    description=(
        "The share of a disk in use, in percent, from which it warns; it warns too with "
        "less than 2 GB left or when it fills within 3 days at its recent pace."
    ),
    minimum=50,
    maximum=99,
    order=1,
)
MEMORY_LIMIT = Setting(
    name="memoryLimit",
    value_type=int,
    default=90,
    label="Memory warning",
    description="The share of the memory in use, in percent, from which it warns.",
    minimum=50,
    maximum=99,
    order=1,
)
SHOW_DISK = Setting(
    name="sidebarDisk",
    value_type=bool,
    default=True,
    label="Disk in the sidebar",
    description="Show above Settings how full the disk of the kernel's computer is.",
    order=2,
)
SHOW_MEMORY = Setting(
    name="sidebarMemory",
    value_type=bool,
    default=True,
    label="Memory in the sidebar",
    description="Show above Settings how much of the kernel computer's memory is in use.",
    order=2,
)
SHOW_CPU = Setting(
    name="sidebarCpu",
    value_type=bool,
    default=True,
    label="CPU in the sidebar",
    description="Show above Settings how busy the processor of the kernel's computer is.",
    order=2,
)


def not_measured(place: dict[str, Any], in_use: set[str]) -> tuple[State, str] | None:
    """Why a place of `kernel.terminals.list` is not measured now, or None when it is."""
    machine = place.get("machine")
    if machine is not None and machine["phase"] != "running":
        return "asleep", f"its machine is {machine['phase']}, and is not started to be measured"
    if not place["reachable"]:
        return "unreachable", place.get("reason") or "it cannot be reached"
    if place["id"] != LOCAL and place["id"] not in in_use:
        return "unused", "nothing runs there; it is measured while a session or terminal does"
    return None


def refusal(error: RpcError) -> str:
    data = error.data if isinstance(error.data, dict) else {}
    return str(data.get("reason") or error.message)


def histories(content: dict[str, JsonValue]) -> dict[str, History]:
    """The hourly readings kept in the plugin's store, leaving out what is not one."""
    places = content.get("places")
    return {
        id: [
            (float(item[0]), int(item[1]))
            for item in readings
            if isinstance(item, list)
            and len(item) == 2  # noqa: PLR2004 - a reading is when and the bytes free
            and isinstance(item[0], int | float)
            and isinstance(item[1], int)
        ]
        for id, readings in (places if isinstance(places, dict) else {}).items()
        if isinstance(readings, list)
    }


@dataclass(frozen=True)
class Choices:
    """The plugin's settings, as declared."""

    disk: Setting[int]
    memory: Setting[int]


class Measurer:
    def __init__(self, plugin: Plugin, choices: Choices) -> None:
        self.plugin, self.choices = plugin, choices
        self.figures: dict[str, PlaceFigures] = {}
        self.history: dict[str, History] | None = None
        self.wake = anyio.Event()
        self.measured = anyio.Event()
        self.running = False

    def limits(self) -> Limits:
        value = self.plugin.value
        return Limits(disk=value(self.choices.disk) / 100, memory=value(self.choices.memory) / 100)

    async def job(self) -> None:
        self.running = True
        try:
            while True:
                with anyio.move_on_after(INTERVAL):
                    await self.wake.wait()
                self.wake = anyio.Event()
                try:
                    await self.round()
                except Exception:
                    log.exception("the places could not be measured")
        finally:
            self.running = False

    async def wanted(self) -> None:
        """Measure at once when nothing is known yet, waiting a little for the figures
        while the kernel runs the rounds."""
        if self.measured.is_set():
            return
        self.wake.set()
        if self.running:
            with anyio.move_on_after(FIRST_WAIT):
                await self.measured.wait()

    async def round(self) -> None:
        listing = await self.plugin.call("kernel.terminals.list")
        in_use = {terminal["place"] for terminal in listing["terminals"] if terminal["alive"]}
        found: dict[str, PlaceFigures] = {}

        async def measure(place: dict[str, Any]) -> None:
            found[place["id"]] = await self.place(place, in_use)

        async with anyio.create_task_group() as group:
            for place in listing["places"]:
                group.start_soon(measure, place)
        self.figures = {id: found[id] for id in sorted(found)}
        await self.keep_history()
        self.measured.set()

    async def place(self, place: dict[str, Any], in_use: set[str]) -> PlaceFigures:
        earlier = self.figures.get(place["id"]) or PlaceFigures(
            id=place["id"], name=place["name"], state="unused"
        )
        earlier = earlier.model_copy(update={"name": place["name"]})
        if (skipped := not_measured(place, in_use)) is not None:
            return earlier.model_copy(update={"state": skipped[0], "reason": skipped[1]})
        at = time.time()
        answer = await self.answer(place["id"])
        if isinstance(answer, str):
            return earlier.model_copy(update={"state": "failed", "reason": answer})
        history = await self.disk_history(place["id"])
        return earlier.model_copy(
            update={
                "state": "measured",
                "reason": None,
                "at": datetime.fromtimestamp(at, UTC),
                "folder": answer.folder,
                "disk": answer.disk,
                "full_in": full_in([*history, (at, answer.disk.free)]),
                "memory": answer.memory,
                "cpu": answer.cpu,
            }
        )

    async def answer(self, id: str) -> Measured | str:
        """The place's figures, or why it gave none."""
        try:
            with anyio.fail_after(ANSWER_WAIT):
                result = await self.plugin.call(
                    "kernel.places.run",
                    {
                        "place": id,
                        "command": ["python3", "-I", "-c", MEASURE],
                        "timeLimit": TIME_LIMIT,
                    },
                )
        except TimeoutError:
            return f"it did not answer within {ANSWER_WAIT:g} s"
        except RpcError as error:
            return refusal(error)
        if result["timedOut"]:
            return f"the measurement took longer than {TIME_LIMIT:g} s"
        if result["exitCode"] != 0:
            lines = result["stderr"].strip().splitlines()
            return f"the measurement failed: {lines[-1] if lines else result['exitCode']}"
        return measured(result["stdout"]) or "it gave no figures"

    async def disk_history(self, id: str) -> History:
        if self.history is None:
            self.history = histories(await self.plugin.store.read(HISTORY))
        return self.history.get(id, [])

    async def keep_history(self) -> None:
        """Add each measured disk to its hourly readings, writing them only when one was."""
        if self.history is None:
            return
        changed = False
        for id, figures in self.figures.items():
            if figures.state != "measured" or figures.disk is None or figures.at is None:
                continue
            readings = self.history.get(id, [])
            now = kept(readings, figures.at.timestamp(), figures.disk.free)
            if now is not readings:
                self.history[id], changed = now, True
        if changed:
            places: dict[str, JsonValue] = {
                id: [[at, free] for at, free in readings] for id, readings in self.history.items()
            }
            await self.plugin.store.write(HISTORY, {"places": places})


class Shown:
    """One of the sidebar's indicators for the kernel's computer, hidden by its setting."""

    def __init__(self, measurer: Measurer, part: str, shown: Setting[bool]) -> None:
        self.id = f"place-state.{part}"
        self.measurer, self.shown = measurer, shown
        self.draw = {"disk": disk_indicator, "memory": memory_indicator, "cpu": cpu_indicator}[part]

    async def indicator(self) -> Indicator | None:
        if not self.measurer.plugin.value(self.shown):
            return None
        await self.measurer.wanted()
        return self.draw(self.measurer.figures.get(LOCAL), self.measurer.limits())


class Warnings:
    id = "place-state"

    def __init__(self, measurer: Measurer) -> None:
        self.measurer = measurer

    async def problems(self) -> list[Problem]:
        return place_problems(list(self.measurer.figures.values()), self.measurer.limits())


def setup(plugin: Plugin) -> None:
    choices = Choices(*(plugin.setting(each) for each in (DISK_LIMIT, MEMORY_LIMIT)))
    measurer = Measurer(plugin, choices)
    plugin.contribute(INDICATORS, Shown(measurer, "disk", plugin.setting(SHOW_DISK)))
    plugin.contribute(INDICATORS, Shown(measurer, "memory", plugin.setting(SHOW_MEMORY)))
    plugin.contribute(INDICATORS, Shown(measurer, "cpu", plugin.setting(SHOW_CPU)))
    plugin.contribute(PROBLEMS, Warnings(measurer))
    plugin.run(measurer.job)

    @plugin.method("places")
    async def places(_params: NoParams) -> PlaceFiguresList:
        """The figures of every place at the last round: its disk, memory and processor,
        when they were read, when the disk fills as far as that can be told, and why a place was not
        measured then, with the warnings near the limits of the settings and the details in
        words."""
        limits = measurer.limits()
        return PlaceFiguresList(places=[shown(each, limits) for each in measurer.figures.values()])
