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


def pane_state(**overrides: bytes) -> bytes:
    values = {
        "pane_id": b"%1",
        "window_id": b"@0",
        "pane_width": b"80",
        "pane_height": b"24",
        **overrides,
    }
    return b"|".join(values.get(field, b"0") for field in FIELDS)


async def test_a_fresh_snapshot_keeps_output_for_existing_readers() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    for line in (
        b"%output %1 before the snapshot\n",
        b"%begin 17 10 1\n",
        b"%end 17 10 1\n",
        b"%output %1 after the snapshot\n",
        b"%begin 17 11 1\n",
        b"screen\n",
        b"%end 17 11 1\n",
        b"%begin 17 12 1\n",
        b"%end 17 12 1\n",
        b"%begin 17 13 1\n",
        pane_state() + b"\n",
        b"%end 17 13 1\n",
        b"%begin 17 14 1\n",
        b"\\033[6\n",
        b"%end 17 14 1\n",
    ):
        stream.put_nowait(line)

    position, snapshot = await client.capture()
    assert position == 1
    assert isinstance(snapshot, TmuxScreen)
    assert snapshot.replay(1024).endswith(b"\x1b[6")
    assert await client.read_output() == (1, b"before the snapshot")
    assert await client.read_output() == (2, b"after the snapshot")


async def test_a_reader_keeps_every_snapshot_reply_before_the_write_returns() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    acknowledge = asyncio.Event()

    async def write(data: bytes) -> None:
        written.put_nowait(data)
        await acknowledge.wait()

    client = TmuxAttachment(stream.get, write, "=chat:")
    async with asyncio.timeout(4), asyncio.TaskGroup() as tasks:
        capture = tasks.create_task(client.capture())
        assert (await written.get()).startswith(b"capture-pane -p -e -S -")
        stream.put_nowait(b"%output %1 before the replies\n")
        assert await client.read_output() == (1, b"before the replies")
        replies = (
            b"history",
            b"visible pane",
            b"saved pane",
            pane_state(pane_height=b"1", history_size=b"1"),
            b"\\033[6",
        )
        for number, reply in enumerate(replies, start=10):
            stream.put_nowait(f"%begin 17 {number} 1\n".encode())
            stream.put_nowait(reply + b"\n")
            stream.put_nowait(f"%end 17 {number} 1\n".encode())
        stream.put_nowait(b"%output %1 after the replies\n")
        assert await client.read_output() == (2, b"after the replies")
        assert not capture.done()
        acknowledge.set()

        position, snapshot = await capture
        assert position == 1
        assert snapshot.history == [b"history"]
        assert snapshot.visible == [b"visible pane"]
        assert snapshot.saved == [b"saved pane"]
        assert snapshot.state.pane == b"%1"
        assert snapshot.pending == b"\x1b[6"

        joined = tasks.create_task(client.read_joined())
        assert await written.get() == b"capture-pane -p -e -J -t =chat:\n"
        for line in (b"%begin 17 15 1\n", b"next command\n", b"%end 17 15 1\n"):
            stream.put_nowait(line)
        assert await joined == b"next command"


async def test_cancelling_a_view_capture_keeps_the_control_client_available() -> None:
    stream: asyncio.Queue[bytes] = asyncio.Queue()
    written: asyncio.Queue[bytes] = asyncio.Queue()
    client = TmuxAttachment(stream.get, written.put, "=chat:")
    async with asyncio.timeout(3):
        snapshot = asyncio.create_task(client.capture())
        assert (await written.get()).startswith(b"capture-pane -p -e -S -")
        snapshot.cancel()
        await asyncio.sleep(0)
        snapshot.cancel()
        for number, reply in enumerate((b"", b"screen", b"", pane_state(), b""), start=10):
            stream.put_nowait(f"%begin 17 {number} 1\n".encode())
            if reply:
                stream.put_nowait(reply + b"\n")
            stream.put_nowait(f"%end 17 {number} 1\n".encode())
        with pytest.raises(asyncio.CancelledError):
            await snapshot

        stream.put_nowait(b"%output %1 existing viewer\n")
        stream.put_nowait(b"%begin 17 15 1\n")
        stream.put_nowait(b"%end 17 15 1\n")
        await client.send(b"\r")
        assert written.get_nowait() == b"send-keys -t =chat: -H 0d\n"
        assert await client.read() == b"existing viewer"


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
    assert command.endswith(b" ; capture-pane -p -C -P -t =chat:\n")
    assert written.get_nowait() == b"refresh-client -B 'qoqpit-pane-dead:@0:#{pane_dead}'\n"
    assert written.empty()

    for line in (
        b"%subscription-changed qoqpit-pane-dead $0 @1 1 - : 1\n",
        b"%subscription-changed qoqpit-pane-dead $0 @0 0 - : 0\n",
        b"%output %1 last line\\015\\012\n",
        b"%subscription-changed qoqpit-pane-dead $0 @0 0 - : 1\n",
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
