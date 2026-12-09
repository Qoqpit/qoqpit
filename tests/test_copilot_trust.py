"""Starting Copilot with the person's consent to trust the chosen folder, against the stand-in's
native folder question, drawn as Copilot 1.0.122 draws it in the captures of `fixtures/copilot`."""

import base64
import runpy
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.kernel.terminal_order import TerminalInputOrder
from qoqpit.kernel.workspace_trust import plain_lines
from tests.chats import chat, send, texts
from tests.places import own_tmux
from tests.test_codex_local import call, state
from tests.test_codex_local import chat as wait_for_chat
from tests.test_copilot_local import pytestmark as copilot_marks

pytestmark = copilot_marks
CAPTURES = Path(__file__).with_name("fixtures") / "copilot"
DIALOG = runpy.run_path(str(BUILT_IN / "copilot" / "workspace_trust.py"))["DIALOG"]
STAND_IN = runpy.run_path(str(Path(__file__).with_name("copilot_stand_in_trust.py")))
CAPTURED = "/tmp/qq165/f"  # noqa: S108 - the folder the captures name, never opened
PLAIN = f"{CAPTURED}/plain"
SPACED = (
    f"{CAPTURED}/a-rather-long-folder-name-for-the-test/with spaces inside"
    "/and-another-level-of-depth-here"
)
LONG = (
    f"{CAPTURED}/pytest-of-vscode/pytest-1234/test_start_consents_to_the_selected_copilot_folder0"
    "/home/new-project"
)
REPORTS = (CAPTURES / "xterm-reports.bin").read_bytes()
WIDER = "Copilot may trust a wider folder."
UNVERIFIED = "The folder or its configuration could not be verified."


def captured(name: str) -> str:
    return (CAPTURES / f"folder-trust-{name}.txt").read_text()


def from_box(screen: str) -> list[str]:
    lines = plain_lines(screen.encode())
    top = max(
        at
        for at, line in enumerate(lines[:-1])
        if line.startswith("╭") and "Confirm folder trust" in lines[at + 1]
    )
    return lines[top:]


@pytest.mark.parametrize(
    ("name", "folder", "selected"),
    [
        ("80x50", PLAIN, True),
        ("80x24", PLAIN, True),
        ("50x50", PLAIN, True),
        ("50x24", PLAIN, None),
        ("80x24-scrolled-down", PLAIN, None),
        ("spaced-path-80x40", SPACED, True),
        ("long-path-80x40", LONG, True),
    ],
)
def test_only_the_whole_question_about_the_chosen_folder_is_recognised(
    name: str, folder: str, *, selected: bool | None
) -> None:
    screen = captured(name)
    lines = plain_lines(screen.encode())
    moved = screen.replace("\u276f 1. Yes", "  1. Yes").replace("  2. Yes", "\u276f 2. Yes")

    assert DIALOG.shown(lines)
    assert DIALOG.selection(lines, folder, folder) is selected
    assert DIALOG.selection(lines, f"{CAPTURED}/other", f"{CAPTURED}/other") is None
    assert DIALOG.selection(lines, folder, CAPTURED) is None
    assert DIALOG.selection(plain_lines(moved.encode()), folder, folder) is (
        False if selected else None
    )
    assert not DIALOG.shown(lines[:1] + lines[2:])


@pytest.mark.parametrize(
    ("name", "folder", "columns", "rows"),
    [
        ("80x50", PLAIN, 80, 50),
        ("80x24", PLAIN, 80, 24),
        ("50x50", PLAIN, 50, 50),
        ("50x24", PLAIN, 50, 24),
        ("spaced-path-80x40", SPACED, 80, 40),
        ("long-path-80x40", LONG, 80, 40),
    ],
)
def test_the_stand_in_asks_as_copilot_draws_the_question(  # noqa: PLR0913 - the parameters of each capture
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    folder: str,
    *,
    columns: int,
    rows: int,
) -> None:
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path))

    drawn = STAND_IN["screen"](folder, 0, columns, rows)

    assert from_box(drawn) == plain_lines(captured(name).encode())


