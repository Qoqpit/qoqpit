import re
from asyncio import gather
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

import anyio
import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import CommandResult
from qoqpit.testing.fake_harness import Ends, FakeHarness
from qoqpit.testing.places import FakePlace
from tests.head import head_menu
from tests.kernel import free_port
from tests.page import Opened, choose_agent, served, unfold_advanced
from tests.sessions import create, listed, refusal
from tests.sessions import running as running_fake
from tests.ssh_place import computer, connected
from tests.test_sessions import FailingHarness
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio


async def git(folder: Path, *args: str) -> str:
    result = await anyio.run_process(["git", "-C", str(folder), *args])
    return result.stdout.decode().strip()


async def commit(repo: Path, message: str) -> None:
    await git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        message,
    )


async def sample_repo(parent: Path) -> Path:
    repo = parent / "sample repo"
    repo.mkdir()
    await git(repo, "init", "-b", "main")
    (repo / "sample.txt").write_text("original\n")
    (repo / ".gitignore").write_text("ignored.txt\n")
    await git(repo, "add", ".")
    await commit(repo, "Initial")
    return repo


async def check_isolation(kernel: Kernel, harness: FakeHarness, repo: Path, place: str) -> None:
    await git(repo, "switch", "-c", "selected-source")
    (repo / "base.txt").write_text("from the selected branch\n")
    await git(repo, "add", "base.txt")
    await commit(repo, "Advance the selected branch")
    params = {"place": place, "folder": str(repo), "workspace": "worktree"}
    first, second = await gather(
        create(kernel, **params, name="First"), create(kernel, **params, name="Second")
    )

    first_folder, second_folder = Path(first["folder"]), Path(second["folder"])
    assert first_folder != second_folder
    assert not first_folder.is_relative_to(repo)
    assert not second_folder.is_relative_to(repo)
    assert harness.launches[first["id"]].folder == str(first_folder)
    assert harness.launches[second["id"]].folder == str(second_folder)
    first_branch = await git(first_folder, "branch", "--show-current")
    second_branch = await git(second_folder, "branch", "--show-current")
    assert len({"main", "selected-source", first_branch, second_branch}) == 4
    assert (first["worktree"]["branch"], second["worktree"]["branch"]) == (
        first_branch,
        second_branch,
    )
    assert first["worktree"]["repository"] == str(repo)
    assert (first_folder / "base.txt").read_text() == "from the selected branch\n"

    (first_folder / "sample.txt").write_text("first session\n")
    assert (second_folder / "sample.txt").read_text() == "original\n"
    assert (repo / "sample.txt").read_text() == "original\n"


class NoGitPlace(FakePlace):
    async def worktree_root(self) -> str:
        return "/fake/worktrees"


class GitPlace(FakePlace):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    async def worktree_root(self) -> str:
        self.root.mkdir(exist_ok=True)
        return str(self.root)

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if command[0] != "git":
            return await super().run(command, time_limit, folder)
        with anyio.fail_after(time_limit):
            result = await anyio.run_process(command, cwd=folder, check=False)
        return CommandResult(result.returncode, result.stdout, result.stderr, timed_out=False)


async def test_two_sessions_work_on_separate_branches_locally(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        await check_isolation(kernel, harness, await sample_repo(tmp_path), "local")


async def test_two_sessions_work_on_separate_branches_on_the_fake_place(tmp_path: Path) -> None:
    harness, place = FakeHarness(), GitPlace(tmp_path / "worktrees")
    async with running_fake(tmp_path / "data", harness, place) as kernel:
        await check_isolation(kernel, harness, await sample_repo(tmp_path), "fake")


async def test_two_sessions_work_on_separate_branches_over_ssh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = FakeHarness()
    with computer(tmp_path, monkeypatch) as remote:
        repo = await sample_repo(remote.home)
        async with connected(tmp_path / "local-data", remote) as (kernel, place):
            kernel.contributions.add(HARNESSES, "test", harness)
            await check_isolation(kernel, harness, repo, place.id)


async def test_create_without_workspace_still_uses_the_named_folder(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo))
        assert session["folder"] == str(repo)
        assert "worktree" not in session
        assert await git(repo, "branch", "--format=%(refname:short)") == "main"


