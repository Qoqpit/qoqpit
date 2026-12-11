"""The claude-code plugin: the harness contract, played as Claude Code writes its hooks'
events and its transcript, and what only Claude Code does."""

import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import (
    HARNESSES,
    Harness,
    HarnessError,
    InputEventsSession,
    LaunchRequest,
    LoginTransfer,
    Running,
    SourceLaunch,
    Usage,
)
from qoqpit.kernel.places import CommandResult, Place
from qoqpit.plugin_api import asks
from qoqpit.testing.fake_harness import AsksPermission, Calls, Ends, Finishes, Returns, Says, Takes
from qoqpit.testing.harness_events import offer, take, to_the_end, until
from qoqpit.testing.harnesses import Drive
from qoqpit.testing.places import FakePlace
from tests import claude_stand_in as claude_fixture
from tests.builtin_harnesses import BuiltInHarnessContract
from tests.claude_code import (
    CONFIGURATION,
    HOOK,
    ClaudeDriver,
    claude_code,
    recorded,
    state_file,
    transcript_of,
    typed,
)

pytestmark = pytest.mark.anyio
TRUST = (
    b"\x1b[1m Accessing workspace:\x1b[0m\r\n /work/new\r\n"
    b" Quick safety check: Is this a project you created or one you trust?\r\n"
    b" \x1b[36m\xe2\x9d\xaf No, exit\x1b[0m\r\n   Yes, I trust this folder\r\n"
    b" Enter to confirm \xc2\xb7 Esc to cancel\r\n"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class TestClaudeCode(BuiltInHarnessContract):
    @pytest.fixture
    def harness(self) -> Harness:
        return claude_code()

    @pytest.fixture
    def login_signal(self, monkeypatch: pytest.MonkeyPatch) -> LoginTransfer:
        monkeypatch.setenv(claude_fixture.LOGIN_VARIABLE, claude_fixture.LOGIN_SIGNAL)
        return LoginTransfer({claude_fixture.LOGIN_VARIABLE: claude_fixture.LOGIN_SIGNAL})

    @pytest.fixture
    def models_read(self) -> bytes:
        return json.dumps(claude_fixture.model_rows()).encode()

    @pytest.fixture
    def question_answered(self) -> bytes:
        return claude_fixture.claude_result("Release planning").encode()

    @pytest.fixture
    def drive(self, harness: Harness, place: Place) -> Drive:  # noqa: ARG002 - the driver knows the place only
        assert isinstance(place, FakePlace)
        return lambda running: ClaudeDriver(place, running)


async def launched(
    harness: Harness, place: FakePlace, request: LaunchRequest, *, start: bool = True
) -> tuple[Running, ClaudeDriver]:
    launch = await harness.launch(request, place)
    terminal = (await place.start(launch.terminal(request.session))).name
    running = Running(request.session, launch, terminal)
    return running, ClaudeDriver(place, running, start=start)


async def test_the_kernel_loads_it_as_a_built_in_harness() -> None:
    kernel = Kernel()
    await kernel.start()

    assert "claude-code" in kernel.contributions.of(HARNESSES)


async def test_a_launch_fixes_the_conversation_and_hooks_only_this_launch() -> None:
    place, harness = FakePlace(), claude_code()
    person = f"{CONFIGURATION}/settings.json"
    place.write_file(person, b'{"env": {"A": "1"}}\n')
    before = dict(place.files)

    launch = await harness.launch(LaunchRequest("s1", "/work", instructions="Be brief."), place)
    again = await harness.launch(LaunchRequest("s1", "/work"), place)
    resumed = await harness.launch(LaunchRequest("s2", "/work", resume=launch.conversation), place)

    folder = f"{FakePlace.LAUNCHES}/s1"
    assert launch.command[:3] == ["claude", "--session-id", launch.conversation]
    assert launch.command[3:] == [
        "--settings",
        f"{folder}/settings.json",
        "--append-system-prompt",
        "Be brief.",
    ]
    assert again.conversation == launch.conversation
    assert resumed.command[1:3] == ["--resume", launch.conversation]
    assert place.files[person] is before[person]
    assert place.files[person].data == b'{"env": {"A": "1"}}\n'
    written = set(place.files) - set(before)
    assert all(path.startswith(f"{FakePlace.LAUNCHES}/") for path in written)
    hooks = json.loads(place.files[f"{folder}/settings.json"].data)["hooks"]
    assert hooks["Stop"] == [
        {"hooks": [{"type": "command", "command": f"python3 -I {folder}/hook.py"}]}
    ]
    assert place.modes[f"{folder}/hook.py"] == 0o600


async def test_a_launch_refuses_what_claude_code_cannot_resume() -> None:
    with pytest.raises(ValueError, match="cannot resume 'earlier'"):
        await claude_code().launch(LaunchRequest("s1", "/work", resume="earlier"), FakePlace())


class FoldersPlace(FakePlace):
    """A fake place whose `test -d` knows the folders it is told of."""

    def __init__(self, folders: set[str]) -> None:
        super().__init__()
        self.folders = folders

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command[:2]) == ["test", "-d"]:
            return CommandResult(int(command[2] not in self.folders), b"", b"", timed_out=False)
        return await super().run(command, time_limit, folder)


