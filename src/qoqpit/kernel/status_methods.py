"""The public API of what the page's sidebar shows besides the sessions: the indicators
above Settings (`kernel.indicators.list`), the problems signed by Settings
(`kernel.problems.list`), with the set-up checklist they draw on (`kernel.setup.list`,
setup_methods.py), the version of the page's files (`kernel.page.version`), and where the
kernel runs (`kernel.whereabouts`, whereabouts.py), and starting it again with newer code
(`kernel.restart.*`, restart.py)."""

import logging
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import anyio.to_thread

from qoqpit.kernel.api.table import Namespace, NoParams
from qoqpit.kernel.indicators import INDICATORS, Indicator, IndicatorList, Spending
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.place_lifecycle import machine_state
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.problems import (
    PROBLEMS,
    PageVersion,
    Problem,
    ProblemList,
    backup_problems,
    page_version,
    place_problems,
    plugin_problems,
    setup_problems,
)
from qoqpit.kernel.restart import declare as declare_restart
from qoqpit.kernel.setup_methods import Checklist
from qoqpit.kernel.setup_methods import declare as declare_setup
from qoqpit.kernel.whereabouts import declare as declare_whereabouts

if TYPE_CHECKING:
    from qoqpit.kernel.core import Kernel

log = logging.getLogger(__name__)
PAGE = Path(str(files("qoqpit") / "page"))
READ_WAIT = 5.0
"""Seconds an indicator's or a warning's source has to answer before it is left out."""


async def contributed_problems(contributions: Contributions) -> list[Problem]:
    """The warnings of every `ProblemSource`, leaving out a source that fails or takes
    longer than five seconds."""
    found: list[Problem] = []
    for id, contribution in sorted(contributions.of(PROBLEMS).items()):
        try:
            with anyio.fail_after(READ_WAIT):
                found.extend(await contribution.implementation.problems())
        except Exception:
            log.exception("the warnings of %s could not be read", id)
    return found


def declare(namespace: Namespace, kernel: "Kernel") -> None:
    contributions = kernel.contributions
    contributions.add(INDICATORS, "kernel", Spending(kernel.settings, kernel.usage))
    checklist = Checklist(kernel)
    declare_setup(namespace, checklist)
    declare_whereabouts(namespace, kernel)
    declare_restart(namespace, kernel.restart)

    @namespace.method("indicators.list")
    async def list_indicators(_params: NoParams) -> IndicatorList:
        """The indicators to show above Settings: those of the plugins in the order they
        load, such as a place's disk and memory, then the kernel's spending, as far as
        Settings shows it. A source that fails or takes longer than five seconds is left
        out."""
        found: list[Indicator] = []
        loaded = {id: index for index, id in enumerate(kernel.plugins.records)}
        given = sorted(
            contributions.of(INDICATORS).items(),
            key=lambda item: (item[1].plugin == "kernel", loaded.get(item[1].plugin, len(loaded))),
        )
        for _id, contribution in given:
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
        cannot be reached while their machine runs, a failed backup, the broken lines of
        the set-up checklist's harnesses and plugins, and the warnings plugins give, each
        with the Settings page that shows it."""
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
                *await contributed_problems(contributions),
            ]
        )

    @namespace.method("page.version")
    async def version(_params: NoParams) -> PageVersion:
        """The version of the page's files on the server; a page that runs older files sees
        another and can offer to load the newer ones."""
        return PageVersion(version=await anyio.to_thread.run_sync(page_version, PAGE))
