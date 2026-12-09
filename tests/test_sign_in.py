"""A harness that says it is not signed in, each in its own words, on fake terminals: the
session waits for a login with where to sign in, a message Copilot did not send waits again
and goes once it is signed in, and a request Copilot's own box asks the person, when Qoqpit
leaves it to them, is shown by its title."""

import runpy
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running, TerminalInputSession
from qoqpit.kernel.input_confirmation import FileBoundary, WaitingInput
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.testing.harness_events import until
from tests.copilot_stand_in import BANNER, IDLE, PROMPT, REFUSED, RULE
from tests.test_copilot import (
    CopilotPlace,
    Input,
    fixture_harness,  # noqa: F401 - pytest registers the imported fixture
)
from tests.test_copilot_approvals import copilot

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli")]
COPILOT = runpy.run_path(str(BUILT_IN / "copilot" / "screen.py"))
CLAUDE = runpy.run_path(str(BUILT_IN / "claude-code" / "text.py"))
CODEX = runpy.run_path(str(BUILT_IN / "codex" / "terminal.py"))
SIGNED_OUT = f"{REFUSED}\n{BANNER}\n{RULE}\n{PROMPT} \n{RULE}\n{IDLE}"
"""Copilot 1.0.124's screen once it did not send a message for want of a login."""


@pytest.mark.parametrize(
    "shown",
    [SIGNED_OUT, f"{BANNER}\n{RULE}\n{PROMPT} \n{RULE}\n{IDLE}", REFUSED],
    ids=["refused", "banner", "no-box"],
)
def test_copilot_says_in_its_own_words_that_it_is_not_signed_in(shown: str) -> None:
    assert COPILOT["screen_of"](shown.encode()).waiting == "login"
    reason = COPILOT["reason_of"]("login", "Laptop", {}, {})
    assert reason == (
        "Sign in on Laptop: run /login in GitHub Copilot's terminal. "
        "Messages sent meanwhile wait until then."
    )


def test_claude_code_and_codex_say_it_in_their_own_words() -> None:
    error = {"type": "text", "text": "Not logged in · Please run /login"}
    refused = {
        "type": "assistant",
        "isApiErrorMessage": True,
        "message": {"model": "<synthetic>", "content": [error]},
    }
    login = {"type": "user", "message": {"content": "<command-name>/login</command-name>"}}
    reply = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Run /login"}]}}
    aside = {"type": "assistant", "isSidechain": True, "message": {"content": []}}
    signed_out = CLAUDE["signed_out"]
    assert signed_out(refused, before=False)
    assert signed_out({"type": "system", "content": "compacted"}, before=True)
    assert signed_out(aside, before=True)
    assert not signed_out(login, before=True)
    assert not signed_out(reply, before=True)
    assert CLAUDE["question_on"](b"Select login method:\r\n 1. Claude account") == "login"
    welcome = ["Welcome to Codex", "> 1. Sign in with ChatGPT", "Press enter to continue"]
    assert CODEX["question_on"](welcome) == "login"
    assert "Sign in with ChatGPT in Codex's terminal" in CODEX["SIGNED_OUT"]


async def test_not_taken_puts_a_typed_message_back_in_the_queue() -> None:
    told: list[str] = []

    async def changed(message: WaitingInput) -> None:
        told.append(message.state)

    message = WaitingInput("Hello", changed)
    assert await message.begin_paste(FileBoundary("/t", size=4))
    message.state = "accepted"
    await message.not_taken()
    assert (told, message.state, message.boundary) == (["starting", "waiting"], "waiting", None)
    recorded = WaitingInput("Seen", changed, state="accepted", recorded=True)
    await recorded.not_taken()
    assert recorded.state == "accepted"
    assert told == ["starting", "waiting"]


async def test_a_message_copilot_did_not_send_waits_and_goes_once_it_is_signed_in(
    copilot_harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    driver.write("session.start", {})
    signed_in = anyio.Event()
    send = Input.send

    async def refuse(view: Input, data: bytes) -> None:
        await send(view, data)
        if data == b"\r" and not signed_in.is_set():
            place.terminals_by_name["one"].screen[:] = SIGNED_OUT.encode()

    monkeypatch.setattr(Input, "send", refuse)
    message = WaitingInput("Hello")
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        assert isinstance(session, TerminalInputSession)
        assert await session.try_input(message) == "delivered"
        state = await until(session, "waiting", "login")
        assert state.reason == COPILOT["SIGNED_OUT"].format(place=place.name)
        with anyio.fail_after(5):
            while message.state != "waiting":  # noqa: ASYNC110 - the session watches its screen
                await anyio.sleep(0.02)
        assert await session.try_input(message) is None
        assert place.typed["one"].count(b"\r") == 1

        signed_in.set()
        driver.screen()
        await until(session, "idle")
        assert await session.try_input(message) == "delivered"
        assert await driver.received() == ["Hello", "Hello"]


@pytest.mark.parametrize("approve", [False, True], ids=["left-to-the-person", "approved"])
async def test_a_request_left_to_the_person_says_what_copilot_asks(
    tmp_path: Path, *, approve: bool
) -> None:
    """Approving, Qoqpit answers once Copilot draws the box, which it does not here."""
    title = "Confirmation required for URL (https://example.com/)"
    async with copilot(tmp_path, {"copilot.approve": approve}) as (place, session):
        place.ask("request1", title, drawn=not approve)
        state = await until(session, "waiting", "permission")
    if approve:
        assert state.reason is None
    else:
        assert state.reason == f"GitHub Copilot asks: {title}. Allow or refuse it in its terminal."
