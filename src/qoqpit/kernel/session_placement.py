"""Resolve a session's worker and the host that owns its worktree."""

from typing import TYPE_CHECKING

from qoqpit.kernel.container_git import GitNotice
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_records import SessionRecord

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions


def worktree_host(place: Place) -> Place:
    return place.host if isinstance(place, ContainerPlace) else place


def git_notice(sessions: "Sessions", record: SessionRecord) -> GitNotice:
    async def report(tip: str, message: str) -> None:
        await sessions.chats.notice(record.id, message, key=f"container-git-{tip}")

    return report


async def session_worker(
    sessions: "Sessions", place: Place, record: SessionRecord, *, launch: bool = False
) -> Place | None:
    if not isinstance(place, ContainerPlace):
        return place
    if record.worktree is None:
        raise PlaceError("A container session needs its own Git worktree.")
    return await place.acquire(
        record.id,
        place.git(record.id, record.worktree),
        sessions.tasks(),
        git_notice(sessions, record),
        launch=launch,
    )


async def launch_worker(sessions: "Sessions", place: Place, record: SessionRecord) -> Place:
    worker = await session_worker(sessions, place, record, launch=True)
    if worker is None:
        raise PlaceError("The session container did not start.")
    if isinstance(place, ContainerPlace):
        state = await worker.state()
        if not state.reachable:
            raise PlaceError(state.reason or "The container worker could not start.")
    return worker


async def release(sessions: "Sessions", place: Place, record: SessionRecord) -> None:
    if isinstance(place, ContainerPlace) and record.worktree is not None:
        await place.release(record.id, record.worktree, git_notice(sessions, record))
