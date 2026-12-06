"""Background work that belongs to an enabled plugin and a running kernel."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from anyio.abc import TaskGroup

log = logging.getLogger(__name__)
Job = Callable[[], Awaitable[None]]


class PluginJobs:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.active: dict[str, tuple[anyio.CancelScope, anyio.Event]] = {}
        self.group: TaskGroup | None = None

    def register(self, plugin: str, job: Job) -> None:
        if plugin in self.jobs:
            raise ValueError(f"{plugin} already runs a background job")
        self.jobs[plugin] = job
        self._start(plugin, job)

    async def withdraw(self, plugin: str) -> None:
        self.jobs.pop(plugin, None)
        active = self.active.get(plugin)
        if active is not None:
            scope, stopped = active
            scope.cancel()
            await stopped.wait()

    def _start(self, plugin: str, job: Job) -> None:
        if self.group is None:
            return
        scope, stopped = anyio.CancelScope(), anyio.Event()
        self.active[plugin] = scope, stopped

        async def run() -> None:
            try:
                with scope:
                    await job()
            except Exception:
                log.exception("plugin %s background job failed", plugin)
            finally:
                self.active.pop(plugin)
                stopped.set()

        self.group.start_soon(run, name=f"plugin:{plugin}")

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        async with anyio.create_task_group() as group:
            self.group = group
            for plugin, job in self.jobs.items():
                self._start(plugin, job)
            try:
                yield
            finally:
                self.group = None
                group.cancel_scope.cancel()
