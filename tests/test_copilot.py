import base64
import hashlib
import json
import os
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.harnesses import (
    HARNESSES,
    Harness,
    HarnessError,
    LaunchRequest,
    LoginTransfer,
    Model,
    Running,
    Usage,
    WaitingFor,
)
from qoqpit.kernel.places import Attachment, InputUncertainError, Place, TerminalInfo, TerminalSpec
from qoqpit.testing.fake_harness import (
    Asks,
    AsksPermission,
    Calls,
    Ends,
    Finishes,
    Interrupted,
    Returns,
    Says,
    Step,
    Takes,
)
from qoqpit.testing.harness_events import offer, take, until
from qoqpit.testing.harnesses import Drive
from qoqpit.testing.places import FakeAttachment, FakePlace
from tests import copilot_stand_in as copilot_fixture
from tests.builtin_harnesses import BuiltInHarnessContract
from tests.copilot_side_work import side
from tests.copilot_stand_in import IDLE, PERMISSION, PROMPT, RULE, WORKING, event
from tests.copilot_stand_in import MODELS as STAND_IN_MODELS

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli")]
PASTE = b"\x1b[200~"
STOP = b"\x03"
ESC = b"\x1b"


class Driver:
    def __init__(self, place: "CopilotPlace", name: str, command: Sequence[str]) -> None:
        self.place, self.name, self.command = place, name, command
        self.permission_agent: str | None = None
        self.background: dict[str, str] = {}

    async def instructions(self) -> str:
        if "--agent" not in self.command:
            return ""
        folder = PurePosixPath(self.command[self.command.index("--add-dir") + 1])
        agent = self.command[self.command.index("--agent") + 1]
        profile = await self.place.read_file(
            str(folder / ".github" / "agents" / f"{agent}.agent.md")
        )
        return profile.decode().split("\n---\n", 1)[1]

    async def received(self) -> list[str]:
        chunks = [chunk for chunk in self.place.typed[self.name] if chunk.startswith(PASTE)]
        return [chunk[len(PASTE) :].split(b"\x1b[201~")[0].decode() for chunk in chunks]

    async def stops(self) -> int:
        return self.place.typed[self.name].count(STOP)

    def write(
        self, kind: str, data: dict[str, object], id: str | None = None, *, agent: str | None = None
    ) -> None:
        self.place.append_file(self.place.logs[self.name], event(kind, data, id, agent=agent))

    def screen(self, footer: str = IDLE, draft: str = "") -> None:
        body = "\n  ".join(draft.split("\n"))
        shown = footer if footer == PERMISSION else f"{RULE}\n{PROMPT} {body}\n{RULE}\n{footer}"
        self.place.terminals_by_name[self.name].screen[:] = shown.encode()

    def usage(self, usage: Usage) -> None:
        self.write(
            "session.usage_record",
            {
                "usage": {
                    "model": usage.model,
                    "inputTokens": usage.input,
                    "cacheReadTokens": usage.cache_read,
                    "cacheWriteTokens": usage.cache_write,
                    "outputTokens": usage.output,
                    "reasoningEffort": usage.effort,
                }
            },
            usage.reply,
        )

    def request(self, step: Calls | AsksPermission) -> None:
        self.usage(step.usage)
        self.write(
            "assistant.message",
            {
                "messageId": step.usage.reply,
                "toolRequests": [
                    {
                        "toolCallId": step.call,
                        "name": step.tool,
                        "arguments": json.loads(step.input),
                    },
                ],
            },
        )

    async def play(self, *steps: Step) -> None:
        following_steps = (*steps[1:], None) if steps else ()
        for step, following in zip(steps, following_steps, strict=True):
            keys = self.place.typed[self.name]
            typed = keys.count(b"\r")
            await self.step(step)
            if isinstance(step, Finishes) and isinstance(following, Takes):
                with anyio.fail_after(2):
                    while keys.count(b"\r") == typed:  # noqa: ASYNC110 - watch the fake terminal input
                        await anyio.sleep(0.01)

    async def step(self, step: Step) -> None:
        match step:
            case Takes(text, _, images):
                self.screen(WORKING)
                attached = [
                    {"type": "file", "path": "/work/a.png", **self.asset(i)} for i in images
                ]
                self.write("user.message", {"content": text, "attachments": attached})
            case Says(text, usage) | Asks(text, usage):
                self.usage(usage)
                self.write("assistant.message", {"messageId": usage.reply, "content": text})
            case Calls():
                self.request(step)
            case AsksPermission():
                self.request(step)
                self.screen(PERMISSION)
                self.write("permission.requested", {"requestId": "permission"})
            case Returns(call, text, error, images):
                self.screen(WORKING)
                self.write(
                    "permission.completed",
                    {"requestId": "permission", "result": {"kind": "approved"}},
                )
                seen = [{"type": "image", **self.asset(image)} for image in images]
                result = {"content": text, "binaryResultsForLlm": seen}
                self.write(
                    "tool.execution_complete",
                    {"toolCallId": call, "result": result, "success": not error},
                )
            case Finishes() | Interrupted():
                self.finish()
                await anyio.sleep(0.09)
            case Ends():
                with anyio.CancelScope(shield=True):
                    if self.place.terminals_by_name.get(self.name) is not None:
                        await self.place.end(self.name)
            case _:
                side(self, step)

    def asset(self, image: EventImage) -> dict[str, object]:
        """Log a picture as Copilot does, before what names it, and name it."""
        named = {"assetId": f"sha256:{hashlib.sha256(image.data).hexdigest()}"}
        encoded = base64.b64encode(image.data).decode()
        data = {**named, "type": "image", "mimeType": image.mime, "data": encoded}
        self.write("session.binary_asset", {**data, "byteLength": len(image.data)})
        return {**named, "mimeType": image.mime, "byteLength": len(image.data)}

    def finish(self) -> None:
        self.screen()
        self.write("assistant.turn_end", {})

    def interrupt(self, key: bytes) -> None:
        self.write("abort", {"reason": "user_initiated"})
        if key == ESC:
            self.write(
                "permission.completed",
                {"requestId": "permission", "result": {"kind": "cancelled"}},
                agent=self.permission_agent,
            )
        self.finish()


