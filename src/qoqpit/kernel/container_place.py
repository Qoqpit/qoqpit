"""A local place whose terminals and files are scoped to one container per session."""

import hashlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import override

import anyio
from anyio.abc import TaskGroup, TaskStatus

from qoqpit.kernel.container_git import ContainerGit, GitNotice
from qoqpit.kernel.container_runtime import SessionContainer, sweep
from qoqpit.kernel.container_worker import ContainerWorker
from qoqpit.kernel.local_worker import LocalWorkerPlace
from qoqpit.kernel.places import (
    Attachment,
    CommandResult,
    Place,
    PlaceError,
    PlaceState,
    PlaceUnreachableError,
    TerminalInfo,
    TerminalNotFoundError,
    TerminalSpec,
)
from qoqpit.kernel.podman_runtime import NOT_ANSWERING, require_image
from qoqpit.kernel.worktrees import Worktree

log = logging.getLogger(__name__)
SWEEP_INTERVAL = 600
STATE_TIME = 4


@dataclass
class Active:
    worker: ContainerWorker
    scope: anyio.CancelScope
    stopped: anyio.Event


class ContainerPlace(Place):
    id = "container"
    name = "Container on this computer"
    credential_scope = "remote"

    def __init__(
        self,
        root: Path | None,
        image: Callable[[], str],
        *,
        id: str = "container",
        name: str = "Container on this computer",
    ) -> None:
        """`root` holds the place's data; another container place has its own, so that each
        sweeps only its own sessions' containers."""
        self.id, self.name = id, name
        self.root = root
        self.image = image
        self.host = LocalWorkerPlace(root, lambda _id, _state: None)
        self.active: dict[str, Active] = {}
        self.lock = anyio.Lock()

    def data(self) -> Path:
        if self.root is None:
            raise PlaceUnreachableError("The kernel has no data directory for container sessions.")
        return self.root.resolve()

    def owner(self) -> str:
        return hashlib.sha256(bytes(self.data())).hexdigest()[:32]

    async def check(self) -> None:
        self.data()
        await require_image(self.image())

    async def state(self) -> PlaceState:
        """Ready, or unavailable on this computer with Podman's reason in plain words, said
        within `STATE_TIME` seconds, before a listing gives up on the place."""
        try:
            with anyio.fail_after(STATE_TIME):
                await self.check()
        except TimeoutError:
            return PlaceState(reachable=False, reason=NOT_ANSWERING, unavailable=True)
        except PlaceUnreachableError as error:
            return PlaceState(reachable=False, reason=str(error), unavailable=True)
        return PlaceState(reachable=True)

    def runtime(self, session: str) -> SessionContainer:
        return SessionContainer(self.owner(), session)

    def git(self, session: str, tree: Worktree) -> ContainerGit:
        return ContainerGit(self.data() / "sessions" / session, tree)

    async def acquire(
        self, session: str, git: ContainerGit, tasks: TaskGroup, notice: GitNotice, *, launch: bool
    ) -> ContainerWorker | None:
        async with self.lock:
            if active := self.active.get(session):
                return active.worker
            runtime = self.runtime(session)
            if await runtime.find("container") is None and not launch:
                return None
            await anyio.Path(git.state.parent).mkdir(parents=True, exist_ok=True)
            worker: ContainerWorker = await tasks.start(self.follow_session, runtime, git, notice)
            return worker

    async def follow_session(
        self,
        runtime: SessionContainer,
        git: ContainerGit,
        notice: GitNotice,
        *,
        task_status: TaskStatus[ContainerWorker],
    ) -> None:
        worker = None
        stopped = anyio.Event()
        try:
            with anyio.CancelScope() as scope:
                async with runtime.open_worktree(self.image(), git, notice) as container:
                    worker = ContainerWorker(container, git.worktree.path, place=self.id)
                    self.active[runtime.session] = Active(worker, scope, stopped)
                    task_status.started(worker)
                    await anyio.sleep_forever()
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    if worker is not None:
                        await worker.close()
                finally:
                    self.active.pop(runtime.session, None)
                    stopped.set()

    async def release(self, session: str, tree: Worktree, notice: GitNotice) -> None:
        async with self.lock:
            await self.detach(session)
            await self.runtime(session).remove()
            git = self.git(session, tree)
            if git.outbox.is_dir():
                await anyio.to_thread.run_sync(git.drain)
                await git.report_notices(notice, set())

    async def detach(self, session: str) -> None:
        if active := self.active.get(session):
            active.scope.cancel()
            await active.stopped.wait()

    async def close(self) -> None:
        for id in list(self.active):
            await self.detach(id)
        await self.host.close()

    async def maintain(self, retained: Callable[[], Awaitable[set[str]]]) -> None:
        while True:
            try:
                async with self.lock:
                    for session, reason in (await sweep(self.owner(), await retained())).items():
                        log.warning("container session %s could not be swept: %s", session, reason)
            except PlaceUnreachableError:
                pass
            except PlaceError as error:
                log.warning("container session sweep failed: %s", error)
            await anyio.sleep(SWEEP_INTERVAL)

    def terminal(self, name: str) -> ContainerWorker:
        active = self.active.get(name)
        if active is None:
            raise TerminalNotFoundError(name)
        return active.worker

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        if spec.name not in self.active:
            raise PlaceError("Start a session to create a terminal in this place.")
        return await self.terminal(spec.name).start(spec)

    async def terminals(self) -> list[TerminalInfo]:
        result = []
        for active in list(self.active.values()):
            with suppress(PlaceUnreachableError):
                result.extend(await active.worker.terminals())
        return result

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        return self.terminal(name).attach(name)

    async def end(self, name: str) -> None:
        await self.terminal(name).end(name)

    @override
    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        raise PlaceError("A command in this place needs a running session.")

    @override
    async def prepare(
        self, launch: str, files: Mapping[str, bytes], executable: Collection[str] = ()
    ) -> str:
        raise PlaceError("Files in this place need a running session.")

    @override
    async def discard(self, launch: str) -> None:
        raise PlaceError("Files in this place need a running session.")

    @override
    async def read_file(self, path: str) -> bytes:
        raise PlaceError("Files in this place need a running session.")

    @override
    def follow(self, path: str, *, from_start: bool = False) -> AsyncIterator[bytes]:
        raise PlaceError("Files in this place need a running session.")
