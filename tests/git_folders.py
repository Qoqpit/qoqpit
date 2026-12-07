"""Folders the trust tests start an agent in: one inside a Git repository, one in a linked
worktree or a subfolder of it, and the root the agent keeps their trust for."""

from pathlib import Path

import anyio

FOLDER_CASES = ("git-subfolder", "worktree", "worktree-subfolder")


async def git(*arguments: str | Path) -> None:
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
    await anyio.run_process(["git", *identity, *map(str, arguments)])


async def prepared(home: Path, case: str) -> tuple[Path, Path]:
    """The folder for the case, and the root whose trust the agent keeps for it, the main
    repository's for a linked worktree."""
    root = home / "repository"
    await git("init", "--quiet", root)
    if case.startswith("worktree"):
        await git("-C", root, "commit", "--quiet", "--allow-empty", "-m", "Start")
        await git("-C", root, "worktree", "add", "--quiet", home / "worktree")
    folder = {
        "git-root": root,
        "git-subfolder": root / "inner",
        "worktree": home / "worktree",
        "worktree-subfolder": home / "worktree" / "inner",
    }[case]
    folder.mkdir(exist_ok=True)
    return folder, root


def unknown_link(folder: Path) -> None:
    """A `.git` file naming a Git folder outside any worktree's layout, as a submodule's does."""
    gitdir = folder.parent / "modules" / folder.name
    gitdir.mkdir(parents=True)
    folder.mkdir(exist_ok=True)
    (folder / ".git").write_text(f"gitdir: {gitdir}\n")
