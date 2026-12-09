"""A fork: a new session that goes on from a copy of another session's conversation, told it
is a copy, listed right after its original, counted from the copy on, in the same folder or
a new Git worktree, holding its original's notes, the same fork for a repeated operation
key; the original untouched while it works; and a failure at each step, which leaves
nothing behind, nor the copy in its harness's files."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_copies import ConversationCopy, CopyLaunch
from qoqpit.kernel.harnesses import HarnessError, LaunchRequest, Running, Usage
from qoqpit.kernel.places import Place
from qoqpit.kernel.session_groups import SESSION_GROUPS_CHANGED
from qoqpit.kernel.side_chats import FIRST
from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import Ends, FakeHarness, FakeSession, Finishes, Says, Step, Takes
from qoqpit.testing.places import FakePlace
from tests.sessions import CHANGED, create, listed, received, refusal, running
from tests.test_session_worktrees import git, sample_repo
from tests.test_sessions_local import running as running_locally
from tests.test_usage import running as counting
from tests.test_usage import usage_of

pytestmark = pytest.mark.anyio

ASKED = "Draft the release notes."


def answer(text: str) -> list[Step]:
    """An echo, its reply written now and counted as 10 tokens in and 3 out."""
    reply = Usage(f"r-{text}", "fake-small", fresh_input=10, output=3, at=datetime.now(UTC))
    return [Says(f"Echo: {text}", reply), Finishes()]


def texts(page: dict[str, Any]) -> list[tuple[str, str]]:
    return [(e["sender"]["kind"], e["text"]) for e in page["events"] if e["kind"] == "message"]


async def settled(kernel: Kernel) -> None:
    for _ in range(3):
        await anyio.sleep(0.05)
        await anyio.wait_all_tasks_blocked()
    assert kernel


async def main_session(kernel: Kernel, **params: str) -> dict[str, Any]:
    """A session named Release notes with one exchange, as its fake agent played it."""
    session = await create(kernel, name="Release notes", **params)
    await kernel.call("kernel.sessions.send", {"id": session["id"], "text": ASKED})
    await settled(kernel)
    info: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": session["id"]})
    return info


async def chat(kernel: Kernel, id: str) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call("kernel.sessions.chat", {"id": id})
    return found


async def order(kernel: Kernel) -> list[Any]:
    units = (await kernel.call("kernel.sessionGroups.list"))["units"]
    return [u["session"] or (u["group"]["name"], u["group"]["sessions"]) for u in units]


async def test_a_fork_goes_on_from_a_copy_told_what_it_is_right_after_its_original() -> None:
    agent = CopyingFakeHarness(answer=answer)
    async with running(None, agent, FakePlace()) as kernel:
        main = await main_session(kernel)
        other = await create(kernel, name="Build checks")
        watched = Connection()
        kernel.events.subscribe(watched, [CHANGED, SESSION_GROUPS_CHANGED], None)
        fork = await kernel.call("kernel.sessions.fork", {"id": main["id"]})
        await settled(kernel)
        copied = await chat(kernel, fork["id"])
        sessions = [session["id"] for session in await listed(kernel)]
        listing = await order(kernel)
        still = await kernel.call("kernel.sessions.get", {"id": main["id"]})
        events = received(watched)
        main_agent = agent.session(main["id"])

    assert fork["name"] == "Release notes (copy)"
    kept = ("harness", "place", "folder", "model", "kind", "source", "effort")
    assert {key: fork.get(key) for key in kept} == {key: main.get(key) for key in kept}
    assert fork["fork"] == {"session": main["id"], "name": "Release notes", "at": fork["created"]}
    assert fork["conversation"] == f"copy-{fork['id']}" != main["conversation"]
    [(request, copy)] = agent.copies
    assert (request.session, request.resume, copy.conversation) == (
        fork["id"],
        None,
        main["conversation"],
    )
    assert copy.note.startswith(
        'This session is a fork: a copy of the conversation of the session "Release notes"'
    )
    assert "none of its duties" in copy.note
    assert copy.note in agent.launches[fork["id"]].environment["FAKE_INSTRUCTIONS"]
    assert texts(copied) == [("person", ASKED), ("agent", f"Echo: {ASKED}")]
    assert agent.session(fork["id"]).received == []
    assert sessions == [main["id"], other["id"], fork["id"]]
    assert listing == [main["id"], fork["id"], other["id"]]
    assert (still["state"], still["conversation"]) == ("idle", main["conversation"])
    assert main_agent.received == [ASKED]
    assert fork["id"] in {e["payload"]["id"] for e in events if e["topic"] == CHANGED}
    assert any(e["topic"] == SESSION_GROUPS_CHANGED for e in events)


async def test_a_fork_its_harness_did_not_tell_is_told_in_a_hidden_first_message() -> None:
    agent = CopyingFakeHarness(answer=answer, told=False)
    async with running(None, agent, FakePlace()) as kernel:
        main = await main_session(kernel)
        params = {"id": main["id"], "name": "Shortcuts first"}
        fork = await kernel.call("kernel.sessions.fork", params)
        await settled(kernel)
        page = await chat(kernel, fork["id"])

    [(_, copy)] = agent.copies
    assert fork["name"] == "Shortcuts first"
    assert copy.note not in agent.launches[fork["id"]].environment.get("FAKE_INSTRUCTIONS", "")
    assert agent.session(fork["id"]).received == [copy.note + FIRST]
    [told] = [e for e in page["events"] if e["sender"]["kind"] == "kernel"]
    assert (told["text"], told["sender"]["fork"]) == (copy.note + FIRST, True)


async def test_the_original_goes_on_untouched_while_it_works() -> None:
    agent = CopyingFakeHarness()
    async with running(None, agent, FakePlace()) as kernel:
        main = await create(kernel, name="Release notes")
        await kernel.call("kernel.sessions.send", {"id": main["id"], "text": ASKED})
        agent.session(main["id"]).play(Takes(ASKED))
        await settled(kernel)
        launched = agent.launches[main["id"]]
        fork = await kernel.call("kernel.sessions.fork", {"id": main["id"]})
        await kernel.call("kernel.sessions.send", {"id": fork["id"], "text": "Shortcuts first."})
        await settled(kernel)
        working = await kernel.call("kernel.sessions.get", {"id": main["id"]})

    assert working["state"] == "working"
    assert agent.launches[main["id"]] is launched
    assert agent.session(main["id"]).received == [ASKED]
    assert agent.session(fork["id"]).received == ["Shortcuts first."]


async def test_tokens_count_from_the_copy_on_and_earlier_ones_stay_with_the_original() -> None:
    agent = CopyingFakeHarness(answer=answer)
    async with counting(harness=agent) as (kernel, _):
        main = await main_session(kernel)
        fork = await kernel.call("kernel.sessions.fork", {"id": main["id"]})
        await kernel.call("kernel.sessions.send", {"id": fork["id"], "text": "Shortcuts first."})
        own = await usage_of(kernel, fork["id"], lambda usage: usage["tokens"]["output"] > 0)
        await anyio.sleep(0.1)
        counted = {
            id: await kernel.call("kernel.usage.get", {"id": id}) for id in (main["id"], fork["id"])
        }

    assert {u.reply for u in await agent.session(fork["id"]).usage()} == {
        f"r-{ASKED}",
        "r-Shortcuts first.",
    }
    assert own["tokens"]["output"] == 3
    assert counted[main["id"]]["tokens"]["output"] == 3
    assert counted[fork["id"]]["tokens"]["output"] == 3


async def test_a_restart_keeps_the_fork_which_resumes_its_own_copy(tmp_path: Path) -> None:
    agent = CopyingFakeHarness(answer=answer)
    async with running(tmp_path, agent, FakePlace()) as kernel:
        main = await main_session(kernel)
        fork = await kernel.call("kernel.sessions.fork", {"id": main["id"]})
        await settled(kernel)
    async with running(tmp_path, agent, FakePlace()) as kernel:
        await settled(kernel)
        sessions = [(s["id"], s.get("fork", {}).get("session")) for s in await listed(kernel)]
        listing = await order(kernel)

    assert sessions == [(main["id"], None), (fork["id"], main["id"])]
    assert listing == [main["id"], fork["id"]]
    assert len(agent.copies) == 1


async def test_a_harness_that_cannot_copy_offers_no_fork() -> None:
    async with running(None, FakeHarness(answer=answer), FakePlace()) as kernel:
        main = await main_session(kernel)
        refused = await refusal(kernel, "kernel.sessions.fork", {"id": main["id"]})
        options = await refusal(kernel, "kernel.sessions.forkOptions", {"id": main["id"]})
        sessions = await listed(kernel)

    assert refused.data["reason"] == options.data["reason"] == "Fake cannot copy a conversation"
    assert [s["id"] for s in sessions] == [main["id"]]


class Failing(CopyingFakeHarness):
    """Copies that fail where `at` says: at `copy`, or at `notice`, where the copy's agent
    ends before the kernel tells it what it is."""

    def __init__(self, at: str) -> None:
        super().__init__(answer=answer, told=at != "notice")
        self.at = at

    async def copy(
        self, request: LaunchRequest, copy: ConversationCopy, place: Place
    ) -> CopyLaunch:
        if self.at == "copy":
            raise HarnessError("the conversation could not be copied")
        return await super().copy(request, copy, place)

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:
        async with super().open(running, place) as session:
            copied = running.launch.conversation == f"copy-{running.session}"
            if self.at == "notice" and copied and not session.ended:
                session.play(Ends())
            yield session


async def worktrees(repo: Path) -> str:
    return await git(repo, "worktree", "list", "--porcelain")


async def branches(repo: Path) -> str:
    return await git(repo, "branch", "--format=%(refname:short)")


async def test_a_fork_in_a_new_worktree_has_its_own_folder_and_branch(tmp_path: Path) -> None:
    repo, folder = await sample_repo(tmp_path), tmp_path / "sample-release"
    agent = CopyingFakeHarness(answer=answer)
    async with running_locally(tmp_path / "data", agent) as (kernel, _place):
        main = await main_session(kernel, place="local", folder=str(repo))
        other = await create(kernel, name="Build checks", place="local", folder=str(repo))
        group = {"name": "acme-shop", "sessions": [main["id"], other["id"]]}
        await kernel.call("kernel.sessionGroups.create", group)
        options = await kernel.call("kernel.sessions.forkOptions", {"id": main["id"]})
        params = {"id": main["id"], "workspace": "worktree", "folder": str(folder)}
        params["branch"] = "release-notes-copy"
        fork = await kernel.call("kernel.sessions.fork", params)
        listing = await order(kernel)
        launched = agent.launches[fork["id"]]

    assert options == {
        "folder": str(repo),
        "worktree": True,
        "suggested": f"{repo}-release-notes",
        "base": "main",
    }
    assert fork["folder"] == str(folder) == launched.folder
    assert fork["worktree"]["branch"] == "release-notes-copy"
    assert await git(folder, "branch", "--show-current") == "release-notes-copy"
    assert listing == [("acme-shop", [main["id"], fork["id"], other["id"]])]


async def test_a_harness_whose_copy_stays_in_its_folder_offers_no_worktree(tmp_path: Path) -> None:
    repo = await sample_repo(tmp_path)
    agent = CopyingFakeHarness(answer=answer, in_folder=True)
    before = await worktrees(repo)
    async with running_locally(tmp_path / "data", agent) as (kernel, _place):
        main = await main_session(kernel, place="local", folder=str(repo))
        options = await kernel.call("kernel.sessions.forkOptions", {"id": main["id"]})
        params = {"id": main["id"], "workspace": "worktree"}
        refused = await refusal(kernel, "kernel.sessions.fork", params)
        same = await kernel.call("kernel.sessions.fork", {"id": main["id"]})

    reason = "Fake goes on from a copy only in the original's folder"
    assert options == {"folder": str(repo), "worktree": False, "reason": reason}
    assert (refused.data["reason"], refused.data["step"]) == (reason, "worktree")
    assert same["folder"] == str(repo)
    assert await worktrees(repo) == before


async def no_notes(_: str, __: str) -> None:
    raise RuntimeError("the notes could not be read")


@pytest.mark.parametrize("step", ["folder", "branch", "copy", "notice", "notes"])
async def test_a_failed_fork_leaves_nothing_behind_and_says_why(tmp_path: Path, step: str) -> None:
    repo, folder = await sample_repo(tmp_path), tmp_path / "sample-release"
    if step == "folder":
        folder.mkdir()
    if step == "branch":
        await git(repo, "branch", "release-notes-copy")
    agent = Failing("notice" if step == "notice" else "copy" if step == "copy" else "none")
    async with running_locally(tmp_path / "data", agent) as (kernel, _place):
        main = await main_session(kernel, place="local", folder=str(repo))
        if step == "notes":
            kernel.sessions.copies.share_notes = no_notes
        before = (await worktrees(repo), await branches(repo))
        params = {"id": main["id"], "workspace": "worktree", "folder": str(folder)}
        params["branch"] = "release-notes-copy"
        refused = await refusal(kernel, "kernel.sessions.fork", params)
        sessions = [s["id"] for s in await listed(kernel)]
        listing = await order(kernel)
        usage = await kernel.call("kernel.usage.list")
        after = (await worktrees(repo), await branches(repo))

    reasons = {
        "folder": (f"The folder {folder} already exists", "worktree"),
        "branch": ("The branch release-notes-copy already exists", "worktree"),
        "copy": ("the agent did not start: the conversation could not be copied", "copy"),
        "notice": ("the fork was not told it is a copy: ", "notice"),
        "notes": ("the fork was not given its original's notes: the notes could not", "notes"),
    }
    reason, at = reasons[step]
    assert refused.data["reason"].startswith(reason)
    assert refused.data["step"] == at
    assert "left" not in refused.data
    if step == "folder":
        hint = (refused.data["field"], refused.data["hint"])
        assert hint == ("folder", "This folder already exists.")
    assert sessions == [main["id"]]
    assert listing == [main["id"]]
    assert [u["session"] for u in usage["sessions"]] == [main["id"]]
    assert after == before
    assert folder.exists() is (step == "folder")
    discarded = [(copy.conversation, copy.folder) for copy in agent.discarded]
    if step in {"notice", "notes"}:
        [(conversation, at)] = discarded
        assert (conversation.startswith("copy-"), at) == (True, str(folder))
    else:
        assert discarded == []


async def test_a_fork_repeated_with_its_operation_key_is_the_same_fork() -> None:
    agent = CopyingFakeHarness(answer=answer)
    async with running(None, agent, FakePlace()) as kernel:
        main = await main_session(kernel)
        params = {"id": main["id"], "operationKey": "fork-1"}
        first = await kernel.call("kernel.sessions.fork", params)
        again = await kernel.call("kernel.sessions.fork", params)
        other = await refusal(kernel, "kernel.sessions.fork", {**params, "name": "Other"})
        sessions = [s["id"] for s in await listed(kernel)]

    assert again["id"] == first["id"]
    assert len(agent.copies) == 1
    assert other.data["reason"] == "the operation key was already used with different input"
    assert sessions == [main["id"], first["id"]]


async def test_a_fork_holds_the_notes_its_original_holds_and_is_told_of_them() -> None:
    agent = CopyingFakeHarness(answer=answer)
    async with running(None, agent, FakePlace()) as kernel:
        main = await main_session(kernel)
        note = {"id": "plan", "title": "Plan", "content": "<p>Plan</p>", "session": main["id"]}
        await kernel.call("kernel.notes.create", note)
        await kernel.call("kernel.notes.create", {**note, "id": "other", "session": None})
        fork = await kernel.call("kernel.sessions.fork", {"id": main["id"]})
        await settled(kernel)
        plan = await kernel.call("kernel.notes.get", {"id": "plan"})
        other = await kernel.call("kernel.notes.get", {"id": "other"})
        held = await kernel.call("kernel.notes.list", {"session": fork["id"]})
        page = await chat(kernel, fork["id"])

    assert plan["holders"] == [main["id"], fork["id"]]
    assert other["holders"] == []
    assert [n["id"] for n in held["notes"]] == ["plan"]
    told = [text for sender, text in texts(page) if sender == "kernel"]
    assert any('the note "Plan" (plan)' in text and "forked from" in text for text in told)