async def test_a_failed_start_cleans_up_its_untouched_worktree(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    before = await git(repo, "worktree", "list", "--porcelain")
    async with running(tmp_path / "data", FailingHarness()) as (kernel, _place):
        error = await refusal(
            kernel,
            "kernel.sessions.create",
            {
                "harness": "fake",
                "place": "local",
                "folder": str(repo),
                "workspace": "worktree",
            },
        )
        assert error.data["reason"].startswith("the agent did not start: no fake agent here")
        assert await listed(kernel) == []
        assert await git(repo, "worktree", "list", "--porcelain") == before
        assert await git(repo, "branch", "--format=%(refname:short)") == "main"


@pytest.mark.parametrize(
    "change", ["clean", "tracked", "untracked", "ignored", "hidden", "commit", "detached"]
)
async def test_end_removes_an_untouched_worktree_and_keeps_work(
    tmp_path: Path, change: str
) -> None:
    repo, data = await sample_repo(tmp_path), tmp_path / "data"
    harness = FakeHarness()
    async with running(data, harness) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        checkout = Path(session["worktree"]["path"])
        branch = session["worktree"]["branch"]
        name = {
            "tracked": "sample.txt",
            "untracked": "new.txt",
            "ignored": "ignored.txt",
            "hidden": "sample.txt",
            "commit": "sample.txt",
            "detached": "sample.txt",
        }.get(change)
        if name is not None:
            (checkout / name).write_text("work from this session\n")
        if change == "commit":
            await git(checkout, "add", "sample.txt")
            await commit(checkout, "Session work")
        if change == "hidden":
            await git(checkout, "update-index", "--assume-unchanged", "sample.txt")
        if change == "detached":
            await git(checkout, "switch", "--detach")

        ended = await kernel.call("kernel.sessions.end", {"id": session["id"]})
        assert ended["state"] == "ended"
        assert await kernel.call("kernel.sessions.end", {"id": session["id"]}) == ended

    async with running(data, harness) as (kernel, _place):
        assert (await listed(kernel)) == [ended]
    retained = ended["worktree"]
    assert retained["path"] == str(checkout)
    assert await anyio.Path(checkout).exists() is (name is not None)
    assert (await git(repo, "branch", "--list", branch) != "") is (name is not None)
    if name is None:
        assert retained["removed"] is True
        assert retained["reason"] is None
    else:
        assert retained["removed"] is False
        expected = {
            "commit": "its branch has commits of its own",
            "hidden": "the Git index hides changes to some files",
            "detached": "the checkout is no longer on the session's branch",
        }
        assert retained["reason"] == expected.get(change, "it contains changed or new files")
        assert (checkout / name).read_text() == "work from this session\n"


async def test_a_restarted_kernel_resumes_in_the_same_worktree(tmp_path: Path) -> None:
    repo, data = await sample_repo(tmp_path), tmp_path / "data"
    harness = FakeHarness()
    async with running(data, harness) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        checkout = Path(session["folder"])
        (checkout / "sample.txt").write_text("a change before interruption\n")
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(data, harness) as (kernel, _place):
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})
        assert resumed["worktree"] == session["worktree"]
        assert resumed["conversation"] == session["conversation"]
        assert harness.launches[session["id"]].folder == str(checkout)
        assert (checkout / "sample.txt").read_text() == "a change before interruption\n"


