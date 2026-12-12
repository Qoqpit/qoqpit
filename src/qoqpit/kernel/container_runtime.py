"""Own one Podman container and its separate network for a session."""

import json
import re
from collections.abc import AsyncIterator, Sequence
from collections.abc import Set as AbstractSet
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import PurePath
from typing import Literal

import anyio

from qoqpit.kernel.container_git import ContainerGit, GitNotice
from qoqpit.kernel.container_mounts import Bind
from qoqpit.kernel.places import PlaceError, TerminalExistsError
from qoqpit.kernel.podman_runtime import local_only, podman_call, require_image

OWNER = "io.qoqpit.owner"
SESSION = "io.qoqpit.session"
ID = re.compile(r"[0-9a-f]{64}")
NAME_PART = re.compile(r"[a-z0-9][a-z0-9-]*")
NO_DEFAULT_MOUNTS = "--default-mounts-file=/dev/null"
Kind = Literal["container", "network"]


@dataclass(frozen=True)
class SessionContainer:
    owner: str
    session: str

    def __post_init__(self) -> None:
        if not (NAME_PART.fullmatch(self.owner) and NAME_PART.fullmatch(self.session)):
            raise ValueError("invalid container owner or session")

    @property
    def name(self) -> str:
        return f"qoqpit-{self.owner}-{self.session}"

    @property
    def labels(self) -> dict[str, str]:
        return {OWNER: self.owner, SESSION: self.session}

    def _label_options(self) -> tuple[str, ...]:
        return tuple(f"--label={key}={value}" for key, value in self.labels.items())

    async def find(self, kind: Kind) -> str | None:
        existing = await podman_call(kind, "exists", "--", self.name)
        if existing.returncode == 1:
            return None
        if existing.returncode != 0:
            raise PlaceError(f"Podman could not check the session's {kind}.")
        inspected = await podman_call(kind, "inspect", "--", self.name)
        if inspected.returncode != 0:
            raise PlaceError(f"Podman could not inspect the session's {kind}.")
        try:
            item = json.loads(inspected.stdout)[0]
            id, labels = (
                (item["Id"], item["Config"]["Labels"])
                if kind == "container"
                else (item["id"], item.get("labels"))
            )
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise PlaceError(f"Podman returned an invalid session {kind}.") from error
        if not isinstance(id, str) or ID.fullmatch(id) is None:
            raise PlaceError(f"Podman returned an invalid session {kind} ID.")
        if not isinstance(labels, dict) or any(labels.get(k) != v for k, v in self.labels.items()):
            raise PlaceError(f"A {kind} with the session's name belongs to someone else.")
        return id

    @asynccontextmanager
    async def open_worktree(
        self, image: str, git: ContainerGit, notice: GitNotice | None = None
    ) -> AsyncIterator[str]:
        """Start or reopen the session container and follow its pending Git updates."""
        await anyio.to_thread.run_sync(git.prepare)
        container = await self.find("container")
        if container is None:
            container = await self.create(image, PurePath(git.worktree.path), git.mounts())
        else:
            await verify_mounts(container, git.mounts())
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(git.watch, notice)
            try:
                yield container
            finally:
                tasks.cancel_scope.cancel()

    async def create(self, image: str, folder: PurePath, mounts: Sequence[Bind]) -> str:
        await require_image(image)
        options = await anyio.to_thread.run_sync(lambda: mount_options(mounts))
        if await self.find("container") is not None or await self.find("network") is not None:
            raise TerminalExistsError(self.session)
        with anyio.CancelScope(shield=True):
            network = await podman_call(
                "network",
                "create",
                "--driver=bridge",
                "--opt=isolate=true",
                *self._label_options(),
                "--",
                self.name,
            )
            if network.returncode != 0:
                raise PlaceError("Podman could not create the session's isolated network.")
            try:
                container = await self._create(image, folder, options)
                await verify_mounts(container, mounts)
                await start_container(container)
            except PlaceError as failure:
                try:
                    await self.remove()
                except PlaceError as cleanup:
                    raise PlaceError(f"{failure} {cleanup}") from cleanup
                raise
        return container

    async def _create(self, image: str, folder: PurePath, mounts: tuple[str, ...]) -> str:
        result = await podman_call(
            *local_only(NO_DEFAULT_MOUNTS),
            "container",
            "create",
            f"--name={self.name}",
            *self._label_options(),
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--userns=keep-id:uid=1000,gid=1000",
            "--user=1000:1000",
            f"--network={self.name}",
            "--pid=private",
            "--ipc=private",
            "--uts=private",
            "--pull=never",
            "--http-proxy=false",
            *local_only("--env-host=false"),
            "--image-volume=ignore",
            "--no-healthcheck",
            "--no-hosts",
            "--entrypoint=sleep",
            f"--workdir={folder}",
            *mounts,
            "--",
            image,
            "infinity",
        )
        id = result.stdout.decode("ascii", errors="replace").strip()
        if result.returncode != 0 or ID.fullmatch(id) is None:
            raise PlaceError("Podman could not create the session's container.")
        return id

    async def remove(self) -> None:
        if (container := await self.find("container")) is not None:
            # Its first process, `sleep`, never ends on SIGTERM: waiting for it would only
            # spend Podman's ten seconds of grace, as long as a call may take.
            removed = await podman_call(
                "container", "rm", "--force", "--time=0", "--ignore", "--", container
            )
            if removed.returncode != 0:
                raise PlaceError("Podman could not remove the session's container.")
        if (network := await self.find("network")) is not None:
            removed = await podman_call("network", "rm", *local_only("--ignore"), "--", network)
            if removed.returncode != 0:
                raise PlaceError("Podman could not remove the session's network.")