@pytest.mark.parametrize("reference", [True, False])
async def test_a_kind_s_reference_is_named_and_may_be_read_without_a_question(
    reference: bool,  # noqa: FBT001 - a parameter of the test
) -> None:
    kind = "/fake/launches/s1-kind"
    place = FoldersPlace({f"{kind}/reference"} if reference else set())
    request = LaunchRequest("s1", "/work", instructions="Review it.", kind_folder=kind)

    launch = await claude_code().launch(request, place)

    settings = json.loads(place.files[f"{FakePlace.LAUNCHES}/s1/settings.json"].data)
    prompt = launch.command[launch.command.index("--append-system-prompt") + 1]
    if reference:
        assert prompt.startswith("Review it.\n\n")
        assert f"{kind}/reference" in prompt
        assert settings["permissions"] == {"allow": [f"Read(/{kind}/reference/**)"]}
    else:
        assert prompt == "Review it."
        assert "permissions" not in settings
    assert not any(option.startswith("--add-dir") for option in launch.command)


async def test_native_admission_uses_the_enqueue_record_and_its_position() -> None:
    place, harness = FakePlace(), claude_code()
    request = LaunchRequest("s1", "/work/fixture")
    running, driver = await launched(harness, place, request)
    rows = recorded("transcript.jsonl").splitlines(keepends=True)
    place.write_file(driver.transcript, b"".join(rows))
    async with harness.open(running, place) as session:
        assert isinstance(session, InputEventsSession)
        events = await take(session.events_with_input(), 19)
        queued = [event for event in events if event.kind == "input-accepted"]
        assert [event.text for event in queued] == ["Also a vegetable, please.", "midturn note"]
        assert [event.position.offset for event in queued if event.position is not None] == [
            len(b"".join(rows[:3])),
            len(b"".join(rows[:12])),
        ]


async def test_a_recorded_transcript_reads_as_its_note_says() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work/fixture"))
    place.write_file(driver.transcript, recorded("transcript.jsonl"))

    async with harness.open(running, place) as session:
        events = await take(session.events(), 17)
        usage = await session.usage()

    assert [(event.kind, event.text) for event in events] == [
        ("person", "Without using any tools, list three fruits."),
        ("assistant", "Apple, banana, cherry."),
        ("person", "Also a vegetable, please."),
        ("assistant", "Carrot."),
        ("person", "Run: echo hi"),
        ("tool-call", '{"command": "echo hi"}'),
        ("tool-result", "hi"),
        ("person", "midturn note"),
        ("assistant", "It printed hi."),
        ("assistant", "No response requested."),
        ("person", "line one\nline two"),
        ("person", "Show <pasted_content x> literally"),
        ("assistant", "Shown."),
        ("person", "Write the numbers to two hundred."),
        ("assistant", "one two three"),
        ("person", "[Request interrupted by user] is what it said?"),
        ("assistant", "Yes."),
    ]
    note = recorded("README.md").decode()
    total = re.search(r"\| Total +\| +(\d+) \| +(\d+) \| +(\d+) \| +(\d+) \|", note)
    assert total is not None
    counted = tuple(map(int, total.groups()))
    assert [u.reply for u in usage] == [f"msg_0{n}" for n in range(1, 8)]
    assert tuple(sum(getattr(u, kind) for u in usage) for kind in COUNTS) == counted
    assert sum(u.input for u in usage) == 44611


