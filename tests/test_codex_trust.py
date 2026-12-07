"""Starting Codex with the person's consent to trust the chosen folder and the hooks it asks to
review, against the stand-in's native folder question and hooks review."""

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
from tests.git_folders import FOLDER_CASES, prepared, unknown_link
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
HOOKS_REVIEW = "Review hooks in the Codex terminal."
WIDER = "Codex may trust a wider workspace."
UNVERIFIED = "The workspace scope or configuration could not be verified."
EVENTS = ("post_tool_use", "user_prompt_submit")
REVIEW_SCREEN = (
    "\x1b[1m  Hooks need review\x1b[0m\r\n"
    "  \x1b[33m2 hooks are new or changed.\x1b[0m\r\n"
    "  \x1b[2mHooks can run outside the sandbox after you trust them.\x1b[0m\r\n"
    "{status}"
    "{choices}"
    "  {footer}"
)
REVIEW_CHOICES = (
    "1. Review hooks",
    "2. Trust all and continue",
    "3. Continue without trusting (hooks won't run)",
)
REVIEW_FOOTER = "\x1b[1menter\x1b[0;2m confirm \u00b7 \x1b[0;1mesc\x1b[0;2m skip\x1b[0m"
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


def hooks(machine: Machine) -> dict[str, Any]:
    trusted: dict[str, Any] = tomllib.loads(machine.config.read_text()).get("hooks", {})
    state: dict[str, Any] = trusted.get("state", {})
    return state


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


@pytest.mark.parametrize("case", [*FOLDER_CASES, "project"])
async def test_start_trusts_the_repository_or_the_project_and_sends_the_first_message_once(
    codex_machine: Machine, case: str
) -> None:
    machine = codex_machine
    folder, root = await prepared(machine.home, "git-root" if case == "project" else case)
    if case == "project":
        (root / ".codex").mkdir()
        (root / ".codex" / "config.toml").write_text("# harmless\n")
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
            message="First prompt",
        )
        id = session["id"]
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        assert projects(machine) == {str(root): {"trust_level": "trusted"}}
        assert typed(machine) == b"\r"
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("without-consent", None),
        ("home", WIDER),
        ("configuration", WIDER),
        ("repository-at-home", WIDER),
        ("variant", UNVERIFIED),
        ("unknown-link", UNVERIFIED),
    ],
)
async def test_start_leaves_trust_to_the_person_when_consent_or_scope_differs(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch, case: str, reason: str | None
) -> None:
    machine = codex_machine
    before = machine.digest()
    folders = {
        "home": machine.home,
        "configuration": machine.home / ".codex",
        "repository-at-home": machine.home / "inside",
    }
    folder = folders.get(case, machine.home / "untrusted")
    root = folder if case in ("configuration", "without-consent", "variant") else machine.home
    if case == "unknown-link":
        unknown_link(folder)
    else:
        await anyio.run_process(["git", "init", "--quiet", str(root)])
        folder.mkdir(exist_ok=True)
    if case == "variant":
        monkeypatch.setenv("QOQPIT_FIXTURE_TRUST_VARIANT", "1")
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