class Input(FakeAttachment):
    def __init__(self, driver: Driver) -> None:
        super().__init__(driver.place.terminals_by_name[driver.name])
        self.driver = driver

    async def read(self) -> bytes:
        self.driver.place.captures += 1
        return await super().read()

    async def send(self, data: bytes) -> None:
        self.driver.place.typed[self.driver.name].append(data)
        if data in {STOP, ESC} and self.driver.place.confirms:
            self.driver.interrupt(data)
        elif data.startswith(PASTE):
            draft = data[len(PASTE) :].removesuffix(b"\x1b[201~").decode()
            self.driver.screen(draft=self.driver.place.replacement or draft)
        elif data == b"\r":
            self.driver.screen()


class CopilotPlace(FakePlace):
    def __init__(self) -> None:
        super().__init__()
        self.typed: dict[str, list[bytes]] = {}
        self.logs: dict[str, str] = {}
        self.drivers: dict[str, Driver] = {}
        self.confirms = True
        self.replacement: str | None = None
        self.captures = self.polls = 0

    async def terminals(self) -> list[TerminalInfo]:
        self.polls += 1
        return await super().terminals()

    async def start(self, spec: TerminalSpec) -> TerminalInfo:
        info = await super().start(spec)
        wrapper, conversation = spec.command[2:4]
        log = f"/sessions/{conversation}/events.jsonl"
        self.write_file(str(PurePosixPath(wrapper).with_name("transcript")), log.encode())
        self.logs[spec.name] = log
        self.typed[spec.name] = []
        driver = Driver(self, spec.name, spec.command)
        self.drivers[spec.name] = driver
        driver.screen()
        return info

    def attach(self, name: str) -> AbstractAsyncContextManager[Attachment]:
        @asynccontextmanager
        async def attached() -> AsyncIterator[Attachment]:
            yield Input(self.drivers[name])

        return attached()