COUNTS = ("fresh_input", "cache_write", "cache_read", "output")


async def test_two_sessions_in_one_folder_each_show_their_own_conversation() -> None:
    place, harness = FakePlace(), claude_code()
    one, first = await launched(harness, place, LaunchRequest("one", "/work/same"))
    two, second = await launched(harness, place, LaunchRequest("two", "/work/same"))

    async with harness.open(one, place) as a, harness.open(two, place) as b:
        await first.play(Takes("First."), Says("One.", Usage("r1", "m")), Finishes())
        await second.play(Takes("Second."), Says("Two.", Usage("r2", "m")), Finishes())

        assert [e.text for e in await take(a.events(), 2)] == ["First.", "One."]
        assert [e.text for e in await take(b.events(), 2)] == ["Second.", "Two."]
        assert await a.conversation() != await b.conversation()
    assert first.transcript != second.transcript


async def test_a_question_in_the_terminal_holds_messages_until_it_is_answered() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    ask = '{"questions": [{"question": "Tea or coffee?"}]}'
    async with harness.open(running, place) as session:
        await session.send("Ask me.")
        await driver.play(Takes("Ask me."), Calls("AskUserQuestion", ask, "c1", Usage("r1", "m")))
        driver.hook("PermissionRequest", tool_name="AskUserQuestion")
        await until(session, "waiting", "question")

        assert await offer(session, "Tea.") is None
        assert await driver.received() == ["Ask me."]

        await driver.play(Returns("c1", "Tea"))
        await until(session, "working")
        assert await offer(session, "Tea.") == "queued"
        await typed(place, "s1", "Tea.")
        assert await driver.received() == ["Ask me.", "Tea."]


async def test_a_start_up_question_waits_for_the_person_and_holds_messages() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"), start=False)
    terminal = place.terminals_by_name["s1"]
    terminal.output(TRUST)
    async with harness.open(running, place) as session:
        await until(session, "waiting", "permission")

        assert await offer(session, "Hello.") is None
        assert bytes(terminal.screen) == TRUST
        assert place.files[state_file(running)].data == b""

        terminal.screen.clear()
        driver.hook("SessionStart", source="startup")
        await until(session, "idle")
        assert await offer(session, "Hello.") == "delivered"
        await typed(place, "s1", "Hello.")


async def test_a_question_worded_in_another_case_still_waits_for_the_person() -> None:
    place, harness = FakePlace(), claude_code()
    running, _driver = await launched(harness, place, LaunchRequest("s1", "/work"), start=False)
    terminal = place.terminals_by_name["s1"]
    terminal.output(TRUST.replace(b"Enter to confirm", b"enter to confirm"))
    async with harness.open(running, place) as session:
        await until(session, "waiting", "permission")
        assert await offer(session, "Hello.") is None


async def test_another_start_up_question_is_one_to_answer() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    terminal = place.terminals_by_name["s1"]
    terminal.output(b" Autocompact now defaults to 400k tokens\r\n \xe2\x9d\xaf Apply\r\n")
    terminal.output(b" Enter to confirm \xc2\xb7 Esc to close\r\n")
    async with harness.open(running, place) as session:
        await until(session, "waiting", "question")

        assert await session.send("Hello.") == "queued"
        with pytest.raises(HarnessError, match="asks a question"):
            await session.end()
        assert "Hello." not in await driver.received()


