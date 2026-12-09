"""The public API of forks, `kernel.sessions.fork` and `forkOptions` (`forks.py`)."""

from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.forks import ForkOptions, ForkParams, Forks
from qoqpit.kernel.session_groups import SessionGroupStore
from qoqpit.kernel.session_records import SessionInfo
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.usage import UsageBook


class ForkedSession(ApiModel):
    id: str
    """The session to fork."""


def declare(
    kernel: Namespace, sessions: Sessions, usage: UsageBook, groups: SessionGroupStore
) -> None:
    """Declare the forks' methods, from `kernel.sessions.*` (session_methods.py)."""
    forks = Forks(sessions)
    forks.placed = groups.after
    forks.forget_usage = usage.forget

    @kernel.method("sessions.forkOptions")
    async def options(params: ForkedSession) -> ForkOptions:
        """What the session's fork can go on in: its folder, shared with it, and whether a
        new Git worktree, with a free folder for it beside the repository and the branch it
        starts from. Refused where `kernel.sessions.fork` is."""
        return await forks.options(params.id)

    @kernel.method("sessions.fork", finish_on_disconnect=True)
    async def fork(params: ForkParams) -> SessionInfo:
        """Start a new session that goes on from a copy of the session's conversation as it
        stands, with its harness, model source, model, effort, kind of agent and place, in
        its folder or in a new Git worktree, named after it with "(copy)" unless named.

        Its harness makes the copy and it is told it is one: it keeps the session's role and
        knowledge but none of its duties, wakes or waiting messages; the session goes on
        untouched, working or idle, and keeps its notes, which the fork holds too. It is an
        ordinary session, listed right after the session, and its tokens count from the
        copy on. A repeated call with the same `operationKey` and input gives the same fork.
        Refused for a side chat, a session that ended or whose conversation has not begun,
        and when its harness cannot copy a conversation or, for a worktree, not into another
        folder. A fork that fails leaves no session, worktree, branch or copy in its
        harness's files behind; the refusal names its `step` (`worktree`, `copy`, `notice`
        or `notes`), `left` where something remains, and for a folder that cannot be used,
        `field` and a `hint`.
        """
        return await forks.fork(params)