async def test_resume_refuses_a_missing_worktree(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        await git(repo, "worktree", "remove", session["folder"])

        error = await refusal(kernel, "kernel.sessions.resume", {"id": session["id"]})
        assert (
            error.data["reason"]
            == f"the agent did not start: the worktree is missing at {session['folder']}"
        )
        assert not await anyio.Path(session["folder"]).exists()


async def replace_with_clone(repo: Path, folder: str, branch: str) -> None:
    await anyio.Path(folder).rename(repo.parent / "moved checkout")
    await git(repo, "clone", "--no-local", "--branch", branch, ".", folder)


async def test_resume_refuses_another_repository_at_the_worktree_path(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        folder, branch = session["folder"], session["worktree"]["branch"]
        await replace_with_clone(repo, folder, branch)
        assert await git(Path(folder), "rev-parse", "HEAD") == session["worktree"]["base"]

        error = await refusal(kernel, "kernel.sessions.resume", {"id": session["id"]})
        assert error.data["reason"] == (
            f"the agent did not start: the folder at {folder} "
            "is no longer the session's Git worktree"
        )
        assert (await listed(kernel))[0]["state"] == "interrupted"


async def test_end_leaves_another_repository_at_the_worktree_path(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        session = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        folder, branch = session["folder"], session["worktree"]["branch"]
        await replace_with_clone(repo, folder, branch)

        ended = await kernel.call("kernel.sessions.end", {"id": session["id"]})
        assert ended["worktree"]["reason"] == (
            f"the folder at {folder} is no longer the session's Git worktree"
        )
        assert await git(Path(folder), "rev-parse", "HEAD") == session["worktree"]["base"]
        assert (
            await git(repo, "rev-parse", "--verify", f"refs/heads/{branch}")
            == session["worktree"]["base"]
        )


async def check_shared_checkout(kernel: Kernel, place: str, repo: Path, alias: Path | None) -> None:
    owner = await create(kernel, place=place, folder=str(repo), workspace="worktree")
    folder = Path(owner["folder"])
    if alias is not None:
        await anyio.Path(alias).symlink_to(folder, target_is_directory=True)
        folder = alias
    other = await create(kernel, place=place, folder=str(folder))
    assert other["folder"] == str(folder)

    ended = await kernel.call("kernel.sessions.end", {"id": owner["id"]})
    assert ended["worktree"]["reason"] == "another session uses this checkout"
    assert await anyio.Path(owner["folder"]).is_dir()


@pytest.mark.parametrize("alias", [False, True])
async def test_ending_the_owner_leaves_a_checkout_another_session_uses(
    tmp_path: Path, *, alias: bool
) -> None:
    repo = await sample_repo(tmp_path)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        await check_shared_checkout(
            kernel, "local", repo, (tmp_path / "checkout alias") if alias else None
        )


async def test_ending_the_owner_leaves_a_checkout_used_through_an_alias_over_ssh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with computer(tmp_path, monkeypatch) as remote:
        repo = await sample_repo(remote.home)
        async with connected(tmp_path / "local-data", remote) as (kernel, place):
            kernel.contributions.add(HARNESSES, "test", FakeHarness())
            await check_shared_checkout(kernel, place.id, repo, remote.home / "checkout alias")


@pytest.mark.parametrize("missing", [False, True])
async def test_end_checks_the_folder_of_another_session(tmp_path: Path, *, missing: bool) -> None:
    repo = await sample_repo(tmp_path)
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        owner = await create(kernel, place="local", folder=str(repo), workspace="worktree")
        unknown = anyio.Path(tmp_path / "folder of another session")
        await unknown.mkdir()
        await create(kernel, place="local", folder=str(unknown))
        if missing:
            await unknown.rmdir()

        ended = await kernel.call("kernel.sessions.end", {"id": owner["id"]})
        expected = "the folders of other sessions could not be verified" if missing else None
        assert ended["worktree"]["reason"] == expected
        assert await anyio.Path(owner["folder"]).is_dir() is missing


async def test_create_refuses_worktree_outside_a_repository(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        error = await refusal(
            kernel,
            "kernel.sessions.create",
            {
                "harness": "fake",
                "place": "local",
                "folder": str(tmp_path),
                "workspace": "worktree",
            },
        )
        assert (error.code, error.data["reason"]) == (
            REFUSED,
            "The folder is not inside a Git repository",
        )
        assert await listed(kernel) == []


async def test_a_worktree_start_does_not_create_its_missing_source_folder(tmp_path: Path) -> None:
    folder = tmp_path / "missing repository"
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _place):
        error = await refusal(
            kernel,
            "kernel.sessions.create",
            {"harness": "fake", "place": "local", "folder": str(folder), "workspace": "worktree"},
        )
        assert error.code == REFUSED
        assert await listed(kernel) == []
        assert not folder.exists()


async def test_create_refuses_worktree_without_git(tmp_path: Path) -> None:
    async with running_fake(tmp_path / "data", FakeHarness(), NoGitPlace()) as kernel:
        error = await refusal(
            kernel,
            "kernel.sessions.create",
            {
                "harness": "fake",
                "place": "fake",
                "folder": "/work",
                "workspace": "worktree",
            },
        )
        assert (error.code, error.data["reason"]) == (REFUSED, "Git is not installed in this place")
        assert await listed(kernel) == []


async def test_create_refuses_an_existing_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = await sample_repo(tmp_path)
    id = UUID("a7a7a7a7-a7a7-a7a7-a7a7-a7a7a7a7a7a7")
    monkeypatch.setattr("qoqpit.kernel.session_start.uuid4", lambda: id)
    branch = f"session/{id.hex}"
    await git(repo, "branch", branch)
    ref = f"refs/heads/{branch}"
    before = await git(repo, "rev-parse", "--verify", ref)
    harness = FakeHarness()
    async with running(tmp_path / "data", harness) as (kernel, _place):
        error = await refusal(
            kernel,
            "kernel.sessions.create",
            {
                "harness": "fake",
                "place": "local",
                "folder": str(repo),
                "workspace": "worktree",
            },
        )
        assert (error.code, error.data["reason"]) == (
            REFUSED,
            f"The branch {branch} already exists",
        )
        assert await listed(kernel) == []
        assert not harness.launches
        assert await git(repo, "rev-parse", "--verify", ref) == before


def test_the_page_offers_a_worktree_and_explains_why_it_was_kept(
    tmp_path: Path, browser: Browser
) -> None:
    with served(tmp_path / "data", free_port(), FakeHarness()) as server:
        repo = server.run(lambda: sample_repo(tmp_path))
        opened = Opened(browser.new_context(), server.address)
        try:
            page = opened.page
            dialog = page.locator("#create-dialog")
            page.locator("#new-session").click()
            choose_agent(dialog, "fake")
            unfold_advanced(dialog)
            dialog.get_by_label("Place").select_option("local")
            dialog.get_by_label("Folder", exact=True).fill(str(repo))
            expect(dialog.get_by_label("Work in")).to_have_value("worktree")
            dialog.get_by_label("Name").fill("Isolated session")
            dialog.get_by_role("button", name="Start session", exact=True).click()

            expect(page.locator("#title")).to_have_text("Isolated session")
            (created,) = server.call("kernel.sessions.list")["sessions"]
            tree = created["worktree"]
            details = head_menu(page).locator(".menu-text", has_text="Branch ")
            expect(details).to_have_text(f"Branch {tree['branch']}")
            page.keyboard.press("Escape")
            (Path(tree["path"]) / "ignored.txt").write_text("keep this work\n")
            row = opened.row("Isolated session")
            row.hover()
            row.get_by_role("button", name="End Isolated session").click()
            page.locator("#end-dialog").get_by_role("button", name="End session").click()
            expect(row).to_have_class(re.compile(r"\bended\b"))
            details = head_menu(page).locator(".menu-text", has_text="Branch ")
            expect(details).to_contain_text(f"Worktree kept at {tree['path']}")
            expect(details).to_contain_text("because it contains changed or new files")
            page.keyboard.press("Escape")

            page.locator("#new-session").click()
            choose_agent(dialog, "fake")
            unfold_advanced(dialog)
            dialog.get_by_label("Place").select_option("local")
            dialog.get_by_label("Folder", exact=True).fill(str(repo))
            expect(dialog.get_by_label("Work in")).to_have_value("worktree")
            unfold_advanced(dialog)
            dialog.get_by_label("Work in").select_option("folder")
            dialog.get_by_label("Name").fill("Original folder")
            dialog.get_by_role("button", name="Start session", exact=True).click()
            expect(page.locator("#title")).to_have_text("Original folder")
            expect(head_menu(page).locator(".menu-text", has_text="Branch ")).to_have_count(0)
            page.keyboard.press("Escape")
            original = server.call("kernel.sessions.list")["sessions"][-1]
            assert original["folder"] == str(repo)
            assert "worktree" not in original
        finally:
            opened.close()