async def load_harness() -> Harness:
    kernel = Kernel()
    await kernel.start()
    harness: Any = kernel.contributions.of(HARNESSES)["copilot"].implementation
    harness.poll, harness.confirm = 0.02, 0.25
    async with kernel.running():
        with anyio.fail_after(5):
            while not harness.capabilities.models:  # noqa: ASYNC110 - the plugin's job reads its native model list
                await anyio.sleep(0.02)
    assert harness.capabilities.models == (
        Model("fixture-native", "Fixture native", efforts=("low", "medium", "high")),
        Model("fixture-other", "Fixture other", efforts=STAND_IN_MODELS["fixture-other"][1]),
    )
    assert harness.smallest == "fixture-other"
    result: Harness = harness
    return result


@pytest.mark.parametrize("cooperative", [True, False], ids=["normal-exit", "ignores-eof"])
async def test_the_catalog_process_is_reaped_after_stdin_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, cooperative: bool
) -> None:
    program = tmp_path / "copilot"
    started = tmp_path / "catalog-pid"
    finished = tmp_path / "catalog-finished"
    fixture = Path(copilot_fixture.__file__)
    pause = 0.05 if cooperative else 3
    program.write_text(
        f"#!{sys.executable}\n"
        "import os, runpy, sys, time\n"
        "from pathlib import Path\n"
        f"Path({str(started)!r}).write_text(str(os.getpid()))\n"
        f"runpy.run_path({str(fixture)!r})['server']()\n"
        "assert sys.stdin.buffer.read() == b''\n"
        f"time.sleep({pause})\n"
        f"Path({str(finished)!r}).touch()\n"
    )
    program.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    with anyio.fail_after(2):
        await load_harness()
    assert finished.exists() is cooperative
    with pytest.raises(ProcessLookupError):
        os.kill(int(started.read_text()), 0)


@pytest.fixture(name="copilot_harness")
def fixture_harness() -> Harness:
    return anyio.run(load_harness)


class TestCopilot(BuiltInHarnessContract):
    @pytest.fixture
    def harness(self, copilot_harness: Harness) -> Harness:
        return copilot_harness

    @pytest.fixture
    def login_signal(self, monkeypatch: pytest.MonkeyPatch) -> LoginTransfer:
        monkeypatch.setenv(copilot_fixture.LOGIN_VARIABLE, copilot_fixture.LOGIN_SIGNAL)
        return LoginTransfer({copilot_fixture.LOGIN_VARIABLE: copilot_fixture.LOGIN_SIGNAL})

    @pytest.fixture
    def side_work_told(self) -> frozenset[str]:
        """A compaction and a shell, but no subagent in the background, whose end Copilot is
        not known to note."""
        return frozenset({"compaction", "command"})

    @pytest.fixture
    def place(self) -> Place:
        return CopilotPlace()

    @pytest.fixture
    def question_answered(self) -> bytes:
        return event("assistant.message", {"messageId": "m-1", "content": "Release planning"})

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:  # noqa: ARG002 - the driver's data is in the place
        assert isinstance(place, CopilotPlace)
        return lambda running: place.drivers[running.terminal or running.session]


@pytest.mark.parametrize("confirm", [True, False])
async def test_permission_stop_sends_one_escape_and_requires_the_cancel_record(
    copilot_harness: Harness,
    *,
    confirm: bool,
) -> None:
    place = CopilotPlace()
    place.confirms = confirm
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        await driver.play(Takes("open"))
        driver.screen(PERMISSION)
        driver.write("permission.requested", {"requestId": "permission"})
        await until(session, "waiting", "permission")
        assert await session.send("later") == "queued"
        assert place.typed["one"] == []
        if confirm:
            await session.stop()
            await until(session, "idle")
            assert place.typed["one"] == [ESC]
        else:
            for screen in (PERMISSION, IDLE, PERMISSION):
                driver.screen(screen)
                with pytest.raises(RpcError) as error:
                    await session.stop()
                assert error.value.code == REFUSED
                assert error.value.data["reason"] == (
                    "GitHub Copilot did not confirm the interruption. Check its terminal."
                )
            assert place.typed["one"] == [ESC]


