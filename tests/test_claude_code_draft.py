"""Verify the Claude Code draft in the terminal before submitting it."""

from collections.abc import AsyncIterator

import anyio
import pytest

from qoqpit.kernel.api.table import INPUT_UNCERTAIN, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import LaunchRequest, Running
from qoqpit.kernel.places import PLACES, InputUncertainError
from qoqpit.testing.fake_harness import Takes
from qoqpit.testing.places import FakePlace
from tests.claude_code import RULE, ClaudeDriver, claude_code, load, recorded, transcript_of
from tests.test_claude_code import launched
from tests.test_codex_local import chat

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize("final_word", ["OK.", "Inaczej."])
async def test_a_wrapped_draft_with_a_visible_cursor_is_checked_before_enter(
    final_word: str,
) -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    assert running.terminal is not None
    text = "Zażółć  gęślą jaźń. Odpowiedz tylko OK."

    def capture(keys: bytes) -> bytes:
        rows = ["Zażółć  gęślą jaźń.   ", f"  Odpowiedz tylko {final_word}"] if keys else [""]
        draft = "\r\n".join(rows)
        return f"{RULE}\r\n\u276f\xa0{draft}\x1b[7m \x1b[0m   \r\n{RULE}\r\n".encode()

    place.terminals_by_name[running.terminal].capture = capture
    async with harness.open(running, place) as session:
        if final_word == "OK.":
            assert await session.send(text) == "delivered"
            assert driver.typed() == text.encode() + b"\r\n"
        else:
            with pytest.raises(InputUncertainError, match="unconfirmed draft"):
                await session.send(text)
            assert driver.typed() == text.encode()


@pytest.mark.parametrize("padding", ["", " " * 42])
async def test_a_collapsed_paste_padded_to_the_edge_is_submitted(padding: str) -> None:
    """Claude Code shows a long paste as one summary; a joined screen keeps the spaces after
    it to the edge of the box, which are no part of the draft."""
    place, harness = FakePlace(), claude_code()
    running, _driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    assert running.terminal is not None
    text = "A long message from another agent. " * 30 + "\nIts second line."

    def capture(keys: bytes) -> bytes:
        draft = f"[Pasted text #8 +1 line]{padding}" if keys else ""
        return f"{RULE}\r\n\u276f\xa0{draft}\r\n{RULE}\r\n".encode()

    place.terminals_by_name[running.terminal].capture = capture
    async with harness.open(running, place) as session:
        assert await session.send(text) == "delivered"


async def test_the_hint_of_a_fresh_input_box_is_no_draft() -> None:
    """A fresh conversation's box shows a dimmed hint, `Try "…"`, where the draft would be:
    the box is empty, so a message is typed and sent, not held behind a draft."""
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    assert running.terminal is not None
    text = "Odpowiedz tylko OK."
    fresh = recorded("composer-hint.ansi")

    def capture(keys: bytes) -> bytes:
        return composer(text) if keys else fresh

    place.terminals_by_name[running.terminal].capture = capture
    async with harness.open(running, place) as session:
        assert await session.send(text) == "delivered"
        assert driver.typed() == text.encode() + b"\r\n"


@pytest.fixture
async def public_chat() -> AsyncIterator[tuple[Kernel, FakePlace, ClaudeDriver]]:
    kernel, place = Kernel(), FakePlace()
    kernel.contributions.add(PLACES, "test", place)
    async with kernel.running():
        session = await kernel.call(
            "kernel.sessions.create",
            {"harness": "claude-code", "place": place.id, "folder": "/work"},
        )
        record = kernel.sessions.record(session["id"])
        assert record.launch is not None
        running = Running(record.id, record.launch.launch(), record.terminal)
        yield kernel, place, ClaudeDriver(place, running)


def composer(*rows: str) -> bytes:
    draft = "\r\n  ".join(rows)
    return f"{RULE}\r\n\u276f\xa0{draft}\x1b[7m \x1b[0m\r\n{RULE}\r\n".encode()


@pytest.mark.parametrize(
    "shown",
    [
        pytest.param(
            composer("Cześć  gęślą jaźń.   ", "Odpowiedz tylko OK."), id="earlier-row-edited"
        ),
        pytest.param(
            composer("Zażółć  gęślą jaźń.   ", "Odpowiedz tylko OK.")
            + " Enter to confirm · Esc to close\r\n".encode(),
            id="question-after-paste",
        ),
    ],
)
async def test_an_unsafe_redraw_keeps_the_draft_without_enter(
    public_chat: tuple[Kernel, FakePlace, ClaudeDriver], shown: bytes
) -> None:
    kernel, place, driver = public_chat
    id, terminal = driver.running.session, driver.running.terminal
    assert terminal is not None
    text = "Zażółć  gęślą jaźń. Odpowiedz tylko OK."
    place.terminals_by_name[terminal].capture = lambda keys: shown if keys else composer("")

    with pytest.raises(RpcError) as failure:
        await kernel.call("kernel.sessions.send", {"id": id, "text": text})
    assert failure.value.code == INPUT_UNCERTAIN
    assert driver.typed() == text.encode()
    page = await kernel.call("kernel.sessions.chat", {"id": id})
    assert page["events"] == []
    [waiting] = page["waiting"]
    assert (waiting["id"], waiting["text"], waiting["uncertain"]) == (
        failure.value.data["event"],
        text,
        True,
    )
    removed = await kernel.call("kernel.sessions.removeWaiting", {"id": id, "event": waiting["id"]})
    assert removed["outcome"] == "removed"
    async with place.attach(terminal) as client:
        assert (await client.read()).endswith(shown)
    assert driver.typed() == text.encode()


