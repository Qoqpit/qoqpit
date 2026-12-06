"""A lost Enter can leave the first message in the terminal's composer."""

from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing

import anyio
import pytest

from qoqpit.kernel.file_lines import FileLine
from qoqpit.kernel.harnesses import InputEventsSession, LaunchRequest, Usage
from qoqpit.kernel.input_confirmation import FILE_BOUNDARY
from qoqpit.kernel.places import CommandResult, InputUncertainError
from qoqpit.testing.fake_harness import AsksPermission, Returns, Takes
from qoqpit.testing.harness_events import offer, take, until
from qoqpit.testing.places import FakeAttachment, FakePlace
from tests.claude_code import claude_code
from tests.codex import APPROVAL, BOX, PASTED, CodexPlace, codex
from tests.test_claude_code import launched as claude_launch
from tests.test_codex import launched as codex_launch

pytestmark = pytest.mark.anyio


class Composer:
    def __init__(self, *, like_codex: bool = False) -> None:
        self.like_codex = like_codex
        self.writes: list[bytes] = []
        self.draft = ""
        self.submitted: list[str] = []
        self.lost = anyio.Event()

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def send(attachment: FakeAttachment, data: bytes) -> None:
            await self.write(attachment, data)

        monkeypatch.setattr(FakeAttachment, "send", send)

    async def write(self, attachment: FakeAttachment, data: bytes) -> None:
        self.writes.append(data)
        if data == b"\r":
            if not self.lost.is_set():
                self.lost.set()
                raise InputUncertainError("tmux did not confirm the Enter")
            self.submitted.append(self.draft)
            self.draft = ""
        else:
            pasted = PASTED.fullmatch(data)
            self.draft += (data if pasted is None else pasted[1]).decode()
        shown = (
            BOX.replace("Ask Codex to do anything", self.draft or "Ask Codex to do anything")
            if self.like_codex
            else self.draft
        )
        attachment.terminal.screen[:] = shown.encode()

    def submit_manually(self, attachment: FakeAttachment) -> None:
        self.submitted.append(self.draft)
        self.draft = ""
        attachment.terminal.screen[:] = BOX.encode() if self.like_codex else b""


async def test_codex_holds_the_second_message_while_the_first_draft_is_unconfirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, harness = CodexPlace(), codex(paste=0)
    running, driver = await codex_launch(harness, place, LaunchRequest("one", "/work"))
    driver.terminal.screen[:] = APPROVAL.encode()
    await driver.play(Takes("First."))
    composer = Composer(like_codex=True)
    composer.install(monkeypatch)

    async with harness.open(running, place) as session:
        await until(session, "waiting", "permission")
        previous = await take(session.events(), 1)
        assert await offer(session, "First.") is None
        assert await offer(session, "Second.") is None
        driver.terminal.screen[:] = BOX.encode()
        with pytest.raises(InputUncertainError, match="did not confirm the Enter"):
            await offer(session, "First.")
        await driver.play(Takes("Earlier input"))
        [earlier] = await take(session.events(previous[0].id), 1)
        assert earlier.text == "Earlier input"
        assert len(composer.writes) == 2
        assert composer.draft == "First."
        assert composer.submitted == []
        assert await offer(session, "Second.") is None
        composer.submit_manually(FakeAttachment(driver.terminal))
        await driver.play(Takes("First."))
        await take(session.events(earlier.id), 1)
        assert await offer(session, "Second.") is not None
        assert composer.submitted == ["First.", "Second."]


async def test_claude_holds_the_second_message_while_the_first_draft_is_unconfirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, harness = FakePlace(), claude_code(paste=0)
    running, driver = await claude_launch(harness, place, LaunchRequest("one", "/work"))
    terminal = place.terminals_by_name["one"]
    composer = Composer()
    composer.install(monkeypatch)

    async with harness.open(running, place) as session:
        await driver.play(Takes("First."), AsksPermission("Bash", "{}", "c1", Usage("r1", "m")))
        await until(session, "waiting", "permission")
        initial = await take(session.events(), 2)
        assert await offer(session, "First.") is None
        assert await offer(session, "Second.") is None
        await driver.play(Returns("c1", "done"))
        await until(session, "working")
        with pytest.raises(InputUncertainError, match="did not confirm the Enter"):
            await offer(session, "First.")
        driver.step(Takes("Earlier input"))
        _, earlier = await take(session.events(initial[-1].id), 2)
        assert earlier.text == "Earlier input"
        assert len(composer.writes) == 2
        assert composer.draft == "First."
        assert composer.submitted == []
        assert await offer(session, "Second.") is None
        composer.submit_manually(FakeAttachment(terminal))
        driver.step(Takes("First."))
        await take(session.events(earlier.id), 1)
        assert await offer(session, "Second.") is not None
        assert composer.submitted == ["First.", "Second."]


