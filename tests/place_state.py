"""A stand-in place that answers the Place state plugin's measuring script with the figures
a test sets, late or not at all, and the plugin's parts as a test reaches them."""

import json
import sys
from collections.abc import Sequence
from types import ModuleType
from typing import Any, Literal

import anyio

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES, CommandResult, PlaceState
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.kernel.problems import PROBLEMS
from qoqpit.testing.places import FakePlace

MEASURE = (BUILT_IN / "place_state" / "measure.py").read_text(encoding="utf-8")
GB = 10**9
Answer = Literal["figures", "hangs", "late", "fails"]


class MeasuredPlace(FakePlace):
    """A place whose disk and memory are what the test sets, in gigabytes, and whose processor
    is `busy` of its time."""

    def __init__(self, id: str = "lab", name: str = "Lab") -> None:
        super().__init__(id, name)
        self.answer: Answer = "figures"
        self.busy = 0.25
        self.measured = 0
        self.set(used=50)

    def set(self, *, used: float, total: float = 100, available: float = 12) -> None:
        self.disk = {"total": int(total * GB), "used": int(used * GB)}
        self.disk["free"] = self.disk["total"] - self.disk["used"]
        self.memory = {"total": 16 * GB, "available": int(available * GB), "limited": False}

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command) != ["python3", "-I", "-c", MEASURE]:
            return await super().run(command, time_limit, folder)
        self._require_reachable()
        self.measured += 1
        if self.answer == "hangs":
            await anyio.sleep_forever()
        if self.answer == "late":
            return CommandResult(None, b"", b"", timed_out=True)
        if self.answer == "fails":
            error = b"Traceback (most recent call last):\nPermissionError: [Errno 13] denied\n"
            return CommandResult(1, b"", error, timed_out=False)
        cpu = {"busy": self.busy, "cores": 8, "load": 2.0}
        figures = {"folder": "/workspaces", "disk": self.disk, "memory": self.memory, "cpu": cpu}
        return CommandResult(0, json.dumps(figures).encode(), b"", timed_out=False)


async def in_place_of_this_computer(kernel: Kernel, place: MeasuredPlace) -> None:
    """Put the stand-in where the kernel's own computer is, so that nothing real is read."""
    await kernel.call("kernel.plugins.disable", {"id": "local-place"})
    kernel.contributions.add(PLACES, "test", place)
    kernel.place_changed(place.id, PlaceState(reachable=True))


def measurer(kernel: Kernel) -> Any:
    """The plugin's Measurer, which a test drives one round at a time."""
    warnings: Any = kernel.contributions.of(PROBLEMS)["place-state"].implementation
    return warnings.measurer


def plugin_module(kernel: Kernel) -> ModuleType:
    return sys.modules[type(measurer(kernel)).__module__]
