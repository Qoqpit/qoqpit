"""Exercise Codex's launch, session files, and screen."""

import os
import re
import tomllib
from collections.abc import Sequence
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import (
    HARNESSES,
    Harness,
    HarnessError,
    LaunchRequest,
    Model,
    Running,
    SourceLaunch,
    Usage,
)
from qoqpit.kernel.places import CommandResult
from qoqpit.testing.fake_harness import AsksPermission, Finishes, Says, Takes
from qoqpit.testing.harness_events import offer, take, to_the_end, until
from qoqpit.testing.places import FakeAttachment
from tests.codex import (
    BOX,
    PLUGIN,
    SESSIONS,
    CodexDriver,
    CodexPlace,
    codex,
    recorded,
    stand_in,
)

pytestmark = pytest.mark.anyio
COUNTS = ("fresh_input", "cache_write", "cache_read", "output")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def launched(
    harness: Harness, place: CodexPlace, request: LaunchRequest
) -> tuple[Running, CodexDriver]:
    launch = await harness.launch(request, place)
    terminal = (await place.start(launch.terminal(request.session))).name
    running = Running(request.session, launch, terminal)
    return running, CodexDriver(place, running)


async def test_the_kernel_loads_it_and_reads_its_models_from_codex() -> None:
    kernel = Kernel()
    await kernel.start()
    harness = kernel.contributions.of(HARNESSES)["codex"].implementation
    assert harness.capabilities.models == ()

    async with kernel.running():
        with anyio.fail_after(10):
            while not harness.capabilities.models:  # noqa: ASYNC110 - the plugin's job reads them
                await anyio.sleep(0.05)

    assert harness.capabilities.models == (
        Model("model-sol", "Model Sol", efforts=("low", "medium", "high", "xhigh", "max", "ultra")),
        Model("model-luna", "Model Luna", efforts=("low", "medium", "high")),
    )
    assert not harness.capabilities.reports_state


async def test_a_kernel_that_stops_while_codex_lists_its_models_leaves_no_codex_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = tmp_path / "started"
    slow = tmp_path / "codex"
    slow.write_text(
        f'#!/bin/sh\necho $$ > "{started}.part" && mv "{started}.part" "{started}"\nexec sleep 30\n'
    )
    slow.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    async with Kernel().running():
        with anyio.fail_after(10):
            while not started.exists():  # noqa: ASYNC110 - the plugin's job starts codex
                await anyio.sleep(0.02)
    pid = int(started.read_text())

    with anyio.fail_after(5):
        while alive(pid):  # noqa: ASYNC110 - the kernel's stop kills it
            await anyio.sleep(0.02)


