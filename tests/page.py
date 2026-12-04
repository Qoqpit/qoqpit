"""The page against a kernel served in this process, with the fake harness and place."""

import asyncio
import json
import threading
import time
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import uvicorn

from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace

Prepare = Callable[[Kernel], Awaitable[None]]


class PreparedKernel(Kernel):
    """A kernel with the fake harness and place that runs `prepare` once its sessions
    are open, before the server takes connections."""

    def __init__(self, data: Path | None, harness: FakeHarness, prepare: Prepare | None) -> None:
        super().__init__(data)
        self.contributions.add(HARNESSES, "test", harness)
        self.contributions.add(PLACES, "test", FakePlace())
        self.prepare = prepare

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        async with super().running():
            if self.prepare is not None:
                await self.prepare(self)
            yield


@dataclass
class Served:
    port: int
    harness: FakeHarness
    loop: asyncio.AbstractEventLoop | None = None
    server: uvicorn.Server | None = None
    failure: list[BaseException] = field(default_factory=list)

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Call a method over HTTP, as another client of the kernel does."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/v1",
            data=body.encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as reply:
            answer = json.load(reply)
        assert "result" in answer, answer
        return answer["result"]

    def run(self, work: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
        """Run `work` on the kernel's event loop and return its result."""
        assert self.loop is not None
        return asyncio.run_coroutine_threadsafe(work(), self.loop).result(timeout=5)


@contextmanager
def served(
    data: Path | None, port: int, harness: FakeHarness, prepare: Prepare | None = None
) -> Iterator[Served]:
    """Serve a kernel on `port` in a thread of its own until the context ends; without
    `data`, it keeps everything in memory."""
    serving = Served(port, harness)

    async def serve() -> None:
        serving.loop = asyncio.get_running_loop()
        app = create_app(PreparedKernel(data, harness, prepare), port)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        serving.server = uvicorn.Server(config)
        await serving.server.serve()

    def thread() -> None:
        try:
            asyncio.run(serve())
        except BaseException as error:  # noqa: BLE001 - reported to the test by `failure`
            serving.failure.append(error)

    runner = threading.Thread(target=thread, daemon=True)
    runner.start()
    deadline = time.monotonic() + 10
    while not (serving.server and serving.server.started):
        assert not serving.failure, serving.failure
        assert runner.is_alive(), "the kernel stopped while starting"
        assert time.monotonic() < deadline, "the kernel did not start"
        time.sleep(0.02)
    try:
        yield serving
    finally:
        serving.server.should_exit = True
        runner.join(timeout=10)
    assert not serving.failure, serving.failure
