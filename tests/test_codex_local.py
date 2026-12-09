"""The codex plugin on the local place, in the test's own tmux, with a stand-in for Codex
(`tests/codex_stand_in.py`) and a home of the test's own, alone and through the public API."""

import hashlib
import os
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Harness, LaunchRequest, Running
from qoqpit.kernel.places import PLACES, Attachment, Place
from qoqpit.testing.harness_events import offer, take, to_the_end, until
from qoqpit.testing.place_reading import read_until
from tests.chats import changes, subscribed
from tests.codex import PLUGIN, codex, stand_in
from tests.places import kernel_place, own_tmux

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="needs /proc"),
    pytest.mark.usefixtures("measure_plugin_launchers"),
]
FIND_TIMEOUT = PLUGIN.Timing().find
SAVED = 'model = "model-sol"\nmodel_reasoning_effort = "low"\n'


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class Machine:
    home: Path
    data: Path
    work: Path

    @property
    def config(self) -> Path:
        return self.home / ".codex" / "config.toml"

    def digest(self) -> str:
        return hashlib.sha256(self.config.read_bytes()).hexdigest()


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Machine]:
    home, work, programs = tmp_path / "home", tmp_path / "work", tmp_path / "bin"
    for folder in (home / ".codex", work, programs):
        folder.mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text(SAVED)
    (home / ".codex" / "auth.json").write_text('{"auth_mode": "stand-in"}\n')
    stand_in(programs)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    with own_tmux(tmp_path / "data"):
        yield Machine(home, tmp_path / "data", work)


@pytest.fixture
async def place(machine: Machine) -> AsyncIterator[Place]:
    async with kernel_place(machine.data) as local:
        yield local


async def started(harness: Harness, place: Place, request: LaunchRequest) -> Running:
    launch = await harness.launch(request, place)
    await place.start(launch.terminal(request.session))
    return Running(request.session, launch, request.session)


