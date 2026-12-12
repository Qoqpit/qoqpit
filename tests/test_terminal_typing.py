from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from qoqpit.kernel.input_confirmation import FileBoundary, InputPhaseError, WaitingInput
from qoqpit.kernel.places import (
    Attachment,
    InputUncertainError,
    PlaceState,
    PlaceUnreachableError,
    TerminalSpec,
)
from qoqpit.kernel.terminal_typing import DraftUnconfirmedError, TerminalTyping, TypingText
from qoqpit.testing.places import FakeAttachment, FakePlace

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("before", "after", "lost", "draft_blocked"),
    [
        ("Person's draft", None, False, True),
        (None, None, False, False),
        ("", None, True, False),
        ("", "Edited", False, False),
        ("", "", False, False),
    ],
    ids=["occupied", "dialog", "paste-unconfirmed", "draft-mismatch", "paste-not-shown"],
)
async def test_typing_only_presses_enter_for_the_expected_draft(
    monkeypatch: pytest.MonkeyPatch,
    before: str | None,
    after: str | None,
    *,
    lost: bool,
    draft_blocked: bool,
) -> None:
    place = FakePlace()
    await place.start(TerminalSpec("test", ["fixture"]))
    keys, recorded = list[bytes](), list[str]()
    text = "One message"
    boundary = FileBoundary("fixture.log", (4, 8), 42)

    async def keep(message: WaitingInput) -> None:
        recorded.append(message.state)

    async def begin(message: WaitingInput) -> bool:
        return await message.begin_paste(boundary)

    async def read(_client: Attachment, expected: str | None) -> str | None:
        return before if expected is None else after

    async def send(_client: FakeAttachment, data: bytes) -> None:
        keys.append(data)
        assert message.boundary == boundary
        assert recorded == ["starting"]
        if lost:
            raise InputUncertainError("fixture lost the tmux acknowledgement")

    monkeypatch.setattr(FakeAttachment, "send", send)
    typing = TerminalTyping(place, "test", read, 1)
    message = WaitingInput(text, keep)
    if before != "":
        assert await typing.type(message, TypingText(text, 0), begin) is None
        assert message.draft_blocked is draft_blocked
        assert message.state == "waiting"
        assert keys == []
    else:
        with pytest.raises(InputUncertainError):
            await typing.type(message, TypingText(text, 0), begin)
        assert message.state == "uncertain"
        assert recorded == ["starting", "uncertain"]
        assert keys == [b"\x1b[200~One message\x1b[201~"]


TEXT = "One message"
PASTED = b"\x1b[200~One message\x1b[201~"
OPTIONS = TypingText(TEXT, 0)
BOUNDARY = FileBoundary("fixture.log", (4, 8), 42)


@pytest.fixture
async def place() -> FakePlace:
    prepared = FakePlace()
    await prepared.start(TerminalSpec("test", ["fixture"]))
    return prepared


async def prepare(message: WaitingInput) -> bool:
    return await message.begin_paste(BOUNDARY)


async def test_a_disconnect_before_the_first_key_returns_the_message_to_the_queue(
    place: FakePlace,
) -> None:
    kept: list[str] = []

    async def save(message: WaitingInput) -> None:
        kept.append(message.state)
        if message.state == "starting":
            place.reachable = PlaceState(reachable=False)

    async def empty(_client: Attachment, _expected: str | None) -> str:
        return ""

    message = WaitingInput(TEXT, save)
    typing = TerminalTyping(place, "test", empty, 1)
    assert await typing.type(message, OPTIONS, prepare) is None
    assert kept == ["starting", "waiting"]
    assert message.state == "waiting"
    assert message.boundary is None
    assert place.terminals_by_name["test"].screen == b""