def prepared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Copilot home whose `config.json` trusts no folder, so that Copilot asks in each."""
    home = tmp_path / "copilot-home"
    home.mkdir()
    (home / "config.json").write_text('// Managed.\n{\n  "trustedFolders": []\n}\n')
    monkeypatch.setenv("COPILOT_HOME", str(home))
    return home


async def test_start_trusts_the_folder_for_this_session_and_sends_the_first_message_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = prepared(tmp_path, monkeypatch)
    config = (home / "config.json").read_bytes()
    folder = tmp_path / "new project" / "nested"
    folder.mkdir(parents=True)
    data = tmp_path / "data"
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            session = await call(
                kernel,
                "kernel.sessions.create",
                harness="copilot",
                place="local",
                folder=str(folder),
                trustWorkspace=True,
                message="First prompt",
            )
            id = session["id"]
            actual = await wait_for_chat(kernel, id, 2, messages_only=True)
            assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
            await state(kernel, id, "idle")
            assert (home / "fixture-trust-keys").read_bytes() == b"\r"
            assert (home / "config.json").read_bytes() == config
            await call(kernel, "kernel.sessions.end", id=id)


@pytest.mark.parametrize(
    ("sent", "typed"), [(REPORTS, False), (b"\r", True), (REPORTS + b"y", True)]
)
async def test_only_input_that_is_not_the_terminals_report_counts_as_typed(
    sent: bytes, *, typed: bool
) -> None:
    order = TerminalInputOrder()

    async def write() -> None:
        pass

    await order.send(sent, write)

    assert order.interacted is typed


async def test_start_answers_the_question_after_the_terminal_view_reports_its_modes_and_colours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = prepared(tmp_path, monkeypatch)
    config = (home / "config.json").read_bytes()
    (home / "fixture-trust-reports").write_bytes(REPORTS)
    folder = tmp_path / "plain"
    folder.mkdir()
    data = tmp_path / "data"
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            session = await call(
                kernel,
                "kernel.sessions.create",
                harness="copilot",
                place="local",
                folder=str(folder),
                trustWorkspace=True,
                message="First prompt",
            )
            id = session["id"]
            with anyio.fail_after(10):
                while not (home / "fixture-trust-asking").exists():  # noqa: ASYNC110 - the stand-in's mark is polled
                    await anyio.sleep(0.05)
            terminal = {"place": "local", "name": session["terminal"]}
            reports = base64.b64encode(REPORTS).decode()
            await kernel.call("kernel.terminals.send", terminal | {"data": reports})
            actual = await wait_for_chat(kernel, id, 2, messages_only=True)
            assert actual == [("person", "First prompt"), ("agent", "Echo: First prompt")]
            assert (home / "fixture-trust-keys").read_bytes() == REPORTS + b"\r"
            assert (home / "config.json").read_bytes() == config
            await call(kernel, "kernel.sessions.end", id=id)


async def asked(kernel: Kernel, id: str, reason: str | None) -> dict[str, Any]:
    """The session waiting on the question, with `reason` once it has one: the question can
    show between the kernel's look for the reason and its look at the screen, and the reason
    then comes with the next look."""
    with anyio.fail_after(10):
        waiting = await state(kernel, id, "waiting")
        while reason and waiting["reason"] is None:
            await anyio.sleep(0.1)
            waiting = await state(kernel, id, "waiting")
    return waiting


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("no-consent", None),
        ("home", WIDER),
        ("configuration", WIDER),
        ("root", WIDER),
        ("other-wording", UNVERIFIED),
    ],
)
async def test_start_leaves_the_question_to_the_person_and_holds_the_message_until_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, reason: str | None
) -> None:
    home = prepared(tmp_path, monkeypatch)
    config = (home / "config.json").read_bytes()
    person = tmp_path / "home"
    person.mkdir()
    monkeypatch.setenv("HOME", str(person))
    folders = {"home": person, "configuration": home, "root": Path("/")}
    folder = folders.get(case, tmp_path / "untrusted")
    folder.mkdir(exist_ok=True)
    if case == "other-wording":
        (home / "fixture-trust-screen").write_text(case)
    data = tmp_path / "data"
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            session = await call(
                kernel,
                "kernel.sessions.create",
                harness="copilot",
                place="local",
                folder=str(folder),
                trustWorkspace=case != "no-consent",
            )
            id = session["id"]
            waiting = await asked(kernel, id, reason)
            assert waiting["waitingFor"] == "permission"
            shown = waiting["reason"]
            assert shown is None if reason is None else shown.startswith(reason)
            message = "Keep this message waiting"
            assert (await send(kernel, id, message))["delivery"] == "queued"
            assert texts((await chat(kernel, id))["waiting"]) == [message]
            assert not (home / "fixture-trust-keys").exists()
            assert (home / "config.json").read_bytes() == config

            terminal = {"place": "local", "name": session["terminal"]}
            enter = base64.b64encode(b"\r").decode()
            await kernel.call("kernel.terminals.send", terminal | {"data": enter})
            actual = await wait_for_chat(kernel, id, 2, messages_only=True)
            assert actual == [("person", message), ("agent", f"Echo: {message}")]
            assert (home / "fixture-trust-keys").read_bytes() == b"\r"
            assert (home / "config.json").read_bytes() == config
            await call(kernel, "kernel.sessions.end", id=id)