async def test_a_session_runs_answers_and_is_followed_again_leaving_the_defaults(
    machine: Machine, place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = machine.digest()
    harness = codex(start=10, check=0.1, find=FIND_TIMEOUT)

    running = await started(harness, place, LaunchRequest("s1", str(machine.work)))

    async with harness.open(running, place) as session:
        assert await session.send("Hello") == "delivered"
        assert [e.text for e in await take(session.events(), 2)] == ["Hello", "Echo: Hello"]
        await until(session, "idle")

        text = "one\ntwo"
        attach = place.attach
        delayed = False

        @asynccontextmanager
        async def slow_attach(name: str) -> AsyncIterator[Attachment]:
            nonlocal delayed
            if not delayed:
                await anyio.sleep(0.150)
                delayed = True
            async with attach(name) as terminal:
                yield terminal

        with monkeypatch.context() as patch:
            patch.setattr(place, "attach", slow_attach)
            assert await session.send(text) == "delivered"
        assert delayed

        events = await take(session.events(), 4)
        assert [e.text for e in events][2:] == [text, f"Echo: {text}"]
        await until(session, "idle")
        conversation = await session.conversation()

    async with codex(check=0.1, find=FIND_TIMEOUT).open(running, place) as again:
        assert await take(again.events(), 4) == events
        assert await again.conversation() == conversation
        assert [(u.fresh_input, u.cache_write, u.cache_read) for u in await again.usage()] == [
            (10, 20, 30),
            (10, 20, 30),
        ]
        with anyio.fail_after(10):
            await again.end()
        assert (await again.state()).activity == "ended"
    assert machine.digest() == before
    await place.end("s1")


async def test_a_timed_out_read_does_not_type_a_message_until_the_screen_can_be_read(
    machine: Machine, place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = codex(start=10, check=0.1, find=FIND_TIMEOUT)

    running = await started(harness, place, LaunchRequest("s1", str(machine.work)))
    attach = place.attach
    readable = anyio.Event()

    @asynccontextmanager
    async def slow_attach(name: str) -> AsyncIterator[Attachment]:
        await readable.wait()
        async with attach(name) as terminal:
            yield terminal

    async with harness.open(running, place) as session:
        assert await session.send("Hello") == "delivered"
        await take(session.events(), 2)
        await until(session, "idle")

        text = "one\ntwo"
        monkeypatch.setattr(place, "attach", slow_attach)
        assert await offer(session, text) is None

        readable.set()
        assert await offer(session, text) == "delivered"
        await take(session.events(), 4)
        await until(session, "idle")
        await session.end()
        assert [event.text for event in await to_the_end(session.events())] == [
            "Hello",
            "Echo: Hello",
            text,
            f"Echo: {text}",
        ]
    await place.end("s1")


async def test_a_resumed_process_does_not_keep_the_turn_that_was_cut_short(
    machine: Machine, place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QOQPIT_FIXTURE_OPEN_ON_RESUME", "1")
    harness = codex(check=0.1, find=FIND_TIMEOUT)
    running = await started(harness, place, LaunchRequest("s1", str(machine.work)))
    async with harness.open(running, place) as session:
        assert await session.send("work on the report") == "delivered"
        await until(session, "working")
        conversation = await session.conversation()
        assert conversation is not None
        await place.end("s1")

    request = LaunchRequest("s2", str(machine.work), resume=conversation)
    resumed = await started(harness, place, request)
    async with harness.open(resumed, place) as session:
        assert [event.text for event in await take(session.events(), 1)] == ["work on the report"]
        assert (await session.state()).activity == "idle"
        assert await session.send("work on the next report") == "delivered"
        await until(session, "working")
    await place.end("s2")


@pytest.mark.parametrize("question", ["trust", "sign-in"])
async def test_a_start_up_question_waits_for_the_person_and_nothing_answers_it(
    machine: Machine, place: Place, question: str
) -> None:
    before = machine.digest()
    folder = machine.work
    if question == "trust":
        folder = machine.work.parent / "repository"
        (folder / ".git").mkdir(parents=True)
    else:
        (machine.home / ".codex" / "auth.json").unlink()
    harness = codex(start=1, check=0.1)
    running = await started(harness, place, LaunchRequest("s2", str(folder)))

    async with harness.open(running, place) as session:
        with anyio.fail_after(10):
            await until(session, "waiting", "permission" if question == "trust" else "question")
        assert await session.send("Hello") == "queued"
        assert next(t for t in await place.terminals() if t.name == "s2").alive

    assert not (machine.home / ".codex" / "sessions").exists()
    assert machine.digest() == before
    await place.end("s2")


async def test_a_model_the_account_does_not_offer_waits_with_the_reason(
    machine: Machine,
    place: Place,
) -> None:
    harness = codex(check=0.1, find=FIND_TIMEOUT)
    running = await started(harness, place, LaunchRequest("s3", str(machine.work), "model-luna"))

    async with harness.open(running, place) as session:
        await session.send("Hello")
        events = await take(session.events(), 2)
        await until(session, "waiting", "question")

    assert "model-luna` does not exist" in events[1].text
    await place.end("s3")


async def call(kernel: Kernel, method: str, **params: Any) -> Any:
    return await kernel.call(method, params)


async def chat(
    kernel: Kernel, id: str, count: int, *, messages_only: bool = False
) -> list[tuple[str, str]]:
    with anyio.fail_after(10):
        while True:
            events = (await call(kernel, "kernel.sessions.chat", id=id))["events"]
            shown = [
                (event["sender"]["kind"], event["text"])
                for event in events
                if not messages_only or event["kind"] == "message"
            ]
            if len(shown) >= count:
                return shown
            await anyio.sleep(0.1)


async def usage_of(kernel: Kernel, id: str) -> dict[str, Any]:
    usage: dict[str, Any] = await call(kernel, "kernel.usage.get", id=id)
    return usage


async def state(kernel: Kernel, id: str, wanted: str) -> dict[str, Any]:
    info: dict[str, Any]
    with anyio.fail_after(10):
        while (info := await call(kernel, "kernel.sessions.get", id=id))["state"] != wanted:  # noqa: ASYNC110 - the API is polled
            await anyio.sleep(0.1)
    return info


async def test_a_session_is_created_messaged_stopped_resumed_and_ended_through_the_api(
    machine: Machine,
) -> None:
    before = machine.digest()
    kernel = Kernel(machine.data)
    async with kernel.running():
        harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
        harness.timing = type(harness.timing)(check=0.1, quiet=0.5, find=1)
        new = {"harness": "codex", "place": "local", "folder": str(machine.work)}
        session = await call(kernel, "kernel.sessions.create", **new)
        id = session["id"]

        await call(kernel, "kernel.sessions.send", id=id, text="Hello")
        assert await chat(kernel, id, 2, messages_only=True) == [
            ("person", "Hello"),
            ("agent", "Echo: Hello"),
        ]
        await state(kernel, id, "idle")
        await call(kernel, "kernel.sessions.send", id=id, text="work on the report")
        await state(kernel, id, "working")
        await call(kernel, "kernel.sessions.stop", id=id)
        idle = await state(kernel, id, "idle")
        place = kernel.contributions.of(PLACES)["local"].implementation
        async with place.attach(session["terminal"]) as terminal:
            await terminal.send(b"\x1b[200~/exit\x1b[201~\r")
        stopped = await state(kernel, id, "interrupted")

        resumed = await call(kernel, "kernel.sessions.resume", id=id)
        await call(kernel, "kernel.sessions.send", id=id, text="Again")
        told = await chat(kernel, id, 5, messages_only=True)
        with anyio.fail_after(10):
            while (await usage_of(kernel, id))["tokens"]["input"] < 120:  # noqa: ASYNC110 - the API is polled
                await anyio.sleep(0.1)
        usage = await usage_of(kernel, id)
        await call(kernel, "kernel.sessions.end", id=id)
        ended = await state(kernel, id, "ended")

    assert idle["conversation"] == stopped["conversation"] == resumed["conversation"]
    assert ended["conversation"] == idle["conversation"]
    assert told == [
        ("person", "Hello"),
        ("agent", "Echo: Hello"),
        ("person", "work on the report"),
        ("person", "Again"),
        ("agent", "Echo: Again"),
    ]
    assert usage["tokens"]["input"] == 120
    assert machine.digest() == before


@pytest.mark.parametrize("line_break", ["\n", "\r\n"], ids=["lf", "crlf"])
async def test_a_recorded_codex_turn_clears_its_waiting_message_after_one_enter(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, line_break: str
) -> None:
    key_log = machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(key_log))
    expected = "First line\n  Indented second line"
    text = expected.replace("\n", line_break)
    kernel = Kernel(machine.data)
    async with kernel.running():
        harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
        harness.timing = type(harness.timing)(check=0.1, find=FIND_TIMEOUT)
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id = session["id"]
        place = kernel.contributions.of(PLACES)["local"].implementation
        async with place.attach(session["terminal"]) as terminal:
            await read_until(terminal, "Ask Codex to do anything")
        connection = subscribed(kernel)
        sent = await call(kernel, "kernel.sessions.send", id=id, text=text)
        assert await chat(kernel, id, 2, messages_only=True) == [
            ("person", expected),
            ("agent", f"Echo: {expected}"),
        ]
        page = await call(kernel, "kernel.sessions.chat", id=id)
        notices = changes(connection)

    waiting = sent["event"]
    assert (sent["delivery"], waiting["waiting"], waiting["text"]) == ("delivered", True, text)
    assert [bytes.fromhex(line) for line in key_log.read_text().splitlines()] == [
        b"\x1b[200~" + expected.encode() + b"\x1b[201~",
        b"\n",
    ]
    assert page["waiting"] == []
    assert [notice["replaces"] for notice in notices if notice["replaces"] is not None] == [
        waiting["id"]
    ]


async def test_the_person_can_remove_one_of_two_identical_queued_messages(
    machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_log = machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(key_log))
    kernel = Kernel(machine.data)
    async with kernel.running():
        harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
        harness.timing = type(harness.timing)(check=0.1, find=FIND_TIMEOUT)
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id = session["id"]
        await call(kernel, "kernel.sessions.send", id=id, text="Warm up")
        await chat(kernel, id, 2, messages_only=True)
        await state(kernel, id, "idle")
        place = kernel.contributions.of(PLACES)["local"].implementation
        async with place.attach(session["terminal"]) as terminal:
            await terminal.send(b"\x10")
        assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"
        keys = key_log.read_text()
        connection = subscribed(kernel)
        first = await call(kernel, "kernel.sessions.send", id=id, text="Same words")
        second = await call(kernel, "kernel.sessions.send", id=id, text="Same words")
        removed = await call(
            kernel, "kernel.sessions.removeWaiting", id=id, event=first["event"]["id"]
        )
        assert removed["outcome"] == "removed"
        pending = await call(kernel, "kernel.sessions.chat", id=id)
        assert pending["waiting"] == [second["event"]]
        assert key_log.read_text() == keys

        async with place.attach(session["terminal"]) as terminal:
            await terminal.send(b"y")
        assert await chat(kernel, id, 4, messages_only=True) == [
            ("person", "Warm up"),
            ("agent", "Echo: Warm up"),
            ("person", "Same words"),
            ("agent", "Echo: Same words"),
        ]
        page = await call(kernel, "kernel.sessions.chat", id=id)
        attempted = await call(
            kernel, "kernel.sessions.removeWaiting", id=id, event=second["event"]["id"]
        )
        assert attempted["outcome"] == "alreadyTaken"
        assert attempted["reason"]
        assert await call(kernel, "kernel.sessions.chat", id=id) == page
        assert [change["event"]["id"] for change in changes(connection) if change["gone"]] == [
            first["event"]["id"]
        ]
        assert key_log.read_text()[len(keys) :].splitlines() == [
            "79",
            b"\x1b[200~Same words\x1b[201~".hex(),
            "0a",
        ]


async def test_an_unframed_codex_takes_queued_chat_messages_in_order_after_approval(
    machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_log = machine.work / "keys.hex"
    monkeypatch.setenv("QOQPIT_FIXTURE_UNFRAMED_KEYS", str(key_log))
    kernel = Kernel(machine.data)
    async with kernel.running():
        harness: Any = kernel.contributions.of(HARNESSES)["codex"].implementation
        harness.timing = type(harness.timing)(check=0.1, quiet=0.2, find=FIND_TIMEOUT)
        session = await call(
            kernel,
            "kernel.sessions.create",
            harness="codex",
            place="local",
            folder=str(machine.work),
        )
        id = session["id"]
        await call(kernel, "kernel.sessions.send", id=id, text="First note")
        assert await chat(kernel, id, 2, messages_only=True) == [
            ("person", "First note"),
            ("agent", "Echo: First note"),
        ]
        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == []
        await state(kernel, id, "idle")

        place = kernel.contributions.of(PLACES)["local"].implementation
        async with place.attach(session["terminal"]) as terminal:
            await terminal.send(b"\x10")
        waiting = await state(kernel, id, "waiting")
        assert waiting["waitingFor"] == "permission"
        before = key_log.read_text()
        assert before.splitlines()[-1] == "10"

        second = "\nSecond note\ncontinued\n"
        for text in (second, "Third note"):
            await call(kernel, "kernel.sessions.send", id=id, text=text)
        held = await call(kernel, "kernel.sessions.chat", id=id)
        assert [event["text"] for event in held["waiting"]] == [second, "Third note"]
        assert key_log.read_text() == before

        async with place.attach(session["terminal"]) as terminal:
            await terminal.send(b"y")
        assert await chat(kernel, id, 6, messages_only=True) == [
            ("person", "First note"),
            ("agent", "Echo: First note"),
            ("person", "Second note\ncontinued"),
            ("agent", "Echo: \nSecond note\ncontinued\n"),
            ("person", "Third note"),
            ("agent", "Echo: Third note"),
        ]
        assert (await call(kernel, "kernel.sessions.chat", id=id))["waiting"] == []
        assert [bytes.fromhex(line) for line in key_log.read_text().splitlines()] == [
            b"\x1b[200~First note\x1b[201~",
            b"\n",
            b"\x10",
            b"y",
            b"\x1b[200~\nSecond note\ncontinued\n\x1b[201~",
            b"\n",
            b"\x1b[200~Third note\x1b[201~",
            b"\n",
        ]