async def test_a_background_permission_survives_the_main_turn_and_can_be_stopped(
    copilot_harness: Harness,
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    driver.permission_agent = "background"
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        await driver.play(Takes("open"))
        driver.write("permission.requested", {"requestId": "main"})
        driver.write("permission.requested", {"requestId": "discard", "parentToolCallId": "parent"})
        driver.write("permission.requested", {"requestId": "failed"}, agent="failed-agent")
        driver.write("permission.requested", {"requestId": "permission"}, agent="background")
        driver.write("subagent.completed", {"toolCallId": "parent"})
        driver.write("subagent.failed", {}, agent="failed-agent")
        driver.finish()
        driver.write("session.task_complete", {"summary": "Main turn finished."})

        assert [e.text for e in await take(session.events(), 2)] == ["open", "Main turn finished."]
        state = await session.state()
        assert (state.activity, state.waiting_for) == ("waiting", "permission")

        driver.screen(PERMISSION)
        await session.stop()
        await until(session, "idle")
        assert place.typed["one"] == [ESC]


async def test_usage_keeps_the_native_id_once_when_the_log_repeats_a_copied_reply(
    copilot_harness: Harness,
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    log = Path(__file__).with_name("fixtures") / "copilot" / "events.jsonl"
    place.write_file(place.logs["one"], log.read_bytes())
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        assert [item.text for item in await take(session.events(), 2)] == [
            "Hello",
            "Fixture complete.",
        ]
        assert [
            (u.fresh_input, u.cache_read, u.cache_write, u.output) for u in await session.usage()
        ] == [
            (30, 30, 0, 5),
            (10, 30, 20, 7),
        ]


@pytest.mark.parametrize(
    ("shown", "waiting"),
    [
        ("╭──╮\n│ Confirm folder trust │\n│ esc to cancel │\n╰──╯", "permission"),
        ("Please run /login to sign in", "login"),
    ],
)
async def test_start_up_waits_without_typing_into_a_native_question(
    copilot_harness: Harness,
    shown: str,
    waiting: WaitingFor,
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    place.drivers["one"].write("session.start", {})
    place.terminals_by_name["one"].screen[:] = shown.encode()
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        await until(session, "waiting", waiting)
        assert await offer(session, "hold this") is None
        await session.stop()
        assert place.typed["one"] == []


@pytest.mark.parametrize("deferred", [False, True], ids=["direct", "deferred"])
async def test_an_unconfirmed_enter_leaves_the_following_message_held(
    copilot_harness: Harness, monkeypatch: pytest.MonkeyPatch, *, deferred: bool
) -> None:
    place = CopilotPlace()
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    send = Input.send
    missed = anyio.Event()

    async def lose_first_enter(view: Input, data: bytes) -> None:
        if data == b"\r" and not missed.is_set():
            place.typed["one"].append(data)
            missed.set()
            raise InputUncertainError("tmux did not confirm the Enter")
        await send(view, data)

    monkeypatch.setattr(Input, "send", lose_first_enter)
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        if deferred:
            driver.screen(PERMISSION)
            await until(session, "waiting", "permission")
            assert await offer(session, "First.") is None
            assert await offer(session, "Second.") is None
            driver.screen()
            await until(session, "idle")
        with pytest.raises(InputUncertainError, match="did not confirm"):
            await offer(session, "First.")
        assert await offer(session, "Second.") is None
        assert await driver.received() == ["First."]
        assert place.typed["one"].count(b"\r") == 1
        assert b"First." in place.terminals_by_name["one"].screen


@pytest.mark.parametrize(
    ("text", "replacement"),
    [
        ("Original text", "Originaltext"),
        ("\n".join(f"line {index}" for index in range(13)), "[Paste #1 - 14 lines]"),
    ],
)
async def test_an_edited_or_collapsed_draft_is_left_for_the_person(
    copilot_harness: Harness,
    text: str,
    replacement: str,
) -> None:
    place = CopilotPlace()
    place.replacement = replacement
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    driver = place.drivers["one"]
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        with pytest.raises(HarnessError, match="Review or clear"):
            await session.send(text)
        driver.screen(draft=text)
        await anyio.sleep(0.1)
        assert place.typed["one"] == [PASTE + text.encode() + b"\x1b[201~"]
        place.replacement = None
        driver.screen()
        assert await offer(session, "next") == "delivered"
        assert await driver.received() == [text, "next"]