@pytest.mark.parametrize(
    ("kind", "keys"),
    [("plain", b"\x1b[B\r"), ("git-root", b"\r\x1b[B\r"), ("trusted-git-root", b"\x1b[B\r")],
)
async def test_consent_trusts_the_hooks_codex_asks_to_review_and_sends_the_first_message_once(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch, kind: str, keys: bytes
) -> None:
    machine = codex_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_HOOKS_REVIEW", "1")
    folder = machine.home / "reviewed"
    if kind != "plain":
        await anyio.run_process(["git", "init", "--quiet", str(folder)])
    if kind == "trusted-git-root":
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
            folder="reviewed",
            trustWorkspace=True,
            message="First prompt",
        )
        id = session["id"]
        actual = await wait_for_chat(kernel, id, 2, messages_only=True)
        assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
        await state(kernel, id, "idle")
        listed = machine.home / ".codex" / "hooks.json"
        assert sorted(hooks(machine)) == [f"{listed}:{event}:0:0" for event in EVENTS]
        assert typed(machine) == keys
        assert (str(folder) in projects(machine)) is (kind != "plain")
        await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("without-consent", HOOKS_REVIEW),
        ("variant", HOOKS_REVIEW),
    ],
)
async def test_the_hooks_review_waits_with_its_reason_without_consent_or_on_another_screen(
    codex_machine: Machine, monkeypatch: pytest.MonkeyPatch, case: str, reason: str
) -> None:
    machine = codex_machine
    monkeypatch.setenv("QOQPIT_FIXTURE_HOOKS_REVIEW", "variant" if case == "variant" else "1")
    folder = machine.home / "plain project"
    folder.mkdir()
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
            message="First prompt",
        )
        id = session["id"]
        with anyio.fail_after(10):
            while (await state(kernel, id, "waiting"))["reason"] != reason:  # noqa: ASYNC110 - poll the public API until the check is done
                await anyio.sleep(0.1)
        await anyio.sleep(1)
        waiting = await call(kernel, "kernel.sessions.get", id=id)
        assert (waiting["state"], waiting["waitingFor"], waiting["reason"]) == (
            "waiting",
            "permission",
            reason,
        )
        assert (typed(machine), hooks(machine)) == (b"", {})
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
        assert (typed(machine), hooks(machine)) == (b"3", {})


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
    ("folder", "shown", "note", "root", "selected"),
    [
        ("/work/repo", "/work/repo", "", "/work/repo", True),
        ("/work/repo", "/work/other", "", "/work/repo", None),
        ("/work/repo/inner", "/work/repo/inner", SUBFOLDER, "/work/repo", True),
        ("/work/repo/inner", "/work/repo/inner", SUBFOLDER, "/work/other", None),
        ("/work/repo/inner", "/work/repo/inner", "", "/work/repo", None),
    ],
    ids=["chosen-folder", "other-folder", "subfolder", "other-root", "no-note"],
)
def test_only_the_whole_question_about_the_chosen_folder_is_recognised(
    folder: str, shown: str, note: str, root: str, *, selected: bool | None
) -> None:
    lines = plain_lines(QUESTION.format(shown=shown, note=note).encode())
    assert TRUST.DIALOG.shown(lines)
    assert TRUST.DIALOG.selection(lines, folder, root) is selected
    moved = [line.replace("\u203a 1.", "1.").replace("2. Back", "\u203a 2. Back") for line in lines]
    assert TRUST.DIALOG.selection(moved, folder, root) is (False if selected else None)


@pytest.mark.parametrize(
    ("chosen", "status", "footer", "selected"),
    [
        (0, "", REVIEW_FOOTER, False),
        (1, "", REVIEW_FOOTER, True),
        (2, "", REVIEW_FOOTER, None),
        (1, "  \x1b[2mTrusting hooks...\x1b[0m\r\n", "", None),
    ],
    ids=["review-hooks", "trust-all", "continue-without", "trusting"],
)
def test_only_the_whole_hooks_review_with_a_known_choice_selected_is_recognised(
    chosen: int, status: str, footer: str, *, selected: bool | None
) -> None:
    choices = "".join(
        ("\x1b[1;7m\u203a " if at == chosen else "\x1b[0m  ") + text + "\r\n"
        for at, text in enumerate(REVIEW_CHOICES)
    )
    screen = REVIEW_SCREEN.format(status=status, choices=choices, footer=footer)
    lines = plain_lines(screen.encode())
    assert TRUST.HOOKS.shown(lines)
    assert not TRUST.DIALOG.shown(lines)
    assert TRUST.HOOKS.selection(lines, "/work/repo", "/work/repo") is selected
