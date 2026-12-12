"""The Tasks feature through its public API, with private repositories and a stand-in for gh."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness, Finishes
from tests.sessions import received, refusal
from tests.sessions import running as running_fake
from tests.test_session_worktrees import GitPlace, git, sample_repo

pytestmark = pytest.mark.anyio
REPO = "example/private"
KIND = "task-worker"
URL = f"https://github.com/{REPO}/issues/"
GH = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
login = os.environ.get("QOQPIT_TASKS_LOGIN", "operator")
file = Path(os.environ["QOQPIT_TASKS_FIXTURE"])
data = json.loads(file.read_text())
with file.with_suffix(".calls").open("a") as calls:
    calls.write(json.dumps(args) + "\\n")
if args == ["api", "user", "--jq", ".login"]:
    if not login:
        raise SystemExit(1)
    print(login)
elif args[:5] == ["api", "--paginate", "--slurp", "-X", "GET"]:
    assert args[6:] == ["-f", "state=open", "-f", f"assignee={login}", "-F", "per_page=100"]
    issues = data[args[5].removeprefix("repos/").removesuffix("/issues")]
    print(json.dumps([issues[:1], issues[1:]]))
elif len(args) == 2 and args[0] == "api":
    repository, number = args[1].removeprefix("repos/").split("/issues/")
    print(json.dumps(next(issue for issue in data[repository] if issue["number"] == int(number))))
else:
    raise SystemExit("Unexpected gh invocation")
"""


def issue(number: int, assignee: str = "operator", *, state: str = "open") -> dict[str, Any]:
    return {
        "number": number,
        "title": f"Review work {number}",
        "body": "Issue description.\n\nSecond paragraph.",
        "html_url": f"{URL}{number}",
        "state": state,
        "assignees": [{"login": assignee}],
    }


def issues_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(GH)
    gh.chmod(0o700)
    file = tmp_path / "issues.json"
    put_issues(file, issue(1), issue(2), issue(3), issue(4, "somebody"), issue(5))
    monkeypatch.setenv("QOQPIT_TASKS_FIXTURE", str(file))
    monkeypatch.setenv("PATH", str(bin_dir), prepend=":")
    return file


def put_issues(file: Path, *issues: dict[str, Any], repository: str = REPO) -> None:
    temporary = file.with_suffix(".new")
    temporary.write_text(json.dumps({repository: issues}))
    temporary.replace(file)


def kind_file(data: Path) -> None:
    kinds = data / "agent-kinds"
    kinds.mkdir(parents=True)
    (kinds / f"{KIND}.md").write_text(
        "---\nid: task-worker\nname: Task worker\nharness: fake\n---\nWork on a task.\n"
    )


async def prepare_tasks(kernel: Kernel, repo: Path) -> None:
    for key, value in {
        "repositories": f"{REPO}={repo}",
        "agentKind": KIND,
        "place": "fake",
        "maxWorking": 1,
    }.items():
        await kernel.call("kernel.settings.set", {"key": f"tasks.{key}", "value": value})
    await kernel.call("tasks.list", {"refresh": True})


async def wait_for_task(kernel: Kernel, number: int, state: str) -> dict[str, Any]:
    with anyio.fail_after(8):
        while True:
            result = await kernel.call("tasks.list")
            tasks: list[dict[str, Any]] = result["tasks"]
            task = next((task for task in tasks if task["number"] == number), None)
            if task is not None and task["state"] == state:
                return task
            await anyio.sleep(0.025)


async def start(kernel: Kernel, number: int) -> dict[str, Any]:
    started: dict[str, Any] = await kernel.call(
        "tasks.start", {"repository": REPO, "number": number}
    )
    return started


