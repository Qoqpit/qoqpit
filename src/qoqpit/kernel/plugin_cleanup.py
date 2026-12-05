"""Release plugin resources without letting one failed callback stop the rest."""

import logging
from collections.abc import Awaitable, Callable

import anyio

log = logging.getLogger(__name__)


async def close_callbacks(owner: str, callbacks: list[Callable[[], Awaitable[None]]]) -> None:
    with anyio.CancelScope(shield=True):
        while callbacks:
            try:
                await callbacks.pop()()
            except Exception as error:  # noqa: BLE001 - any ordinary plugin failure must leave other cleanup running
                log.warning("plugin %s cleanup failed (%s)", owner, type(error).__name__)
