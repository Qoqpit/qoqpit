"""Git worktrees owned by sessions, managed through the session's place."""

from pathlib import PurePosixPath

import anyio

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.places import CommandResult, Place, PlaceError, WorktreePlace

GIT_TIME = 30
COMMAND_NOT_FOUND = 127


class WorktreeError(Exception):
    pass


class FolderError(WorktreeError):
    """The folder asked for a worktree cannot hold one; `hint` says why in a few words."""

    def __init__(self, reason: str, hint: str | None = None) -> None:
        super().__init__(reason)
        self.hint = hint or reason + "."


class Worktree(ApiModel):
    path: str
    branch: str
    repository: str
    base: str
    removed: bool = False
    reason: str | None = None

    @property
    def ref(self) -> str:
        return f"refs/heads/{self.branch}"


async def git(place: Place, *args: str, folder: str | None = None) -> CommandResult:
    result = await place.run(["git", "-c", "core.hooksPath=/dev/null", *args], GIT_TIME, folder)
    if result.timed_out:
        raise WorktreeError("Git did not finish in time")
    return result


def output(result: CommandResult) -> str:
    return result.stdout.decode().removesuffix("\n")


async def physical_folder(place: Place, folder: str) -> PurePosixPath:
    result = await place.run(["pwd", "-P"], GIT_TIME, folder)
    path = PurePosixPath(output(result))
    if result.exit_code != 0 or result.timed_out or not path.is_absolute():
        raise WorktreeError("the working folder could not be resolved")
    return path


async def repository(place: Place, folder: str) -> str:
    try:
        version = await git(place, "--version")
    except FileNotFoundError as error:
        raise WorktreeError("Git is not installed in this place") from error
    if version.exit_code == COMMAND_NOT_FOUND:
        raise WorktreeError("Git is not installed in this place")
    if version.exit_code != 0:
        raise WorktreeError("Git could not run in this place")
    try:
        root = await git(place, "rev-parse", "--show-toplevel", folder=folder)
    except FileNotFoundError as error:
        raise WorktreeError("The folder is not inside a Git repository") from error
    if root.exit_code != 0:
        raise WorktreeError("The folder is not inside a Git repository")
    return output(root)


async def _base(place: Place, folder: str) -> tuple[str, str]:
    repo = await repository(place, folder)
    base = await git(place, "rev-parse", "--verify", "HEAD^{commit}", folder=repo)
    if base.exit_code != 0:
        raise WorktreeError("The Git repository has no current commit")
    return repo, output(base)


async def available(place: Place, folder: str) -> bool:
    if not isinstance(place, WorktreePlace):
        return False
    try:
        await _base(place, folder)
    except (OSError, PlaceError, WorktreeError):
        return False
    return True


async def plan(
    place: Place,
    folder: str,
    session: str,
    *,
    branch: str | None = None,
    path: str | None = None,
) -> Worktree:
    """A worktree for the session, of the repository of `folder` at its current commit, on
    `branch` or the session's own, in the new folder `path` or one of the place's own."""
    if not isinstance(place, WorktreePlace):
        raise WorktreeError("This place cannot store session worktrees")
    repo, base = await _base(place, folder)
    if branch is None:
        branch = f"session/{session}"
    else:
        await _check_branch(place, repo, branch)
        await _require_new_branch(place, repo, branch)
    if path is not None:
        chosen = await _new_folder(place, repo, path)
    else:
        chosen = PurePosixPath(await place.worktree_root()) / session
        if chosen.is_relative_to(repo):
            raise WorktreeError("The place's worktree directory is inside the Git repository")
    return Worktree(path=str(chosen), branch=branch, repository=repo, base=base)


async def _new_folder(place: Place, repo: str, path: str) -> PurePosixPath:
    chosen = PurePosixPath(path)
    if not chosen.is_absolute() or ".." in chosen.parts:
        raise FolderError("The folder must be a full path, such as /home/me/work-copy")
    if chosen.is_relative_to(repo):
        raise FolderError("The folder is inside the Git repository")
    if await exists(place, str(chosen)):
        raise FolderError(f"The folder {chosen} already exists", "This folder already exists.")
    return chosen


async def exists(place: Place, path: str) -> bool:
    result = await place.run(["test", "-e", path], GIT_TIME)
    return result.exit_code == 0 and not result.timed_out


async def free_folder(place: Place, path: str) -> str:
    """`path`, or with the first number after it that names no folder yet."""
    candidates = [path, *(f"{path}-{number}" for number in range(2, 10))]
    for chosen in candidates:
        if not await exists(place, chosen):
            return chosen
    return candidates[-1]


async def current_branch(place: Place, folder: str) -> str | None:
    """The branch the folder's checkout is on; None when it is on none."""
    result = await git(place, "symbolic-ref", "--quiet", "--short", "HEAD", folder=folder)
    return (output(result) or None) if result.exit_code == 0 else None