async def test_a_turn_no_hook_ended_ends_as_claude_code_s_status_says() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    pid = next(t.pid for t in await place.terminals() if t.name == "s1")
    async with harness.open(running, place) as session:
        await session.send("Fix it.")
        await driver.play(Takes("Fix it."), Says("Fixing.", Usage("r1", "m")))
        await until(session, "working")

        place.write_file(f"{CONFIGURATION}/sessions/{pid}.json", b'{"status": "idle"}')

        await until(session, "idle")


async def test_a_terminal_that_ends_ends_the_session_with_its_whole_transcript() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Fix it."), Says("Fixed.", Usage("r1", "m")))
        await place.end("s1")

        assert [e.text for e in await to_the_end(session.events())] == ["Fix it.", "Fixed."]
        assert (await session.state()).activity == "ended"
        with pytest.raises(HarnessError):
            await session.send("More.")


async def test_a_permission_question_holds_messages_and_end_waits_for_the_end() -> None:
    place, harness = FakePlace(), claude_code(end=0.2)
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Build."), AsksPermission("Bash", "{}", "c1", Usage("r1", "m")))
        await until(session, "waiting", "permission")
        assert await offer(session, "Also this.") is None

        await driver.play(Returns("c1", "built"), Says("Built.", Usage("r2", "m")), Finishes())
        await until(session, "idle")
        assert await offer(session, "Also this.") == "delivered"
        with pytest.raises(HarnessError, match="did not end"):
            await session.end()
        assert await driver.received() == ["Also this.", "/exit"]


async def test_clear_begins_a_conversation_the_session_follows() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Before."), Says("One.", Usage("r1", "m")), Finishes())
        await take(session.events(), 2)
        driver.hook("SessionEnd", reason="clear")
        driver.conversation = "0b6f2d9a-3c1e-4f5a-8b7d-6e5f4a3b2c1d"
        driver.transcript = transcript_of("/work", driver.conversation)
        driver.hook("SessionStart", source="clear")
        await driver.play(Takes("After."), Says("Two.", Usage("r2", "m")), Finishes())

        assert [e.text for e in await take(session.events(), 4)][2:] == ["After.", "Two."]
        assert await session.conversation() == driver.conversation
        assert (await session.state()).activity == "idle"


async def test_a_session_it_did_not_launch_is_refused() -> None:
    harness, place = claude_code(), FakePlace()
    launch = await harness.launch(LaunchRequest("s1", "/work"), place)

    with pytest.raises(HarnessError, match="not a session"):
        async with harness.open(Running("s1", launch), place):
            pass


