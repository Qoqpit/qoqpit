"""Manual Linux check against the installed Copilot CLI and an offline loopback provider."""

import json
import os
import sys
import threading
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES
from tests.places import own_tmux
from tests.test_codex_local import chat, state, usage_of

MARKER = "QOQPIT_KIND_MARKER"


class Fixture(BaseHTTPRequestHandler):
    seen: ClassVar[list[bool]] = []
    release: ClassVar[threading.Event] = threading.Event()

    def answer(self) -> tuple[dict[str, object], str]:
        messages = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        self.seen.append(MARKER in json.dumps(messages))
        latest = json.dumps(messages[-1])
        if "QOQPIT_SLOW" in latest:
            self.release.wait(timeout=15)
        if "QOQPIT_PERMISSION" in latest:
            call = {
                "index": 0,
                "id": "test-call",
                "type": "function",
                "function": {
                    "name": "bash",
                    "arguments": json.dumps(
                        {
                            "command": "touch evidence.txt",
                            "description": "Write fixture evidence",
                        }
                    ),
                },
            }
            return {"role": "assistant", "tool_calls": [call]}, "tool_calls"
        return {"role": "assistant", "content": "Fixture complete."}, "stop"

    def do_POST(self) -> None:
        delta, finish = self.answer()
        frame = {
            "id": "fixture",
            "object": "chat.completion.chunk",
            "model": "fixture",
            "created": 1,
            "usage": {
                "prompt_tokens": 60,
                "completion_tokens": 5,
                "prompt_tokens_details": {"cached_tokens": 30},
            },
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            for content, reason in ((delta, None), ({}, finish)):
                message = {
                    **frame,
                    "choices": [{"index": 0, "delta": content, "finish_reason": reason}],
                }
                self.wfile.write(f"data: {json.dumps(message)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")


async def lifecycle(kernel: Kernel, folder: Path) -> None:
    params = {"harness": "copilot", "place": "local", "folder": str(folder), "kind": "fixture"}
    started = await kernel.call("kernel.sessions.create", params)
    id = started["id"]
    try:
        first = "QOQPIT_FIRST\n  indented continuation\n\nLast fixture line"
        await kernel.call("kernel.sessions.send", {"id": id, "text": first})
        assert ("agent", "Fixture complete.") in await chat(kernel, id, 2)
        await state(kernel, id, "idle")
        await clear_wrapped_draft(kernel, id, started["terminal"])
        await kernel.call("kernel.sessions.send", {"id": id, "text": "QOQPIT_SLOW"})
        await state(kernel, id, "working")
        await kernel.call("kernel.sessions.stop", {"id": id})
        await state(kernel, id, "idle")
        Fixture.release.set()
        await kernel.call("kernel.sessions.send", {"id": id, "text": "QOQPIT_PERMISSION"})
        assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"
        await kernel.call("kernel.sessions.stop", {"id": id})
        await state(kernel, id, "idle")
        assert not (folder / "evidence.txt").exists()

        place = kernel.contributions.of(PLACES)["local"].implementation
        async with place.attach(started["terminal"]) as terminal:
            await terminal.send(b"\x04")
        stopped = await state(kernel, id, "interrupted")
        resumed = await kernel.call("kernel.sessions.resume", {"id": id})
        assert started["conversation"] == stopped["conversation"] == resumed["conversation"]
        await kernel.call("kernel.sessions.send", {"id": id, "text": "QOQPIT_RESUMED"})
        await state(kernel, id, "idle")
        with anyio.fail_after(10):
            while (await usage_of(kernel, id))["tokens"]["input"] != 180:  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.1)
        assert len(Fixture.seen) == 4
        assert all(Fixture.seen)
        sys.stdout.write(
            "PASS: native CLI, stop, permission cancellation, "
            "same conversation and kind, 180 input tokens\n"
        )
    except TimeoutError:
        place = kernel.contributions.of(PLACES)["local"].implementation
        async with place.attach(started["terminal"]) as terminal:
            sys.stderr.write(repr(await terminal.read()) + "\n")
        raise
    finally:
        await kernel.call("kernel.sessions.end", {"id": id})
    await state(kernel, id, "ended")


async def run(root: Path, port: int) -> None:
    data, folder, home = root / "data", root / "work", root / "home"
    untrusted = root / "untrusted"
    for path in (folder, untrusted, home / ".copilot"):
        path.mkdir(parents=True)
    config = home / ".copilot" / "config.json"
    config.write_text(json.dumps({"trustedFolders": [str(folder)]}))
    kind = data / "agent-kinds" / "fixture" / "AGENT.md"
    kind.parent.mkdir(parents=True)
    kind.write_text(f"---\nname: Fixture\n---\n{MARKER}\n")
    os.environ.update(
        {
            "HOME": str(home),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "COPILOT_OFFLINE": "true",
            "COPILOT_MODEL": "fixture",
            "COPILOT_PROVIDER_BASE_URL": f"http://127.0.0.1:{port}/v1",
            "GH_TOKEN": "synthetic-token",
        }
    )
    kernel = Kernel(data)
    with own_tmux(data):
        async with kernel.running():
            trial = await kernel.call(
                "kernel.sessions.create",
                {
                    "harness": "copilot",
                    "place": "local",
                    "folder": str(untrusted),
                },
            )
            assert (await state(kernel, trial["id"], "waiting"))["waitingFor"] == "permission"
            await kernel.call("kernel.sessions.end", {"id": trial["id"]})
            sys.stdout.write("PASS: untrusted folder waits for the person\n")
            await lifecycle(kernel, folder)


async def clear_wrapped_draft(kernel: Kernel, id: str, name: str) -> None:
    text = (
        "This is an ordinary sentence with several words followed by a second phrase on "
        "the same logical line. It exceeds the native terminal width."
    )
    place = kernel.contributions.of(PLACES)["local"].implementation
    with anyio.fail_after(5):
        while True:
            async with place.attach(name) as terminal:
                if b"Manual Approval" in await terminal.read():
                    break
            await anyio.sleep(0.1)
    with pytest.raises(RpcError) as raised:
        await kernel.call("kernel.sessions.send", {"id": id, "text": text})
    assert raised.value.code == REFUSED
    assert "Review or clear" in raised.value.data["reason"]
    async with place.attach(name) as terminal:
        assert b"It exceeds the native terminal width." in await terminal.read()
        await terminal.send(b"\x03")


def main() -> None:
    if set(os.environ) & {
        "TMUX",
        "COPILOT_HOME",
        "COPILOT_GITHUB_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "COPILOT_PROVIDER_API_KEY",
        "COPILOT_PROVIDER_BEARER_TOKEN",
    }:
        sys.exit("Run this manual fixture with an empty environment as documented.")
    with (
        TemporaryDirectory(prefix="qoqpit-copilot-") as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server,
    ):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            anyio.run(run, Path(folder), server.server_port)
        finally:
            Fixture.release.set()
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