async def test_refusing_a_draft_keeps_the_attempt_when_the_queue_cannot_be_written(
    place: FakePlace,
) -> None:
    composer = ""

    async def save(message: WaitingInput) -> None:
        nonlocal composer
        if message.state == "waiting":
            raise OSError("fixture could not save the queue")
        composer = "The person's draft"

    async def read(_client: Attachment, _expected: str | None) -> str:
        return composer

    message = WaitingInput(TEXT, save)
    typing = TerminalTyping(place, "test", read, 1)
    with pytest.raises(InputPhaseError, match="fixture could not save the queue"):
        await typing.type(message, OPTIONS, prepare)
    assert message.state == "starting"
    assert message.boundary == BOUNDARY
    assert place.terminals_by_name["test"].screen == b""


@pytest.mark.parametrize("defer", [False, True], ids=["immediate", "deferred"])
async def test_a_disconnect_after_paste_leaves_the_draft_in_the_terminal(
    place: FakePlace, *, defer: bool
) -> None:
    screen = place.terminals_by_name["test"].screen
    readable = False
    kept: list[str] = []

    async def save(message: WaitingInput) -> None:
        kept.append(message.state)

    async def read(_client: Attachment, expected: str | None) -> str:
        if expected is None:
            return ""
        if not readable:
            raise PlaceUnreachableError("fixture interrupted the composer reading")
        return TEXT

    message = WaitingInput(TEXT, save)
    typing = TerminalTyping(place, "test", read, 1)
    if defer:
        assert await typing.type(message, OPTIONS, prepare, defer=True) is False
        assert (message.state, bytes(screen)) == ("starting", PASTED)
        assert kept == ["starting"]
        readable = True
        assert await typing.submit(message, TEXT, defer=True)
        assert message.state == "accepted"
        assert screen == PASTED + b"\r\n"
    else:
        with pytest.raises(DraftUnconfirmedError, match="unconfirmed draft"):
            await typing.type(message, OPTIONS, prepare)
        assert message.state == "uncertain"
        assert kept == ["starting", "uncertain"]
        assert screen == PASTED


@pytest.mark.parametrize("closing_attachment", ["writer", "reader"])
async def test_teardown_failure_does_not_undo_an_acknowledged_enter(
    monkeypatch: pytest.MonkeyPatch, place: FakePlace, closing_attachment: str
) -> None:
    attach = place.attach
    attachments = iter(("preflight", "writer", "reader"))
    kept: list[str] = []

    async def save(message: WaitingInput) -> None:
        kept.append(message.state)

    @asynccontextmanager
    async def disconnect_on_exit(name: str) -> AsyncIterator[Attachment]:
        current = next(attachments)
        async with attach(name) as client:
            yield client
        if current == closing_attachment:
            raise PlaceUnreachableError("fixture lost the attachment during teardown")

    async def read(_client: Attachment, expected: str | None) -> str:
        return "" if expected is None else TEXT

    monkeypatch.setattr(place, "attach", disconnect_on_exit)
    message = WaitingInput(TEXT, save)
    typing = TerminalTyping(place, "test", read, 1)
    assert await typing.type(message, OPTIONS, prepare) is True
    assert message.state == "accepted"
    assert kept == ["starting"]
    assert place.terminals_by_name["test"].screen == PASTED + b"\r\n"


async def test_spaces_after_the_last_word_that_the_box_does_not_show_still_send(
    place: FakePlace,
) -> None:
    keys: list[bytes] = []
    text = "/usage "

    async def save(_message: WaitingInput) -> None:
        pass

    async def shown(_client: Attachment, expected: str | None) -> str:
        return "" if expected is None else "/usage"

    original = FakeAttachment.send

    async def send(client: FakeAttachment, data: bytes) -> None:
        keys.append(data)
        await original(client, data)

    message = WaitingInput(text, save)
    typing = TerminalTyping(place, "test", shown, 1)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(FakeAttachment, "send", send)
        assert await typing.type(message, TypingText(text, 0), prepare) is True
    assert message.state == "accepted"
    assert keys[-1] == b"\r"