async def test_tasks_keep_fifo_across_restart_and_remove_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", await sample_repo(tmp_path)
    kind_file(data)
    harness = FakeHarness(answer=lambda _text: [Finishes()])
    place = GitPlace(tmp_path / "worktrees")
    async with running_fake(data, harness, place) as kernel:
        await prepare_tasks(kernel, repo)
        result = await kernel.call("tasks.list")
        assert [task["number"] for task in result["tasks"]] == [1, 2, 3, 5]
        await start(kernel, 1)
        first = await wait_for_task(kernel, 1, "working")
        await start(kernel, 2)
        await start(kernel, 3)
        await start(kernel, 5)
        await wait_for_task(kernel, 2, "waiting")
        await wait_for_task(kernel, 3, "waiting")
        duplicate = await refusal(kernel, "tasks.start", {"repository": REPO, "number": 2})
        assert "already" in duplicate.data["reason"]
        session = await kernel.call("kernel.sessions.get", {"id": first["session"]})
        assert session["kind"] == KIND
        assert session["place"] == "fake"
        assert (
            await git(Path(session["folder"]), "branch", "--show-current") == "task-1-review-work-1"
        )
        assert session["worktree"]["repository"] == str(repo)

    storage = data / "plugin-data" / "tasks"
    kept = storage / "kept" / "tasks.json"
    legacy = storage / "private" / kept.name
    original = json.loads(kept.read_bytes())
    legacy.parent.mkdir(exist_ok=True)
    kept.replace(legacy)

    async with running_fake(data, harness, place) as kernel:
        await wait_for_task(kernel, 3, "waiting")
        assert (await wait_for_task(kernel, 1, "working"))["session"] == first["session"]
        assert json.loads(kept.read_bytes()) == original
        await kernel.call("tasks.remove", {"repository": REPO, "number": 5})
        await wait_for_task(kernel, 5, "notStarted")

        await kernel.call("kernel.sessions.end", {"id": first["session"]})
        await wait_for_task(kernel, 1, "finished")
        second = await wait_for_task(kernel, 2, "working")
        assert second["session"] != first["session"]
        await wait_for_task(kernel, 3, "waiting")

        put_issues(file, issue(1), issue(2, "somebody"), issue(3))
        await kernel.call("tasks.list", {"refresh": True})
        assert (await wait_for_task(kernel, 2, "working"))["session"] == second["session"]
        put_issues(file, issue(1), issue(2, state="closed"), issue(3))
        await kernel.call("tasks.list", {"refresh": True})
        assert (await wait_for_task(kernel, 2, "finished"))["session"] == second["session"]
        await wait_for_task(kernel, 3, "working")
        assert (await kernel.call("kernel.sessions.get", {"id": second["session"]}))[
            "state"
        ] != "ended"


async def test_tasks_replay_the_same_create_after_a_lost_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", await sample_repo(tmp_path)
    kind_file(data)
    harness = FakeHarness(answer=lambda _text: [Finishes()])
    place = GitPlace(tmp_path / "worktrees")
    accepted: dict[str, Any] = {}
    sent: list[dict[str, Any]] = []
    dropped = anyio.Event()

    async with running_fake(data, harness, place) as kernel:
        await prepare_tasks(kernel, repo)
        call = kernel.call

        async def drop_reply(method: str, params: dict[str, Any] | None = None) -> Any:
            result = await call(method, params)
            if method == "kernel.sessions.create" and params is not None:
                sent.append(params)
                accepted.update(result)
                dropped.set()
                raise RpcError(-32603, "Synthetic lost reply")
            return result

        monkeypatch.setattr(kernel, "call", drop_reply)
        await start(kernel, 1)
        with anyio.fail_after(8):
            await dropped.wait()

    async with running_fake(data, harness, place) as kernel:
        call = kernel.call

        async def observe_replay(method: str, params: dict[str, Any] | None = None) -> Any:
            if method == "kernel.sessions.create" and params is not None:
                sent.append(params)
            return await call(method, params)

        monkeypatch.setattr(kernel, "call", observe_replay)
        recovered = await wait_for_task(kernel, 1, "working")
        session = accepted["id"]
        assert recovered["session"] == session
        assert sent == [sent[0], sent[0]]
        assert sent[0]["operationKey"]
        different = sent[0] | {"worktreeBranch": "task-1-different"}
        mismatch = await refusal(kernel, "kernel.sessions.create", different)
        assert mismatch.data["id"] == session
        assert "different input" in mismatch.data["reason"]
        assert [row["id"] for row in (await kernel.call("kernel.sessions.list"))["sessions"]] == [
            session
        ]
        assert (await git(repo, "branch", "--format=%(refname:short)")).splitlines() == [
            "main",
            "task-1-review-work-1",
        ]
        assert harness.session(session).received == [
            f"Review work 1\n\nIssue description.\n\nSecond paragraph.\n\n{URL}1"
        ]