def alive(pid: int) -> bool:
    """Whether the process is there and has not ended (a zombie has)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


async def test_its_models_are_none_without_a_codex_that_lists_them(tmp_path: Path) -> None:
    (tmp_path / "failing").write_text("#!/bin/sh\nexit 1\n")
    (tmp_path / "failing").chmod(0o755)

    assert await PLUGIN.read_models(str(tmp_path / "missing")) == ()
    assert await PLUGIN.read_models(str(tmp_path / "failing")) == ()
    assert await PLUGIN.read_models(str(stand_in(tmp_path))) != ()
    assert PLUGIN.listed(b"not json") == PLUGIN.listed(b'{"models": [{"slug": 1}]}') == ()


async def test_a_launch_runs_codex_alone_with_its_model_and_writes_nothing() -> None:
    place, harness = CodexPlace(), codex()

    plain = await harness.launch(LaunchRequest("s1", "/work"), place)
    chosen = await harness.launch(LaunchRequest("s1", "/work", "model-luna"), place)

    assert list(plain.command) == ["codex", "--no-daemon"]
    assert list(chosen.command) == ["codex", "--no-daemon", "--model", "model-luna"]
    assert plain.conversation is None
    assert place.files == {}


async def test_a_place_without_proc_cannot_launch_codex() -> None:
    class NoProc(CodexPlace):
        async def run(
            self, command: Sequence[str], time_limit: float, folder: str | None = None
        ) -> CommandResult:
            if list(command) == ["python3", "-I", "-c", PLUGIN.FIND]:
                return CommandResult(1, b"", b"no /proc", timed_out=False)
            return await super().run(command, time_limit, folder)

    place = NoProc()
    with pytest.raises(HarnessError, match="Linux with readable /proc"):
        await codex().launch(LaunchRequest("s1", "/work"), place)
    assert not place.terminals_by_name


async def test_a_resume_names_its_conversation_and_takes_no_instructions_again() -> None:
    place, harness = CodexPlace(), codex()
    request = LaunchRequest("s2", "/work", instructions="Be brief.", resume="thread-1")

    launch = await harness.launch(request, place)

    assert list(launch.command) == ["codex", "resume", "--no-daemon", "thread-1"]
    assert launch.conversation == "thread-1"
    with pytest.raises(ValueError, match="cannot resume"):
        await harness.launch(LaunchRequest("s2", "/work", resume=" "), place)


async def test_full_access_is_codex_s_own_full_access_preset_and_the_default() -> None:
    harness = codex()
    start = harness.capabilities.start
    assert start is not None
    request = LaunchRequest("s1", "/work", permission_mode="full-access")

    launch = await harness.launch(request, CodexPlace())

    (full,) = (mode for mode in start.permission_modes if mode.id == "full-access")
    assert start.permission_default == "full-access"
    assert (full.name, full.unattended) == ("Full access", True)
    assert "without asking" in full.note
    assert list(launch.command) == [
        "codex",
        "--no-daemon",
        "--sandbox",
        "danger-full-access",
        "--ask-for-approval",
        "never",
    ]


class FoldersPlace(CodexPlace):
    """A place whose `test -d` knows one folder."""

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command[:2]) == ["test", "-d"]:
            return CommandResult(int(command[2] != "/kind/reference"), b"", b"", timed_out=False)
        return await super().run(command, time_limit, folder)


@pytest.mark.parametrize(
    ("instructions", "kind", "told"),
    [
        ('Say "hi"\nthen\tstop; ✓ \x7f', None, 'Say "hi"\nthen\tstop; ✓ \x7f'),
        (
            "Review it.",
            "/kind",
            (
                "Review it.\n\nYour reference material is in /kind/reference;"
                " read files there when you need them."
            ),
        ),
        ("Review it.", "/elsewhere", "Review it."),
        ("  ", None, None),
    ],
)
async def test_a_kind_s_instructions_are_codex_s_developer_instructions(
    instructions: str, kind: str | None, told: str | None
) -> None:
    request = LaunchRequest("s1", "/work", instructions=instructions, kind_folder=kind)

    launch = await codex().launch(request, FoldersPlace())

    given = [value for value in launch.command if value.startswith("developer_instructions=")]
    assert [tomllib.loads(value)["developer_instructions"] for value in given] == (
        [told] if told else []
    )


async def test_a_model_source_s_options_come_before_the_plugin_s() -> None:
    source = SourceLaunch(
        {"OPENAI_BASE_URL": "http://127.0.0.1:9"}, {"OPENAI_API_KEY": "k"}, ["-c", "x=1"]
    )
    request = LaunchRequest("s1", "/work", "gateway-model", resume="thread-1", source=source)

    launch = await codex().launch(request, CodexPlace())

    assert list(launch.command) == [
        "codex",
        "resume",
        "-c",
        "x=1",
        "--no-daemon",
        "--model",
        "gateway-model",
        "thread-1",
    ]
    assert dict(launch.environment) == {
        "OPENAI_BASE_URL": "http://127.0.0.1:9",
        "OPENAI_API_KEY": "k",
    }


async def test_a_recorded_session_file_reads_as_its_note_says() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work/fixture"))
    place.write_file(driver.path, recorded("rollout.jsonl"))
    place.rollouts[place.terminals_by_name["s1"].info.pid or 0] = [driver.path]

    async with harness.open(running, place) as session:
        events = await take(session.events(), 16)
        usage = await session.usage()
        await until(session, "idle")

    lines = "first pasted line\nsecond pasted line\nthird pasted line"
    refused = "The model `standin-model` does not exist or you do not have access to it."
    assert [(event.kind, event.text) for event in events] == [
        ("person", "Say hello"),
        ("assistant", "Echo: Say hello"),
        ("person", "please run it"),
        ("tool-call", '{"cmd": "echo hi > made.txt"}'),
        ("tool-result", "(shortened for the fixture)"),
        ("assistant", "Ran it."),
        ("person", "slow work"),
        ("person", "slow work again"),
        ("person", "steer now"),
        ("assistant", "Echo: steer now"),
        ("person", "ask me"),
        ("assistant", "Which one: the first or the second?"),
        ("person", "fail model"),
        ("assistant", refused),
        ("person", lines),
        ("assistant", f"Echo: {lines}"),
    ]
    assert (events[3].tool, events[3].call, events[4].call, events[4].error) == (
        "exec_command",
        "call_3",
        "call_3",
        True,
    )
    assert [event.reply for event in events[:6]] == [None, "resp_1", None, "resp_3", None, "resp_4"]
    note = recorded("README.md").decode()
    total = re.search(r"\| Total +\| +(\d+) \| +(\d+) \| +(\d+) \| +(\d+) \|", note)
    assert total is not None
    assert [u.reply for u in usage] == ["resp_1", "resp_3", "resp_4", "resp_7", "resp_8", "resp_9"]
    assert tuple(sum(getattr(u, kind) for u in usage) for kind in COUNTS) == tuple(
        map(int, total.groups())
    )
    assert sum(u.input for u in usage) == 22000
    assert {u.model for u in usage} == {"standin-model"}


async def test_a_question_on_the_screen_prevents_typing_until_it_is_gone() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    terminal = place.terminals_by_name["s1"]
    terminal.screen.clear()
    terminal.output(
        b"  Hooks need review\r\n  1 hook is new or changed.\r\n"
        b"  Hooks can run outside the sandbox after you trust them.\r\n"
        b"\x1b[1m\xe2\x80\xba 1. Review hooks\x1b[0m\r\n"
    )
    terminal.output(b"  enter confirm \xc2\xb7 esc skip\r\n")
    async with harness.open(running, place) as session:
        await until(session, "waiting", "permission")

        assert await offer(session, "Hello.") is None
        with pytest.raises(HarnessError, match="no message box"):
            await session.end()
        assert await driver.received() == []

        terminal.output(BOX.encode())
        await until(session, "idle")
        assert await offer(session, "Hello.") == "delivered"
        assert await driver.received() == ["Hello."]


async def test_delivery_needs_the_current_composer_even_after_startup() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    terminal = place.terminals_by_name["s1"]
    async with harness.open(running, place) as session:
        assert await session.send("First.") == "delivered"
        terminal.screen.clear()
        terminal.output(b"\xe2\x80\xba 1. A menu item\r\n")
        assert await offer(session, "Second.") is None
        assert await offer(session, "Second.") is None
        assert await driver.received() == []
        assert b"\r\r\n" not in terminal.screen
        terminal.screen.clear()
        terminal.output(BOX.encode())
        assert await offer(session, "Second.") == "delivered"
        assert await driver.received() == ["Second."]


async def test_enter_is_held_if_the_composer_disappears_after_pasting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, harness = CodexPlace(), codex()
    running, _ = await launched(harness, place, LaunchRequest("s1", "/work"))
    terminal = place.terminals_by_name["s1"]
    keys: list[bytes] = []
    entered = anyio.Event()

    async def send(attachment: FakeAttachment, data: bytes) -> None:
        keys.append(data)
        if data.startswith(b"\x1b[200~"):
            attachment.terminal.screen.clear()
            attachment.terminal.output(b"\xe2\x80\xba 1. A menu item\r\n")
        elif data == b"\r":
            entered.set()

    monkeypatch.setattr(FakeAttachment, "send", send)
    async with harness.open(running, place) as session:
        assert await session.send("Held.") == "queued"
        assert keys == [b"\x1b[200~Held.\x1b[201~"]
        terminal.screen.clear()
        terminal.output(BOX.replace("Ask Codex to do anything", "Held.").encode())
        with anyio.fail_after(2):
            await entered.wait()
        assert keys == [b"\x1b[200~Held.\x1b[201~", b"\r"]


@pytest.mark.parametrize(
    ("screen", "waiting"),
    [
        (
            ["  Welcome to Codex", "> 1. Sign in with ChatGPT", "  Press enter to continue"],
            "login",
        ),
        (
            [
                "  Trust this folder?",
                "\u203a 1. Trust and continue",
                "  enter continue · esc back · ^c quit",
            ],
            "permission",
        ),
        (
            [
                "  Would you like to run the following command?",
                "  Press enter to confirm or esc to cancel",
            ],
            "permission",
        ),
        (["\u203a Ask Codex to do anything", "  ? for shortcuts"], None),
        (
            ["  Press enter to continue", "\u203a Ask Codex to do anything", "  ? for shortcuts"],
            None,
        ),
    ],
)
def test_a_question_is_told_by_its_footer(screen: list[str], waiting: str | None) -> None:
    assert PLUGIN.question_on(PLUGIN.lines_of("\r\n".join(screen).encode())) == waiting


async def test_an_approval_mid_turn_is_seen_on_the_screen() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(
            Takes("Build."),
            AsksPermission("exec_command", '{"cmd": "make"}', "c1", Usage("r1", "m")),
        )
        await until(session, "waiting", "permission")

        assert await session.send("Also this.") == "queued"
        assert await driver.received() == []


async def test_a_turn_the_model_refuses_waits_for_the_person_with_the_reason() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work", "model-luna"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Hello."))
        error = {
            "message": "The model `model-luna` does not exist or you do not have access to it."
        }
        driver.event("task_complete", last_agent_message=None, error=error)

        await until(session, "waiting", "question")
        assert [e.text for e in await take(session.events(), 2)][1] == error["message"]


async def test_two_sessions_in_one_folder_each_show_their_own_conversation() -> None:
    place, harness = CodexPlace(), codex()
    one, first = await launched(harness, place, LaunchRequest("one", "/work/same"))
    two, second = await launched(harness, place, LaunchRequest("two", "/work/same"))

    async with harness.open(one, place) as a, harness.open(two, place) as b:
        await first.play(Takes("First."), Says("One.", Usage("r1", "m")), Finishes())
        await second.play(Takes("Second."), Says("Two.", Usage("r2", "m")), Finishes())

        assert [e.text for e in await take(a.events(), 2)] == ["First.", "One."]
        assert [e.text for e in await take(b.events(), 2)] == ["Second.", "Two."]
        assert await a.conversation() == first.thread
        assert await b.conversation() == second.thread


async def test_a_new_conversation_in_the_same_codex_is_followed() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Before."), Says("One.", Usage("r1", "m")), Finishes())
        await take(session.events(), 2)
        driver.thread = "0b6f2d9a-3c1e-4f5a-8b7d-6e5f4a3b2c1d"
        driver.path = f"{SESSIONS}/rollout-2026-12-04T11-00-00-{driver.thread}.jsonl"
        await driver.play(Takes("After."), Says("Two.", Usage("r2", "m")), Finishes())

        assert [e.text for e in await take(session.events(), 4)][2:] == ["After.", "Two."]
        assert await session.conversation() == driver.thread


async def test_a_terminal_that_ends_ends_the_session_with_its_whole_file() -> None:
    place, harness = CodexPlace(), codex()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Fix it."), Says("Fixed.", Usage("r1", "m")))
        await until(session, "working")
        await place.end("s1")

        assert [e.text for e in await to_the_end(session.events())] == ["Fix it.", "Fixed."]
        assert (await session.state()).activity == "ended"
        assert await session.conversation() == driver.thread
        with pytest.raises(HarnessError):
            await session.send("More.")


async def test_end_types_exit_and_waits_for_the_end() -> None:
    place, harness = CodexPlace(), codex(end=0.2)
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await until(session, "idle")
        with pytest.raises(HarnessError, match="did not end"):
            await session.end()

        assert await driver.received() == ["/exit"]


async def test_a_session_it_did_not_launch_is_refused() -> None:
    harness, place = codex(), CodexPlace()
    launch = await harness.launch(LaunchRequest("s1", "/work"), place)

    with pytest.raises(HarnessError, match="not a session"):
        async with harness.open(Running("s1", launch), place):
            pass
