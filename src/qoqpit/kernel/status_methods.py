"""The public API of what the page's sidebar shows besides the sessions: the indicators
above Settings (`kernel.indicators.list`), the problems signed by Settings
(`kernel.problems.list`), with the set-up checklist they draw on (`kernel.setup.list`,
setup_methods.py), and the version of the page's files (`kernel.page.version`)."""

import logging
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import anyio.to_thread

from qoqpit.kernel.api.table import Namespace, NoParams
from qoqpit.kernel.indicators import INDICATORS, Disk, Indicator, IndicatorList, Memory, Spending
from qoqpit.kernel.place_lifecycle import machine_state
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.problems import (
    PageVersion,
    ProblemList,
    backup_problems,
    page_version,
    place_problems,
    plugin_problems,
    setup_problems,
)
from qoqpit.kernel.setup_methods import Checklist
from qoqpit.kernel.setup_methods import declare as declare_setup

if TYPE_CHECKING:
    from qoqpit.kernel.core import Kernel

log = logging.getLogger(__name__)
PAGE = Path(str(files("qoqpit") / "page"))
READ_WAIT = 5.0
"""Seconds an indicator's source has to give its indicator before it is left out."""


def declare(namespace: Namespace, kernel: "Kernel") -> None:
    contributions, settings = kernel.contributions, kernel.settings
    home = kernel.data if kernel.data is not None else Path.home()
    for source in (
        Disk(settings, lambda: home),
        Memory(settings),
        Spending(settings, kernel.usage),
    ):
        contributions.add(INDICATORS, "kernel", source)
    checklist = Checklist(kernel)
    declare_setup(namespace, checklist)

    @namespace.method("indicators.list")
    async def list_indicators(_params: NoParams) -> IndicatorList:
        """The indicators to show above Settings: the kernel's disk, memory and spending, as
        far as Settings shows them, then those of the plugins. A source that fails or takes
        longer than five seconds is left out."""
        found: list[Indicator] = []
        given = contributions.of(INDICATORS)
        for _id, contribution in sorted(given.items(), key=lambda item: item[1].plugin != "kernel"):
            try:
                with anyio.fail_after(READ_WAIT):
                    indicator = await contribution.implementation.indicator()
            except Exception:
                log.exception("the indicator %s could not be read", _id)
                continue
            if indicator is not None:
                found.append(indicator)
        return IndicatorList(indicators=found)

    @namespace.method("problems.list")
    async def list_problems(_params: NoParams) -> ProblemList:
        """What needs the person's attention: plugins that failed to load, places that
        cannot be reached while their machine runs, a failed backup, and the broken lines
        of the set-up checklist's harnesses and plugins, each with the Settings page that
        shows it."""
        places = {
            id: (contribution.implementation.name, contribution.plugin)
            for id, contribution in contributions.of(PLACES).items()
        }
        resting = {
            id
            for id in places
            if (machine := machine_state(contributions, id)) and machine.phase != "running"
        }
        states = {id: state for id, (state, _at) in kernel.sources.place_states.items()}
        status = await kernel.copies.status()
        return ProblemList(
            problems=[
                *backup_problems(status.last_failure),
                *plugin_problems(record.info() for record in kernel.plugins.records.values()),
                *place_problems(states, places, resting),
                *setup_problems(await checklist.broken()),
            ]
        )

    @namespace.method("page.version")
    async def version(_params: NoParams) -> PageVersion:
        """The version of the page's files on the server; a page that runs older files sees
        another and can offer to load the newer ones."""
        return PageVersion(version=await anyio.to_thread.run_sync(page_version, PAGE))