async def _check_branch(place: Place, folder: str, branch: str) -> None:
    if branch.startswith("-") or "\0" in branch:
        raise WorktreeError("Git refused the worktree branch name")
    result = await git(place, "check-ref-format", "--branch", branch, folder=folder)
    if result.exit_code != 0 or output(result) != branch:
        raise WorktreeError("Git refused the worktree branch name")


async def add(place: Place, worktree: Worktree | None) -> bool:
    if worktree is None:
        return False
    with anyio.CancelScope(shield=True):
        await _add(place, worktree)
    return True


async def _require_new_branch(place: Place, repository: str, branch: str) -> None:
    existing = await git(
        place, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", folder=repository
    )
    if existing.exit_code == 0:
        raise WorktreeError(f"The branch {branch} already exists")


async def _add(place: Place, worktree: Worktree) -> None:
    await _require_new_branch(place, worktree.repository, worktree.branch)
    result = await git(
        place,
        "worktree",
        "add",
        "-b",
        worktree.branch,
        "--",
        worktree.path,
        worktree.base,
        folder=worktree.repository,
    )
    if result.exit_code != 0:
        raise WorktreeError(f"Git could not create the worktree at {worktree.path}")


async def check_resume(place: Place, worktree: Worktree | None, conversation: str | None) -> None:
    if worktree is not None and conversation is not None:
        await _verify_checkout(place, worktree)


async def _verify_checkout(place: Place, worktree: Worktree) -> None:
    try:
        root = await git(place, "rev-parse", "--show-toplevel", folder=worktree.path)
    except FileNotFoundError as error:
        raise WorktreeError(f"the worktree is missing at {worktree.path}") from error
    if root.exit_code != 0 or output(root) != worktree.path:
        raise WorktreeError(f"the worktree cannot be read at {worktree.path}")
    common_args = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    expected = await git(place, *common_args, folder=worktree.repository)
    actual = await git(place, *common_args, folder=worktree.path)
    administrative = await git(place, "rev-parse", "--absolute-git-dir", folder=worktree.path)
    if (
        any(result.exit_code != 0 for result in (expected, actual, administrative))
        or actual.stdout != expected.stdout
        or administrative.stdout == actual.stdout
    ):
        raise WorktreeError(
            f"the folder at {worktree.path} is no longer the session's Git worktree"
        )


async def _confirm_clean(place: Place, worktree: Worktree) -> None:
    branch = await git(place, "symbolic-ref", "--quiet", "HEAD", folder=worktree.path)
    if branch.exit_code != 0 or output(branch) != worktree.ref:
        raise WorktreeError("the checkout is no longer on the session's branch")
    head = await git(place, "rev-parse", "--verify", "HEAD", folder=worktree.path)
    if head.exit_code != 0:
        raise WorktreeError("Git could not check the current commit")
    if output(head) != worktree.base:
        raise WorktreeError("its branch has commits of its own")
    status = await git(
        place,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignored=matching",
        "--ignore-submodules=none",
        folder=worktree.path,
    )
    if status.exit_code != 0:
        raise WorktreeError("Git could not check the working files")
    if status.stdout:
        raise WorktreeError("it contains changed or new files")
    indexed = await git(place, "ls-files", "-v", "-z", folder=worktree.path)
    if indexed.exit_code != 0:
        raise WorktreeError("Git could not check the index")
    if any(entry[:1].islower() or entry.startswith(b"S ") for entry in indexed.stdout.split(b"\0")):
        raise WorktreeError("the Git index hides changes to some files")


async def _remove_branch(place: Place, worktree: Worktree) -> str | None:
    listed = await git(place, "worktree", "list", "--porcelain", "-z", folder=worktree.repository)
    if listed.exit_code != 0 or f"branch {worktree.ref}".encode() in listed.stdout.split(b"\0"):
        return "Git kept its branch"
    result = await git(
        place, "update-ref", "-d", worktree.ref, worktree.base, folder=worktree.repository
    )
    return None if result.exit_code == 0 else "Git kept its branch"


async def _remove_checkout(place: Place, worktree: Worktree) -> None:
    await _verify_checkout(place, worktree)
    await _confirm_clean(place, worktree)
    result = await git(place, "worktree", "remove", "--", worktree.path, folder=worktree.repository)
    if result.exit_code != 0:
        raise WorktreeError("Git could not remove the checkout safely")


async def finish(place: Place, worktree: Worktree) -> Worktree:
    removed = False
    try:
        await _remove_checkout(place, worktree)
        removed = True
        reason = await _remove_branch(place, worktree)
    except WorktreeError as error:
        reason = str(error)
    except (OSError, PlaceError, UnicodeError):
        reason = (
            "Git kept its branch" if removed else "the checkout could not be verified in its place"
        )
    return worktree.model_copy(update={"removed": removed, "reason": reason})


async def rollback(place: Place, worktree: Worktree | None, *, launched: bool) -> Worktree | None:
    if worktree is None or launched:
        return worktree
    result = await finish(place, worktree)
    return None if result.removed and result.reason is None else result
