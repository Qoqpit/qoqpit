"""Starting Codex with the person's consent to trust the chosen folder, against the stand-in's
native folder question and its hooks review."""

import base64
import tomllib
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.workspace_trust import plain_lines
from tests.chats import chat, send, texts
from tests.codex import load
from tests.test_codex_local import Machine, call, machine, state
from tests.test_codex_local import chat as wait_for_chat
from tests.test_codex_local import pytestmark as codex_marks

pytestmark = codex_marks
codex_machine = machine
TERMINAL, TRUST = load("terminal"), load("workspace_trust")
RULE = "\x1b[38;5;244m" + "\u2500" * 80 + "\r\n"
BANNER = (
    "  \x1b[38;5;75m>_ \x1b[1m\x1b[39mOpenAI Codex\x1b[0;2m (v0.174.0)\x1b[0m\r\n"
    "     \x1b[2m/work/repo\x1b[0m\r\n"
    + RULE
    + "\x1b[1m\x1b[39m\u203a\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\r\n"
    + RULE
)
LOADING = BANNER + "\x1b[39m  \x1b[1m?\x1b[0m for shortcuts"
READY = (
    BANNER
    + "\x1b[39m  \x1b[38;5;223mGPT-6.2-Sol medium\x1b[39m \u00b7 "
    + "\x1b[38;5;151m/work/repo\x1b[39m\r\n"
    + "  \x1b[1m\u2190\x1b[0m for agents \u00b7 \x1b[1m?\x1b[0m for shortcuts"
)
QUESTION = (
    "\x1b[1m  Folder access\x1b[0m\r\n"
    "  \x1b[2m{shown}\x1b[0m\r\n"
    "{note}"
    "  Trust this folder? Codex can read, edit, and run files here, subject to your\r\n"
    "  permission settings. Folder settings can run code automatically, even\r\n"
    "  without a model request. Continue only if you trust these files. Your trust\r\n"
    "  decision will be saved.\r\n"
    "\x1b[1;7m\u203a 1. Trust and continue\r\n"
    "\x1b[0m  2. Back to Agent Command Center\r\n"
    "  \x1b[1menter\x1b[0;2m continue \u00b7 \x1b[0;1mesc\x1b[0;2m back \u00b7 "
    "\x1b[0;1m^c\x1b[0;2m quit\x1b[0m"
)
SUBFOLDER = (
    "  Note: You\u2019re in a subdirectory of a Git project. Trusting will apply to the\r\n"
    "  repository root:\r\n"
    "  /work/repo\r\n"
)


def quick(kernel: Kernel) -> None:
    harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
    harness.timing = type(harness.timing)(check=0.1, quiet=0.5, find=1)


def projects(machine: Machine) -> dict[str, Any]:
    trusted: dict[str, Any] = tomllib.loads(machine.config.read_text()).get("projects", {})
    return trusted


def typed(machine: Machine) -> bytes:
    """The keys the stand-in's folder question and hooks review were given."""
    keys = machine.home / ".codex" / "fixture-keys"
    return keys.read_bytes() if keys.exists() else b""


@pytest.mark.parametrize("git_root", [False, True], ids=["plain-folder", "git-root"])
async def test_start_consents_to_the_selected_codex_folder_and_sends_the_first_message_once(
    codex_machine: Machine, *, git_root: bool
) -> None:
    machine = codex_machine
    folder = machine.home / "new project"
    if git_root:
        await anyio.run_process(["git", "init", "--quiet", str(folder)])
    params = {
        "harness": "codex",
        "place": "local",
        "folder": "new project",
        "trustWorkspace": True,
        "operationKey": "start-with-folder-trust",
        "message": "First prompt",
    }
    kernel = Kernel(machine.data)
    async with kernel.running():
        quick(kernel)
        session = await call(kernel, "kernel.sessions.create", **params)
        repeated = await call(kernel, "kernel.sessions.create", **params)
        assert repeated["id"] == session["id"]
        id = session["id"]
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        assert folder.is_dir()
        assert projects(machine) == ({str(folder): {"trust_level": "trusted"}} if git_root else {})
        assert typed(machine) == (b"\r" if git_root else b"")
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("without-consent", None),
        ("git-subfolder", "Codex may trust a wider workspace."),
        ("project", "Project configuration can load permissions, hooks or helpers."),
    ],
)
async def test_start_leaves_trust_to_the_person_when_consent_or_scope_differs(
    codex_machine: Machine, case: str, reason: str | None
) -> None:
    machine = codex_machine
    before = machine.digest()
    root = machine.home / "untrusted"
    await anyio.run_process(["git", "init", "--quiet", str(root)])
    folder = root / "inner" if case == "git-subfolder" else root
    folder.mkdir(exist_ok=True)
    if case == "project":
        (root / ".codex").mkdir()
        (root / ".codex" / "config.toml").write_text('approval_policy = "never"\n')
    kernel = Kernel(machine.data)
    async with kernel.running():
        quick(kernel)
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(folder),
            trustWorkspace=case != "without-consent",
        )
        id = session["id"]
        waiting = await state(kernel, id, "waiting")
        assert waiting["waitingFor"] == "permission"
        assert waiting["reason"] is None if reason is None else waiting["reason"].startswith(reason)
        assert (await send(kernel, id, "Keep this message waiting"))["delivery"] == "queued"
        await anyio.sleep(1)
        assert (await call(kernel, "kernel.sessions.get", id=id))["state"] == "waiting"
        assert machine.digest() == before
        assert typed(machine) == b""
        assert texts((await chat(kernel, id))["waiting"]) == ["Keep this message waiting"]


