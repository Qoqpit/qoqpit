"""Replies and terminal output on the same tmux control stream."""

import asyncio

import pytest

from qoqpit.kernel.places import InputUncertainError, TerminalNotFoundError
from qoqpit.kernel.tmux import TmuxAttachment, TmuxError

pytestmark = pytest.mark.anyio


async def test_a_typist_waits_for_its_reply_while_the_screen_reader_gets_output() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    reader = asyncio.create_task(client.read())
    typing = asyncio.create_task(client.send(b"\r"))
    try:
        assert await written.get() == b"send-keys -t =chat: -H 0d\n"
        stream.put_nowait(b"%begin 17 10 0\n")
        stream.put_nowait(b"%end 17 10 0\n")
        stream.put_nowait(b"%output %1 message\\015\\012\n")
        assert await reader == b"message\r\n"
        assert not typing.done()
        stream.put_nowait(b"%begin 17 11 1\n")
        stream.put_nowait(b"%end 17 11 1\n")
        await typing
        assert written.empty()
    finally:
        typing.cancel()
        reader.cancel()
        await asyncio.gather(reader, typing, return_exceptions=True)


async def test_lost_confirmation_ends_the_attachment_with_one_write() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    stream.put_nowait(b"")

    with pytest.raises(InputUncertainError, match="tmux did not confirm"):
        await client.send(b"\r")
    assert written.get_nowait() == b"send-keys -t =chat: -H 0d\n"
    with pytest.raises(TerminalNotFoundError):
        await client.send(b"\r")
    assert written.empty()


async def test_tmux_rejection_does_not_confirm_input() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    for line in (b"%begin 17 10 1\n", b"no pane\n", b"%error 17 10 1\n"):
        stream.put_nowait(line)
    with pytest.raises(InputUncertainError) as failure:
        await client.send(b"\r")
    assert isinstance(failure.value.__cause__, TmuxError)
    assert str(failure.value.__cause__) == "no pane"
    assert written.get_nowait() == b"send-keys -t =chat: -H 0d\n"
    assert written.empty()


async def test_resize_does_not_write_to_an_attachment_that_has_ended() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    stream.put_nowait(b"%exit\n")
    assert await client.read() == b""
    with pytest.raises(TerminalNotFoundError):
        await client.resize(81, 25)
    assert written.empty()
