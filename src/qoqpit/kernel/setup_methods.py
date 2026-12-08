"""The public API of the set-up checklist (`kernel.setup.list`): the lines of the harnesses,
the places, the data copy and the plugins, each read from its part (setup_lines.py), and
those broken among the harnesses' and the plugins' for the warning sign by Settings."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING

from qoqpit.kernel.api.table import Namespace, NoParams
from qoqpit.kernel.harness_setup import CheckedHarness, HarnessSetup, harness_line
from qoqpit.kernel.harnesses import HARNESSES, Harness
from qoqpit.kernel.kinds import Contribution
from qoqpit.kernel.place_lifecycle import ManagedPlace
from qoqpit.kernel.places import PLACES, PassiveListing, Place, PlaceState
from qoqpit.kernel.setup_lines import (
    SETUP,
    SetupLine,
    SetupList,
    SetupSource,
    check_failed,
    copy_line,
    place_line,
    unused_place,
)

if TYPE_CHECKING:
    from qoqpit.kernel.core import Kernel

log = logging.getLogger(__name__)
CHECK_WAIT = 5.0
"""Seconds a part has to answer its check before its line says it took too long."""


async def within[T](check: Callable[[], Awaitable[T]]) -> T:
    async with asyncio.timeout(CHECK_WAIT):
        return await check()


class Checklist:
    """Reads the lines from the parts of a kernel; reading changes nothing."""

    def __init__(self, kernel: "Kernel") -> None:
        self.kernel = kernel

    def plugin_name(self, id: str) -> str:
        record = self.kernel.plugins.records.get(id)
        return record.info().name if record is not None else id

    async def lines(self) -> list[SetupLine]:
        harnesses, places, copy, plugins = await asyncio.gather(
            self.harnesses(), self.places(), self.copy(), self.plugins()
        )
        return [*harnesses, *places, copy, *plugins]

    async def harnesses(self) -> list[SetupLine]:
        given = sorted(
            self.kernel.contributions.of(HARNESSES).values(),
            key=lambda each: each.implementation.name.casefold(),
        )
        return list(await asyncio.gather(*(self.harness(each) for each in given)))

    async def harness(self, contribution: Contribution[Harness]) -> SetupLine:
        harness = contribution.implementation
        found: HarnessSetup | None = None
        if isinstance(harness, CheckedHarness):
            try:
                found = await within(harness.check_setup)
            except Exception as error:
                log.exception("the harness %s could not be checked", harness.id)
                failed = check_failed(f"harness.{harness.id}", harness.name, error)
                return failed.model_copy(update={"group": "harness", "owner": contribution.plugin})
        line = harness_line(harness.id, harness.name, found)
        return line.model_copy(update={"group": "harness", "owner": contribution.plugin})

    async def places(self) -> list[SetupLine]:
        given = sorted(self.kernel.contributions.of(PLACES).items())
        return list(await asyncio.gather(*(self.place(id, each) for id, each in given)))

    async def place(self, id: str, contribution: Contribution[Place]) -> SetupLine:
        place = contribution.implementation
        machine = place.machine if isinstance(place, ManagedPlace) else None
        state: PlaceState | None = None
        if machine is None or machine.phase == "running":
            state = await self.reachability(place)
        line = place_line(id, place.name, state, machine, contribution.plugin)
        if not self.used(id):
            line = unused_place(line)
        return line.model_copy(update={"group": "place", "owner": contribution.plugin})

    def used(self, id: str) -> bool:
        """Whether a session works in the place or the place told the kernel its state."""
        sessions = self.kernel.sessions
        return id in sessions.sources.place_states or any(
            record.place == id and record.ended is None for record in sessions.records.values()
        )

    async def reachability(self, place: Place) -> PlaceState:
        """What the place knows of itself without opening a connection when it can say
        so, else its state."""
        try:
            if isinstance(place, PassiveListing):
                return (await within(place.list_known))[0]
            return await within(place.state)
        except TimeoutError:
            return PlaceState(reachable=False, reason=f"no answer within {CHECK_WAIT:g} s")
        except Exception as error:  # noqa: BLE001 - one broken place must not hide the others
            log.warning("place %s failed to say its state: %r", place.id, error)
            return PlaceState(reachable=False, reason=f"failed: {error}")

    async def copy(self) -> SetupLine:
        line = copy_line(await self.kernel.copies.status())
        return line.model_copy(update={"group": "copy", "owner": "kernel"})

    async def plugins(self) -> list[SetupLine]:
        given = sorted(self.kernel.contributions.of(SETUP).items())
        read = await asyncio.gather(*(self.plugin(each) for _id, each in given))
        return [line for lines in read for line in lines]

    async def plugin(self, contribution: Contribution[SetupSource]) -> Sequence[SetupLine]:
        source, owner = contribution.implementation, contribution.plugin
        try:
            lines = await within(source.lines)
        except Exception as error:
            log.exception("the set-up lines of %s could not be read", source.id)
            lines = [check_failed(source.id, self.plugin_name(owner), error)]
        return [line.model_copy(update={"group": "plugin", "owner": owner}) for line in lines]

    async def broken(self) -> list[SetupLine]:
        """The broken lines of the harnesses and the plugins: the problems of the places
        and of the data copy are listed apart, as they were before the checklist."""
        harnesses, plugins = await asyncio.gather(self.harnesses(), self.plugins())
        return [line for line in (*harnesses, *plugins) if line.state == "broken"]


def declare(namespace: Namespace, checklist: Checklist) -> None:
    @namespace.method("setup.list")
    async def list_setup(_params: NoParams) -> SetupList:
        """One line per thing Qoqpit needs or can use: each harness, each place, the copy
        of the data outside this computer and what each plugin asks for, each ready,
        missing, broken or unknown, with why and what to do. Checking calls no model,
        wakes no machine, starts no sign-in and writes nothing."""
        return SetupList(lines=await checklist.lines())