@pytest.mark.parametrize("trusted", [False, True], ids=["answered-folder", "trusted-folder"])
async def test_folder_consent_leaves_the_hooks_review_waiting(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch, *, trusted: bool
) -> None:
    machine = codex_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_HOOKS_REVIEW", "1")
    folder = machine.home / "reviewed"
    await anyio.run_process(["git", "init", "--quiet", str(folder)])
    if trusted:
        with machine.config.open("a", encoding="utf-8") as config:
            config.write(f'\n[projects."{folder}"]\ntrust_level = "trusted"\n')
    kernel = Kernel(machine.data)
    async with kernel.running():
        quick(kernel)
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(folder),
            trustWorkspace=True,
            message="Hold my first message",
        )
        id = session["id"]
        with anyio.fail_after(10):
            while (await state(kernel, id, "waiting"))["reason"] is not None:  # noqa: ASYNC110 - poll the public API for the separate question
                await anyio.sleep(0.1)
        await anyio.sleep(1)
        waiting = await call(kernel, "kernel.sessions.get", id=id)
        assert (waiting["state"], waiting["waitingFor"]) == ("waiting", "permission")
        assert projects(machine) == {str(folder): {"trust_level": "trusted"}}
        assert typed(machine) == (b"" if trusted else b"\r")
        assert texts((await chat(kernel, id))["waiting"]) == ["Hold my first message"]


async def test_a_new_plain_folder_starts_once_the_person_continues_past_the_hooks_review(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = codex_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_HOOKS_REVIEW", "1")
    kernel = Kernel(machine.data)
    async with kernel.running():
        quick(kernel)
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder="plain project",
            trustWorkspace=True,
            message="First prompt",
        )
        id = session["id"]
        waiting = await state(kernel, id, "waiting")
        assert (waiting["waitingFor"], waiting["reason"]) == ("permission", None)
        assert texts((await chat(kernel, id))["waiting"]) == ["First prompt"]
        await call(
            kernel,
            "kernel.terminals.send",
            place="local",
            name=session["terminal"],
            data=base64.b64encode(b"3").decode(),
        )
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        assert (machine.home / "plain project").is_dir()
        assert projects(machine) == {}
        assert typed(machine) == b"3"


@pytest.mark.parametrize(("screen", "ready"), [(LOADING, False), (READY, True)])
def test_the_box_codex_draws_while_it_loads_is_not_its_composer(
    screen: str, *, ready: bool
) -> None:
    lines, composer = TERMINAL.read_composer(screen.encode(), b"")
    assert (composer, TERMINAL.composer_text(screen.encode(), lines, None)) == (
        ready,
        "" if ready else None,
    )


@pytest.mark.parametrize(
    ("shown", "note", "selected"),
    [
        ("/work/repo", "", True),
        ("/work/other", "", None),
        ("/work/repo/inner", SUBFOLDER, None),
    ],
    ids=["chosen-folder", "other-folder", "subfolder"],
)
def test_only_the_whole_question_about_the_chosen_folder_is_recognised(
    shown: str, note: str, *, selected: bool | None
) -> None:
    lines = plain_lines(QUESTION.format(shown=shown, note=note).encode())
    assert TRUST.DIALOG.shown(lines)
    folder = "/work/repo/inner" if note else "/work/repo"
    assert TRUST.DIALOG.selection(lines, folder) is selected
    moved = [line.replace("\u203a 1.", "1.").replace("2. Back", "\u203a 2. Back") for line in lines]
    assert TRUST.DIALOG.selection(moved, folder) is (False if selected else None)