@pytest.mark.parametrize(
    ("event", "state"),
    [
        ({"hook_event_name": "SessionStart", "source": "startup"}, ["idle", None]),
        ({"hook_event_name": "SessionStart", "source": "compact"}, None),
        ({"hook_event_name": "UserPromptSubmit", "prompt": "Hi"}, ["working", None]),
        ({"hook_event_name": "PreToolUse", "tool_name": "Bash"}, ["working", None]),
        (
            {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion"},
            ["waiting", "question"],
        ),
        ({"hook_event_name": "PermissionRequest", "tool_name": "Bash"}, ["waiting", "permission"]),
        ({"hook_event_name": "Stop", "last_assistant_message": "Done."}, ["idle", None]),
        (
            {"hook_event_name": "Stop", "last_assistant_message": "Which **one?**"},
            ["waiting", "question"],
        ),
        ({"hook_event_name": "StopFailure"}, ["idle", None]),
        ({"hook_event_name": "SessionEnd", "reason": "prompt_input_exit"}, ["ended", None]),
        ({"hook_event_name": "SessionEnd", "reason": "clear"}, None),
        ({"hook_event_name": "Notification", "notification_type": "idle_prompt"}, None),
    ],
)
def test_the_hook_reports_the_state_of_each_event(
    event: dict[str, str], state: list[str | None] | None
) -> None:
    assert HOOK.line(event | {"session_id": "c1"}, asks)["state"] == state


async def test_the_hook_writes_one_line_beside_itself_and_prints_nothing(tmp_path: Path) -> None:
    place = FakePlace()
    await claude_code().launch(LaunchRequest("one", "/work"), place)
    for name in ("hook.py", "agent_text.py"):
        (tmp_path / name).write_bytes(await place.read_file(f"{FakePlace.LAUNCHES}/one/{name}"))
    event = {"hook_event_name": "Stop", "session_id": "c1", "transcript_path": "/t.jsonl"}
    event["last_assistant_message"] = "„Który test?”"

    runs = [
        await anyio.run_process(
            [sys.executable, "-I", str(tmp_path / "hook.py")],
            input=data,
        )
        for data in (json.dumps(event).encode(), b"not json", b"[]")
    ]

    assert [(run.stdout, run.stderr) for run in runs] == [(b"", b"")] * 3
    [line] = (tmp_path / "state.jsonl").read_text().splitlines()
    assert json.loads(line) | {"at": 0} == {
        "at": 0,
        "event": "Stop",
        "conversation": "c1",
        "transcript": "/t.jsonl",
        "state": ["waiting", "question"],
    }


async def test_a_session_resumed_after_its_agent_ended_runs_again_with_its_history() -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    async with harness.open(running, place) as session:
        await driver.play(Takes("Before."), Says("One.", Usage("r1", "m")), Finishes(), Ends())
        await until(session, "ended")
    await place.end("s1")

    request = LaunchRequest("s1", "/work", resume=running.launch.conversation)
    running, driver = await launched(harness, place, request, start=False)
    async with harness.open(running, place) as session:
        assert [e.text for e in await take(session.events(), 2)] == ["Before.", "One."]
        assert (await session.state()).activity == "idle"
        driver.hook("SessionStart", source="resume")
        assert await session.send("After.") == "delivered"
        await driver.play(Takes("After."), Says("Two.", Usage("r2", "m")), Finishes())

        assert [e.text for e in await take(session.events(), 4)] == [
            "Before.",
            "One.",
            "After.",
            "Two.",
        ]
        await until(session, "idle")
        assert [u.reply for u in await session.usage()] == ["r1", "r2"]
        assert [(t.name, t.alive) for t in await place.terminals()] == [("s1", True)]


async def test_a_launch_carries_the_chosen_model_and_a_model_source_s_options() -> None:
    place, harness = FakePlace(), claude_code()
    source = SourceLaunch(
        {"QOQPIT_TEST_ADDRESS": "http://127.0.0.1:9/v1"},
        {"QOQPIT_TEST_KEY": "synthetic-key-0123456789"},
        ["--source-option"],
    )

    launch = await harness.launch(
        LaunchRequest("s1", "/work", "gateway-large", source=source), place
    )
    own = await harness.launch(LaunchRequest("s2", "/work"), place)
    chosen = await harness.launch(LaunchRequest("s3", "/work", "claude-sonnet-5-5[1m]"), place)

    assert launch.command[:3] == ["claude", "--source-option", "--session-id"]
    assert launch.command[-2:] == ["--model", "gateway-large"]
    assert launch.environment == {
        "QOQPIT_TEST_ADDRESS": "http://127.0.0.1:9/v1",
        "QOQPIT_TEST_KEY": "synthetic-key-0123456789",
    }
    assert "synthetic-key-0123456789" not in " ".join(launch.command)
    assert (own.environment, "--model" in own.command) == ({}, False)
    assert (chosen.environment, chosen.command[-2:]) == ({}, ["--model", "claude-sonnet-5-5[1m]"])


async def test_a_reply_s_model_is_counted_exactly_as_the_reply_names_it() -> None:
    place, harness = FakePlace(), claude_code()
    request = LaunchRequest("s1", "/work", "gateway-large", source=SourceLaunch())
    running, driver = await launched(harness, place, request)
    models = ["gateway-large-20261001", "gateway-large-fast-20261001", "gateway-large"]
    async with harness.open(running, place) as session:
        await driver.play(
            Takes("Fix it."),
            *(Says(f"Part {n}.", Usage(f"r{n}", model)) for n, model in enumerate(models)),
            Finishes(),
        )
        await take(session.events(), 4)

        assert [u.model for u in await session.usage()] == models
