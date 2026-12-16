"""The place's side of Codex's own app server, run as `python3 -I appserver_helper.py ...`.

`serve <folder> <pid>` starts a server of this session alone on `<folder>/app.sock`, with the
options `<folder>/server.json` lists, and ends once it answers. A watcher left running ends the
server when the process `<pid>`, the terminal's Codex, is gone or the folder is removed, so no
server outlives its session. `send <folder> <thread> <text>` gives `<text>` to the thread as a
turn, through a second connection, whatever the terminal's input box holds. Standard library
only: the place need not have anything else."""

from __future__ import annotations

import base64
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

SOCKET, PID, READY, OPTIONS, LOG = "app.sock", "server.pid", "ready", "server.json", "server.log"
WAIT, TICK = 20.0, 2.0
PING, PONG, CLOSE, TEXT, CONTINUATION, FINAL = 9, 10, 8, 1, 0, 0x80
MEDIUM, LONG = 126, 127
SERVE, WATCH, SEND = 3, 3, 4


def connect(folder: Path) -> tuple[socket.socket, bytes]:
    """A connection that has upgraded to a WebSocket, to the server of `folder`, and what the
    server sent after its answer."""
    found = socket.socket(socket.AF_UNIX)
    found.settimeout(10)
    found.connect(str((folder / SOCKET).resolve()))
    key = base64.b64encode(os.urandom(16)).decode()
    found.sendall(
        (
            "GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
    )
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = found.recv(4096)
        if not chunk:
            raise OSError("the server closed the connection")
        head += chunk
    if b" 101 " not in head.split(b"\r\n", 1)[0]:
        raise OSError("the server did not upgrade the connection")
    return found, head.partition(b"\r\n\r\n")[2]


def frame(opcode: int, data: bytes) -> bytes:
    """A frame the client sends: final, masked."""
    mask, size = os.urandom(4), len(data)
    if size < MEDIUM:
        head = struct.pack(">BB", FINAL | opcode, FINAL | size)
    elif size < 1 << 16:
        head = struct.pack(">BBH", FINAL | opcode, FINAL | MEDIUM, size)
    else:
        head = struct.pack(">BBQ", FINAL | opcode, FINAL | LONG, size)
    return head + mask + bytes(byte ^ mask[at % 4] for at, byte in enumerate(data))


class Client:
    def __init__(self, folder: Path) -> None:
        self.socket, self.buffer = connect(folder)
        self.number = 0

    def take(self, size: int) -> bytes:
        while len(self.buffer) < size:
            chunk = self.socket.recv(65536)
            if not chunk:
                raise OSError("the server closed the connection")
            self.buffer += chunk
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def message(self) -> str:
        """The next text message, whole; pings are answered and others skipped."""
        text = b""
        while True:
            first, second = self.take(2)
            size = second & 0x7F
            if size == MEDIUM:
                size = struct.unpack(">H", self.take(2))[0]
            elif size == LONG:
                size = struct.unpack(">Q", self.take(8))[0]
            data, opcode = self.take(size), first & 0x0F
            if opcode == PING:
                self.socket.sendall(frame(PONG, data))
            elif opcode == CLOSE:
                raise OSError("the server closed the connection")
            elif opcode in (CONTINUATION, TEXT):
                text += data
                if first & FINAL:
                    return text.decode()

    def say(self, message: dict[str, Any]) -> None:
        self.socket.sendall(frame(TEXT, json.dumps(message).encode()))

    def call(self, method: str, params: dict[str, Any]) -> Any:
        """The result of a request, or an `OSError` saying why there is none."""
        self.number += 1
        self.say({"id": self.number, "method": method, "params": params})
        while True:
            reply = json.loads(self.message())
            if reply.get("id") == self.number and ("result" in reply or "error" in reply):
                if "error" in reply:
                    raise OSError(str(reply["error"].get("message") or reply["error"]))
                return reply["result"]


def send(folder: Path, thread: str, text: str) -> None:
    client = Client(folder)
    client.call("initialize", {"clientInfo": {"name": "qoqpit", "version": "0"}})
    client.say({"method": "initialized"})
    client.call("thread/resume", {"threadId": thread, "excludeTurns": True})
    client.call("turn/start", {"threadId": thread, "input": [{"type": "text", "text": text}]})
    client.socket.close()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def watch(folder: Path, pid: int) -> None:
    """Run the server, and end it with its session. This is the watcher's own process."""
    extra = json.loads((folder / OPTIONS).read_text(encoding="utf-8"))
    listen = f"unix://{folder / SOCKET}"
    run = ["codex", "app-server", "--listen", listen, *extra]
    with (folder / LOG).open("ab") as log:
        server = subprocess.Popen(  # noqa: S603 - Codex with fixed options, no shell
            run, stdin=subprocess.DEVNULL, stdout=log, stderr=log
        )
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (folder / PID).write_text(str(server.pid), encoding="utf-8")
    started = time.monotonic()
    while server.poll() is None and time.monotonic() - started < WAIT:
        try:
            connect(folder)[0].close()
        except OSError:
            time.sleep(0.2)
            continue
        (folder / READY).write_text("", encoding="utf-8")
        break
    while server.poll() is None and folder.is_dir() and alive(pid):
        time.sleep(TICK)
    os.killpg(os.getpgid(0), signal.SIGTERM)


def serve(folder: Path, pid: int) -> int:
    for name in (READY, PID, SOCKET):
        with suppress(FileNotFoundError):
            (folder / name).unlink()
    watcher = subprocess.Popen(  # noqa: S603 - this script with fixed arguments, no shell
        [sys.executable, "-I", str(Path(__file__).resolve()), "watch", str(folder), str(pid)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    started = time.monotonic()
    while watcher.poll() is None and time.monotonic() - started < WAIT + 5:
        if (folder / READY).exists():
            return 0
        time.sleep(0.1)
    return 1


def main(argv: list[str]) -> int:
    if argv[:1] == ["serve"] and len(argv) == SERVE:
        return serve(Path(argv[1]), int(argv[2]))
    if argv[:1] == ["watch"] and len(argv) == WATCH:
        watch(Path(argv[1]), int(argv[2]))
        return 0
    if argv[:1] == ["send"] and len(argv) == SEND:
        try:
            send(Path(argv[1]), argv[2], argv[3])
        except (OSError, ValueError) as error:
            sys.stdout.write(f"error {str(error)[:200]}\n")
            return 1
        sys.stdout.write("sent\n")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
