"""Starting Claude Code with the person's consent to trust the chosen folder, against the
stand-in's native workspace question."""

import json

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from tests.chats import chat, send, texts
from tests.git_folders import FOLDER_CASES, prepared, unknown_link
from tests.sessions import listed
from tests.test_claude_code_local import Machine, machine
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, state
from tests.test_codex_local import chat as wait_for_chat

pytestmark = claude_marks
claude_machine = machine


@pytest.mark.parametrize("git_root", [False, True], ids=["new-folder", "existing-git-root"])
async def test_start_consents_to_the_selected_claude_workspace_and_sends_the_first_message_once(
    claude_machine: Machine,
    *,
    git_root: bool,
) -> None:
    machine = claude_machine
    before = machine.digest()
    folder = machine.home / "new project" / "nested"
    if git_root:
        await anyio.run_process(["git", "init", "--quiet", str(folder)])
    params = {
        "harness": "claude-code",
        "place": "local",
        "folder": "new project/nested",
        "trustWorkspace": True,
        "operationKey": "start-with-workspace-trust",
        "message": "First prompt",
    }
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await call(kernel, "kernel.sessions.create", **params)
        if session["state"] == "starting":
            assert session["startPending"] is False
        repeated = await call(kernel, "kernel.sessions.create", **params)
        assert repeated["id"] == session["id"]
        id = session["id"]
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        assert len(await listed(kernel)) == 1
        assert folder.is_dir()
        assert set(json.loads((machine.home / ".claude.json").read_text())["projects"]) == {
            str(machine.work),
            str(folder),
        }
        assert machine.digest() == before
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize("case", [*FOLDER_CASES, "project", "git-subfolder-project"])
async def test_start_trusts_the_repository_or_the_project_settings_and_sends_the_first_message(
    claude_machine: Machine, case: str
) -> None:
    machine = claude_machine
    if case == "project":
        folder = root = machine.home / "project"
        folder.mkdir()
    else:
        folder, root = await prepared(machine.home, case.removesuffix("-project"))
    if case.endswith("project"):
        (folder / ".claude").mkdir()
        (folder / ".claude" / "settings.json").write_text('{"permissions": {}}\n')
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(folder),
            trustWorkspace=True,
            message="First prompt",
        )
        id = session["id"]
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        projects = json.loads((machine.home / ".claude.json").read_text())["projects"]
        assert set(projects) == {str(machine.work), str(root)}
        assert projects[str(root)]["hasTrustDialogAccepted"] is True
        await call(kernel, "kernel.sessions.end", id=id)


async def test_start_consents_when_claude_code_words_its_dialog_in_another_case(
    claude_machine: Machine,
) -> None:
    """Claude Code 2.1.345 writes `enter to confirm · esc to cancel` under the dialog."""
    machine = claude_machine
    folder = machine.home / "lowercase"
    (machine.home / ".fixture-workspace-screen").write_text("lowercase")
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(folder),
            trustWorkspace=True,
            message="First prompt",
        )
        id = session["id"]
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        projects = json.loads((machine.home / ".claude.json").read_text())["projects"]
        assert projects[str(folder)]["hasTrustDialogAccepted"] is True
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("parent", "The workspace scope or configuration could not be verified."),
        ("copy", None),
        ("home", "Claude Code may trust a wider workspace."),
        ("configuration", "Claude Code may trust a wider workspace."),
        ("unknown-link", "The workspace scope or configuration could not be verified."),
    ],
)
async def test_start_leaves_trust_to_the_person_when_the_dialog_or_scope_differs(
    claude_machine: Machine, case: str, reason: str | None
) -> None:
    machine = claude_machine
    config = machine.home / ".claude.json"
    original = config.read_bytes()
    folders = {"home": machine.home, "configuration": machine.home / ".claude"}
    folder = folders.get(case, machine.home / "untrusted")
    if case == "unknown-link":
        unknown_link(folder)
    (machine.home / ".fixture-workspace-screen").write_text(case)
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(folder),
            trustWorkspace=True,
        )
        id = session["id"]
        waiting = await state(kernel, id, "waiting")
        assert waiting["waitingFor"] == "permission"
        assert waiting["reason"] is None if reason is None else waiting["reason"].startswith(reason)
        assert (await send(kernel, id, "Keep this message waiting"))["delivery"] == "queued"
        assert config.read_bytes() == original
        assert not (machine.home / ".fixture-workspace-input").exists()
        assert texts((await chat(kernel, id))["waiting"]) == ["Keep this message waiting"]
        await call(kernel, "kernel.sessions.end", id=id)


async def test_workspace_consent_leaves_the_separate_permission_mode_waiting(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    (machine.home / ".fixture-permission-mode").touch()
    folder = machine.home / "ordinary"
    kernel = Kernel(machine.data)
    async with kernel.running():
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="claude-code",
            place="local",
            folder=str(folder),
            permissionMode="manual",
            trustWorkspace=True,
        )
        id = session["id"]
        with anyio.fail_after(10):
            while (await state(kernel, id, "waiting"))["reason"] is not None:  # noqa: ASYNC110 - poll the public API for the separate prompt
                await anyio.sleep(0.1)
        assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"
        assert (await send(kernel, id, "Hold my first message"))["delivery"] == "queued"
        projects = json.loads((machine.home / ".claude.json").read_text())["projects"]
        assert projects[str(folder)]["hasTrustDialogAccepted"] is True
        assert not (machine.home / ".fixture-permission-input").exists()
        assert texts((await chat(kernel, id))["waiting"]) == ["Hold my first message"]
        await call(kernel, "kernel.sessions.end", id=id)