async def test_tasks_use_the_original_session_reported_as_uncertain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", await sample_repo(tmp_path)
    kind_file(data)
    harness = FakeHarness(answer=lambda _text: [Finishes()])
    async with running_fake(data, harness, GitPlace(tmp_path / "worktrees")) as kernel:
        await prepare_tasks(kernel, repo)
        call = kernel.call
        observed: list[str] = []

        async def uncertain_reply(method: str, params: dict[str, Any] | None = None) -> Any:
            result = await call(method, params)
            if method == "kernel.sessions.create":
                observed.append(result["id"])
                raise RpcError(
                    -32004,
                    "Refused",
                    {
                        "reason": "Synthetic uncertain reply",
                        "operation": "uncertain",
                        "id": result["id"],
                    },
                )
            return result

        monkeypatch.setattr(kernel, "call", uncertain_reply)
        await start(kernel, 1)
        linked = await wait_for_task(kernel, 1, "working")
        assert observed == [linked["session"]]
        assert linked["reason"] == "Synthetic uncertain reply"
        assert len(harness.session(linked["session"]).received) == 1


async def test_disabling_tasks_withdraws_its_api_without_losing_its_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", await sample_repo(tmp_path)
    kind_file(data)
    harness = FakeHarness(answer=lambda _text: [Finishes()])
    async with running_fake(data, harness, GitPlace(tmp_path / "worktrees")) as kernel:
        await prepare_tasks(kernel, repo)
        await start(kernel, 1)
        first = await wait_for_task(kernel, 1, "working")
        await start(kernel, 2)
        await kernel.call("kernel.plugins.disable", {"id": "tasks"})
        assert (await refusal(kernel, "tasks.list", {})).code == -32601
        assert "tasks" not in {
            screen["id"] for screen in (await kernel.call("kernel.screens.list"))["screens"]
        }
        await kernel.call("kernel.sessions.end", {"id": first["session"]})
        assert list(harness.sessions) == [first["session"]]
        await kernel.call("kernel.plugins.enable", {"id": "tasks"})
        await wait_for_task(kernel, 1, "finished")
        await wait_for_task(kernel, 2, "working")


@pytest.mark.parametrize("branch", ["bad..name", "-invalid", "invalid\0name", "occupied", "HEAD"])
async def test_explicit_worktree_branch_is_validated_without_reserving_a_session(
    tmp_path: Path, branch: str
) -> None:
    repo = await sample_repo(tmp_path)
    await git(repo, "branch", "occupied")
    harness = FakeHarness()
    async with running_fake(tmp_path / "data", harness, GitPlace(tmp_path / "worktrees")) as kernel:
        params = {
            "harness": "fake",
            "place": "fake",
            "folder": str(repo),
            "workspace": "worktree",
            "worktreeBranch": branch,
            "operationKey": "branch-validation",
        }
        result = await refusal(kernel, "kernel.sessions.create", params)
        assert result.code == -32004
        assert "branch" in result.data["reason"]
        assert (await kernel.call("kernel.sessions.list"))["sessions"] == []
        assert (await git(repo, "branch", "--format=%(refname:short)")).splitlines() == [
            "main",
            "occupied",
        ]
        folder = await refusal(kernel, "kernel.sessions.create", params | {"workspace": "folder"})
        assert "requires the worktree workspace" in folder.data["reason"]


