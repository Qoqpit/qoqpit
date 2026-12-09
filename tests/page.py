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
from playwright.sync_api import BrowserContext, ConsoleMessage, Locator, Page, expect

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

    def __init__(
        self, data: Path | None, harness: FakeHarness, prepare: Prepare | None, place: FakePlace
    ) -> None:
        super().__init__(data)
        self.contributions.add(HARNESSES, "test", harness)
        self.contributions.add(PLACES, "test", place)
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
    kernel: Kernel | None = None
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
def served(  # noqa: PLR0913 - the kernel's data, address and stand-ins, each optional
    data: Path | None,
    port: int,
    harness: FakeHarness,
    prepare: Prepare | None = None,
    place: FakePlace | None = None,
    *,
    browser_origin: str | None = None,
) -> Iterator[Served]:
    """Serve a kernel on `port` in a thread of its own until the context ends, with the
    fake place or `place`; without `data`, it keeps everything in memory. A page opened
    from `browser_origin` is let in too, as one served through a forwarded address."""
    serving = Served(port, harness)

    async def serve() -> None:
        serving.loop = asyncio.get_running_loop()
        kernel = PreparedKernel(data, harness, prepare, place or FakePlace())
        serving.kernel = kernel
        app = create_app(kernel, port, browser_origin=browser_origin)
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


def regular_answers(kernel: Served) -> None:
    """Have the sessions ask for Regular answers, which add no note to a typed message, for a
    test that reads the words the agent is given as they were typed."""
    kernel.call("kernel.settings.set", {"key": "kernel.sessions.answerLength", "value": "regular"})


class Opened:
    """The page in a browser context of its own, with what it requested and reported."""

    def __init__(self, context: BrowserContext, address: str) -> None:
        self.context = context
        self.requests: list[str] = []
        self.errors: list[str] = []
        """Errors the page's code raised."""
        self.console: list[str] = []
        """Errors the browser reported, such as a connection that failed."""
        context.on("request", lambda request: self.requests.append(request.url))
        self.page = context.new_page()
        self.page.on("websocket", lambda socket: self.requests.append(socket.url))
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("console", self.reported)
        self.page.goto(address)
        expect(self.page.locator("body")).to_have_attribute("data-connection", "connected")

    def reported(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self.console.append(message.text)

    def row(self, name: str) -> Locator:
        return self.page.locator(".row", has_text=name)

    def close(self) -> None:
        self.context.close()
        assert self.errors == []


def show_sidebar(page: Page) -> None:
    """Bring the sidebar back unless it shows already, as on a telephone while nothing else is
    shown, where it takes the whole screen."""
    if page.locator(".sidebar").is_hidden():
        page.get_by_role("button", name="Show the sidebar").first.click()
    expect(page.locator(".sidebar")).to_be_visible()


def catch_file_choosers(page: Page) -> None:
    """Have the browser hand the page's file choosers to the test from now on.

    Why: `expect_file_chooser` asks for them without waiting for the answer, so under load a
    chooser opened right after can come first and is missed; asked for at a test's start, the
    choosers are caught long before the test opens one."""
    page.on("filechooser", lambda _chooser: None)
    page.evaluate("0")


def choose_agent(dialog: Locator, harness: str) -> None:
    """Choose the card of the harness `harness`, by its id, in the New session form."""
    dialog.locator(f'input[name=harness][value="{harness}"]').check()


def unfold_advanced(dialog: Locator) -> Locator:
    """Unfold the New session form's advanced options, unless they are unfolded, and give
    the form back."""
    fold = dialog.locator("details.advanced")
    if fold.get_attribute("open") is None:
        fold.locator("summary").click()
    return dialog