@pytest.mark.parametrize(
    "shown",
    [
        pytest.param(composer("").removesuffix(f"{RULE}\r\n".encode()), id="incomplete-frame"),
        pytest.param(
            f"{RULE}\r\n  Compacting the conversation…\r\n{RULE}\r\n".encode(), id="no-prompt"
        ),
    ],
)
async def test_an_unrecognized_input_box_leaves_the_message_waiting(
    public_chat: tuple[Kernel, FakePlace, ClaudeDriver], shown: bytes
) -> None:
    kernel, place, driver = public_chat
    id, terminal = driver.running.session, driver.running.terminal
    assert terminal is not None
    text = "Odpowiedz tylko OK."
    place.terminals_by_name[terminal].capture = lambda _keys: shown

    result = await kernel.call("kernel.sessions.send", {"id": id, "text": text})
    assert result["delivery"] == "queued"
    assert driver.typed() == b""
    page = await kernel.call("kernel.sessions.chat", {"id": id})
    assert page["events"] == []
    assert page["waiting"] == [result["event"]]
    assert result["event"]["uncertain"] is False


async def test_a_word_wrapped_at_the_edge_is_submitted_without_a_space(
    public_chat: tuple[Kernel, FakePlace, ClaudeDriver],
) -> None:
    kernel, place, driver = public_chat
    id, terminal = driver.running.session, driver.running.terminal
    assert terminal is not None
    first, second = "x" * (len(RULE) - 2), "y" * 10
    text = first + second
    place.terminals_by_name[terminal].capture = lambda keys: (
        composer(first, second) if keys else composer("")
    )

    result = await kernel.call("kernel.sessions.send", {"id": id, "text": text})
    assert result["delivery"] == "delivered"
    assert driver.typed() == text.encode() + b"\r\n"
    driver.step(Takes(text))
    assert await chat(kernel, id, 1, messages_only=True) == [("person", text)]
    assert (await kernel.call("kernel.sessions.chat", {"id": id}))["waiting"] == []


async def test_a_message_left_uncertain_is_typed_again_once_claude_code_starts_afresh(
    public_chat: tuple[Kernel, FakePlace, ClaudeDriver],
) -> None:
    """Claude Code that starts a new conversation (its `SessionStart` from `startup`, as when it
    starts itself again) draws an empty box: a paste it showed otherwise is gone, so the message
    is typed again rather than holding every later one."""
    kernel, place, driver = public_chat
    id, terminal = driver.running.session, driver.running.terminal
    assert terminal is not None
    text = "Odpowiedz tylko OK."
    fresh_from: list[int] = []

    def capture(keys: bytes) -> bytes:
        if not fresh_from:
            return composer("[Pasted text #2 +2 lines]") if keys else composer("")
        return composer(text) if len(keys) > fresh_from[0] else composer("")

    place.terminals_by_name[terminal].capture = capture
    with pytest.raises(RpcError) as failure:
        await kernel.call("kernel.sessions.send", {"id": id, "text": text})
    assert failure.value.code == INPUT_UNCERTAIN
    later = await kernel.call("kernel.sessions.send", {"id": id, "text": "Then this."})
    assert later["delivery"] == "queued"

    fresh_from.append(len(driver.typed()))
    driver.conversation = "0b6f2d9a-3c1e-4f5a-8b7d-6e5f4a3b2c1d"
    driver.transcript = transcript_of("/work", driver.conversation)
    driver.hook("SessionStart", source="startup")

    for _ in range(250):
        if driver.typed() == (text + text + "\r\n").encode():
            break
        await anyio.sleep(0.02)
    assert driver.typed() == (text + text + "\r\n").encode()
    first = (await kernel.call("kernel.sessions.chat", {"id": id}))["waiting"][0]
    assert (first["text"], first.get("uncertain", False)) == (text, False)


def test_a_picture_and_a_long_paste_the_box_shows_as_placeholders_are_the_message() -> None:
    """What Claude Code shows for the message `path\\n\\nnote` once the path is a picture and the
    note a paste with no lines after its first, and for a single long line, is the message."""
    matches = load("text").draft_matches
    message = "/launch/picture.png\n\nAn instruction in one long paragraph."

    assert matches("[Image #20][Pasted text #21]", message)
    assert matches("[Image #20]", "/launch/picture.png")
    assert matches("[Pasted text #3]", "One long line without a break.")
    assert not matches("[Image #20][Pasted text #21]", "Words, not a picture's path.")
    assert not matches("[Pasted text #3]", message)


def test_a_scrolled_box_drops_a_column_after_each_row_that_was_full() -> None:
    """The space left out after a full row takes the first column of the next, as Claude Code
    2.1.346 draws it, so a box scrolled to its last rows still shows the message."""
    tail_matches = load("text").tail_matches
    full = "a" * 70 + " " + "a" * 5
    second = "b" * 70 + " " + "b" * 5
    rows = ["b" * 70, "bbbbb end"]

    assert tail_matches("\n".join(rows), f"{full} {second} end", 1, 76)
    assert not tail_matches(f"{second}\nend", f"{full} {second} end", 1, 76)
