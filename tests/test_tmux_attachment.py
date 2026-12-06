"""Replies and terminal output on the same tmux control stream."""

import asyncio

import pytest

from qoqpit.kernel.places import InputUncertainError, TerminalNotFoundError, TerminalRepaint
from qoqpit.kernel.tmux import TmuxAttachment, TmuxError
from qoqpit.kernel.tmux_screen import FIELDS, TmuxScreen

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


def pane_state() -> bytes:
    values = {"pane_id": b"%1", "pane_width": b"80", "pane_height": b"24"}
    return b"|".join(values.get(field, b"0") for field in FIELDS)


async def test_a_control_client_drains_output_before_reporting_its_panes_death() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    for line in (
        b"%output %1 already in the capture\n",
        b"%begin 17 10 1\n",
        b"first screen\n",
        b"%end 17 10 1\n",
        b"%begin 17 11 1\n",
        b"first screen\n",
        b"%end 17 11 1\n",
        b"%begin 17 12 1\n",
        b"%end 17 12 1\n",
        b"%begin 17 13 1\n",
        pane_state() + b"\n",
        b"%end 17 13 1\n",
        b"%begin 17 14 1\n",
        b"\\033[6\n",
        b"%end 17 14 1\n",
        b"%output %1 nfirst live data\n",
        b"%begin 17 15 1\n",
        b"%end 17 15 1\n",
    ):
        stream.put_nowait(line)
    await client.begin()
    captured = await client.read()
    assert isinstance(captured, TmuxScreen)
    assert b"first screen" in bytes(captured)
    assert captured.replay(1024).endswith(b"\x1b[6")
    assert await client.read() == b"nfirst live data"
    command = written.get_nowait()
    assert command.startswith(b"capture-pane -p -e -S -")
    assert command.endswith(b" ; refresh-client -B 'qoqpit-pane-dead:%*:#{pane_dead}'\n")
    assert written.empty()

    for line in (
        b"%subscription-changed qoqpit-pane-dead $0 @0 0 %2 : 1\n",
        b"%subscription-changed qoqpit-pane-dead $0 @0 0 %1 : 0\n",
        b"%output %1 last line\\015\\012\n",
        b"%subscription-changed qoqpit-pane-dead $0 @0 0 %1 : 1\n",
        b"%begin 17 13 1\n",
        b"last line from the capture\n",
        b"%end 17 13 1\n",
        b"%begin 17 14 1\n",
        b"0 1 %1\n",
        b"%end 17 14 1\n",
    ):
        stream.put_nowait(line)
    assert await client.read() == b"last line\r\n"
    repaint = await client.read()
    assert isinstance(repaint, TerminalRepaint)
    assert b"last line from the capture" in bytes(repaint)
    assert await client.read() == b""