async def test_tasks_keep_an_open_queue_position_on_a_source_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", await sample_repo(tmp_path)
    kind_file(data)
    harness = FakeHarness()
    async with running_fake(data, harness, GitPlace(tmp_path / "worktrees")) as kernel:
        await prepare_tasks(kernel, repo)
        defaults = await kernel.call("kernel.settings.list")
        assert (
            next(row for row in defaults["settings"] if row["key"] == "tasks.maxWorking")["default"]
            == 3
        )
        await start(kernel, 1)
        first = await wait_for_task(kernel, 1, "working")
        await start(kernel, 2)

        put_issues(file, issue(1), issue(3))
        result = await kernel.call("tasks.list", {"refresh": True})
        assert list(result["errors"]) == [f"{REPO}#2"]
        await kernel.call("kernel.sessions.end", {"id": first["session"]})
        await wait_for_task(kernel, 1, "finished")
        waiting = await wait_for_task(kernel, 2, "waiting")
        assert waiting["canRemove"] is True

        put_issues(file, issue(1), issue(2, state="closed"), issue(3))
        await kernel.call("tasks.list", {"refresh": True})
        closed = await wait_for_task(kernel, 2, "finished")
        assert closed["session"] is None
        assert list(harness.sessions) == [first["session"]]


async def test_failed_task_start_keeps_its_issue_available_for_correction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_file(tmp_path, monkeypatch)
    data, repo = tmp_path / "data", await sample_repo(tmp_path)
    kind_file(data)
    harness = FakeHarness()
    async with running_fake(data, harness, GitPlace(tmp_path / "worktrees")) as kernel:
        await prepare_tasks(kernel, repo)
        invalid_setting = await refusal(
            kernel,
            "kernel.settings.set",
            {
                "key": "tasks.repositories",
                "value": "example/private,Example/Private",
            },
        )
        assert "listed twice" in invalid_setting.data["reason"]
        invalid_folder = await refusal(
            kernel,
            "tasks.start",
            {
                "repository": REPO,
                "number": 1,
                "folder": "",
            },
        )
        assert "repository folder" in invalid_folder.data["reason"]
        await kernel.call("kernel.settings.set", {"key": "tasks.harness", "value": "fake"})
        await kernel.call(
            "tasks.start",
            {
                "repository": REPO,
                "number": 1,
                "kind": "helpful-assistant",
                "folder": str(repo / "missing"),
            },
        )
        failed = await wait_for_task(kernel, 1, "notStarted")
        assert failed["canStart"]
        assert failed["reason"]
        assert harness.sessions == {}
        await kernel.call(
            "tasks.start", {"repository": REPO, "number": 1, "kind": "helpful-assistant"}
        )
        working = await wait_for_task(kernel, 1, "working")
        session = await kernel.call("kernel.sessions.get", {"id": working["session"]})
        assert (session["kind"], session["harness"]) == ("helpful-assistant", "fake")


async def test_startup_without_repositories_does_not_publish_a_tasks_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = issues_file(tmp_path, monkeypatch)
    kernel = Kernel()
    connection = Connection()
    async with kernel.running():
        kernel.events.subscribe(connection, ["tasks.changed"], 0)
        snapshot = await kernel.call("tasks.list", {"refresh": True})

        assert snapshot["loading"] is False
        assert snapshot["tasks"] == []
        assert received(connection) == []
        assert not file.with_suffix(".calls").exists()


async def test_an_empty_repository_finishes_loading_and_publishes_errors_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = issues_file(tmp_path, monkeypatch)
    put_issues(file)
    kernel = Kernel()
    connection = Connection()
    await kernel.start()
    await kernel.call("kernel.settings.set", {"key": "tasks.repositories", "value": REPO})
    assert (await kernel.call("tasks.list"))["loading"] is True
    kernel.events.subscribe(connection, ["tasks.changed"], None)

    async with kernel.running():
        ready = await kernel.call("tasks.list", {"refresh": True})
        assert ready["loading"] is False
        assert ready["tasks"] == []
        assert ready["errors"] == {}
        assert [event["topic"] for event in received(connection)] == ["tasks.changed"]

        unavailable = file.with_suffix(".unavailable")
        unavailable.write_text("{}")
        unavailable.replace(file)
        failed = await kernel.call("tasks.list", {"refresh": True})
        assert list(failed["errors"]) == [REPO]
        assert [event["topic"] for event in received(connection)] == ["tasks.changed"]

        put_issues(file)
        recovered = await kernel.call("tasks.list", {"refresh": True})
        assert recovered == ready
        assert [event["topic"] for event in received(connection)] == ["tasks.changed"]