@pytest.mark.parametrize("split", [False, True], ids=["unread", "partial"])
@pytest.mark.parametrize("kind", ["user", "enqueue"])
async def test_a_transcript_entry_written_before_the_attempt_cannot_release_the_queue(
    monkeypatch: pytest.MonkeyPatch, kind: str, *, split: bool
) -> None:
    place, harness = FakePlace(), claude_code(paste=0)
    running, driver = await claude_launch(harness, place, LaunchRequest("one", "/work"))
    composer = Composer()
    composer.install(monkeypatch)
    stored, release = delay_follow(
        place, monkeypatch, driver.transcript, lambda line: b'"content": "First."' in line
    )
    async with harness.open(running, place) as session:
        assert isinstance(session, InputEventsSession)
        events = session.events_with_input()
        await driver.play(Takes("Initial"), AsksPermission("Bash", "{}", "c1", Usage("r1", "m")))
        await until(session, "waiting", "permission")
        await take(events, 2)
        assert await offer(session, "First.") is None
        assert await offer(session, "Second.") is None
        before = len(place.files[driver.transcript].data)
        if kind == "enqueue":
            driver.entry("queue-operation", operation="enqueue", content="First.")
        else:
            driver.entry("user", message={"role": "user", "content": "First."})
        complete = place.files[driver.transcript].data
        cut = before + 1
        if split:
            place.write_file(driver.transcript, complete[:cut])
        else:
            with anyio.fail_after(2):
                await stored.wait()
        driver.hook("PreToolUse", tool_name="Bash")
        await until(session, "working")
        with pytest.raises(InputUncertainError, match="did not confirm the Enter"):
            await offer(session, "First.")
        release.set()
        if split:
            place.append_file(driver.transcript, complete[cut:])
        [old] = await take(events, 1)
        assert old.text == "First."
        assert composer.submitted == []
        assert composer.draft == "First."
        assert await offer(session, "Second.") is None
        composer.submit_manually(FakeAttachment(place.terminals_by_name["one"]))
        driver.step(Takes("First."))
        await take(events, 1)
        assert await offer(session, "Second.") is not None
        assert composer.submitted == ["First.", "Second."]


async def test_a_rollout_entry_written_before_the_attempt_cannot_release_the_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, harness = CodexPlace(), codex(paste=0)
    running, driver = await codex_launch(harness, place, LaunchRequest("one", "/work"))
    driver.terminal.screen[:] = APPROVAL.encode()
    await driver.play(Takes("Initial"))
    composer = Composer(like_codex=True)
    composer.install(monkeypatch)
    stored, release = delay_follow(
        place,
        monkeypatch,
        driver.path,
        lambda line: b'"type": "item_completed"' in line and b'"text": "First."' in line,
    )
    async with harness.open(running, place) as session:
        await until(session, "waiting", "permission")
        previous = await take(session.events(), 1)
        assert await offer(session, "First.") is None
        assert await offer(session, "Second.") is None
        await driver.play(Takes("First."))
        with anyio.fail_after(2):
            await stored.wait()
        driver.terminal.screen[:] = BOX.encode()
        with pytest.raises(InputUncertainError, match="did not confirm the Enter"):
            await offer(session, "First.")
        release.set()
        [old] = await take(session.events(previous[0].id), 1)
        assert old.text == "First."
        assert composer.submitted == []
        assert composer.draft == "First."
        assert await offer(session, "Second.") is None
        composer.submit_manually(FakeAttachment(driver.terminal))
        await driver.play(Takes("First."))
        await take(session.events(old.id), 1)
        assert await offer(session, "Second.") is not None
        assert composer.submitted == ["First.", "Second."]


def delay_follow(
    place: FakePlace, monkeypatch: pytest.MonkeyPatch, source: str, matches: Callable[[bytes], bool]
) -> tuple[anyio.Event, anyio.Event]:
    stored, release = anyio.Event(), anyio.Event()
    follow = place.follow_lines

    async def delayed(path: str, *, from_start: bool = False) -> AsyncGenerator[FileLine]:
        async with aclosing(follow(path, from_start=from_start)) as lines:
            async for line in lines:
                if path == source and matches(line.data):
                    stored.set()
                    await release.wait()
                yield line

    monkeypatch.setattr(place, "follow_lines", delayed)
    return stored, release


async def test_an_unavailable_boundary_holds_the_message_before_any_keys_are_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, harness = FakePlace(), claude_code(paste=0)
    running, driver = await claude_launch(harness, place, LaunchRequest("one", "/work"))
    ready = anyio.Event()
    run = place.run

    async def unavailable(
        argv: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if FILE_BOUNDARY in argv and not ready.is_set():
            return CommandResult(None, b"", b"", timed_out=True)
        return await run(argv, time_limit, folder)

    monkeypatch.setattr(place, "run", unavailable)
    async with harness.open(running, place) as session:
        assert await offer(session, "First.") is None
        assert await driver.received() == []
        ready.set()
        assert await offer(session, "First.") == "delivered"
        assert await driver.received() == ["First."]