def mount_options(mounts: Sequence[Bind]) -> tuple[str, ...]:
    return tuple(f"--mount={bind.option()}" for bind in mounts)


async def start_container(container: str) -> None:
    started = await podman_call(
        *local_only(NO_DEFAULT_MOUNTS), "container", "start", "--", container
    )
    if started.returncode != 0:
        raise PlaceError("Podman could not start the session's container.")


async def verify_mounts(container: str, expected: Sequence[Bind]) -> None:
    inspected = await podman_call(
        "container", "inspect", "--format", "{{json .Mounts}}", "--", container
    )
    if inspected.returncode != 0:
        raise PlaceError("Podman could not verify the session's mount list.")
    try:
        mounts = json.loads(inspected.stdout) or []
        found = sorted(
            (mount["Type"], mount["Source"], mount["Destination"], mount["RW"] is True)
            for mount in mounts
        )
    except (ValueError, KeyError, TypeError) as error:
        raise PlaceError("Podman returned an invalid session mount list.") from error
    allowed = [("bind", str(bind.source), str(bind.target), not bind.readonly) for bind in expected]
    if found != sorted(allowed):
        raise PlaceError("Podman configured an unexpected mount for the session.")


async def labelled_sessions(kind: Kind, owner: str) -> set[str]:
    states = ("--all",) if kind == "container" else ()
    result = await podman_call(
        kind, "ls", *states, "--filter", f"label={OWNER}={owner}", "--format", "json"
    )
    if result.returncode != 0:
        raise PlaceError(f"Podman could not list the marked {kind} resources.")
    label_field = "Labels" if kind == "container" else "labels"
    try:
        resources = json.loads(result.stdout) or []
        labels = [resource.get(label_field) or {} for resource in resources]
        sessions = {label[SESSION] for label in labels if label.get(OWNER) == owner}
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise PlaceError(f"Podman returned an invalid list of marked {kind} resources.") from error
    return {
        session
        for session in sessions
        if isinstance(session, str) and NAME_PART.fullmatch(session) is not None
    }


async def sweep(owner: str, retained: AbstractSet[str]) -> dict[str, str]:
    """Remove owned orphans while the caller excludes live and finalizing sessions."""
    orphans = (await labelled_sessions("container", owner)) | (
        await labelled_sessions("network", owner)
    )
    failures: dict[str, str] = {}
    for session in sorted(orphans - retained):
        try:
            await SessionContainer(owner, session).remove()
        except PlaceError as error:
            failures[session] = str(error)
    return failures
