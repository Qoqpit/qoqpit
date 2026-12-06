"""Claude Code's transcript provenance as seen through the conversation API."""

from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Launch, Running
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import Takes
from qoqpit.testing.places import CLEAR, FakeAttachment, FakePlace
from tests.chats import chat, send, texts, usage
from tests.claude_code import ClaudeDriver, claude_code
from tests.sessions import create

pytestmark = pytest.mark.anyio
PENDING = "Continue the review."


def show_empty_composer(monkeypatch: pytest.MonkeyPatch) -> None:
    border = "─" * 24
    composer = f"{border}\r\n\u276f\r\n{border}\r\n".encode()
    read = FakeAttachment.read

    async def read_composer(attachment: FakeAttachment) -> bytes:
        screen = await read(attachment)
        return screen + composer if screen == CLEAR else screen

    monkeypatch.setattr(FakeAttachment, "read", read_composer)


def driver_for(place: FakePlace, session: dict[str, Any]) -> ClaudeDriver:
    id = session["id"]
    launch = Launch(
        ["claude", "--settings", f"{place.LAUNCHES}/{id}/settings.json"],
        session["folder"],
        conversation=session["conversation"],
    )
    return ClaudeDriver(place, Running(id, launch, session["terminal"]))


def foreign_turns(driver: ClaudeDriver) -> None:
    prompt = {"role": "user", "content": PENDING}
    driver.entry("user", message=prompt, isCompactSummary=True, isMeta=True)
    driver.entry("user", message=prompt, turnOrigin="scheduled")
    driver.entry("user", message=prompt, turnOrigin="task_notification", isMeta=True)
    driver.entry("user", message=prompt, turnOrigin="peer")
    driver.entry("user", message=prompt, origin={"kind": "system"})
    queued = {"type": "queued_command", "commandMode": "prompt", "prompt": PENDING}
    driver.entry("attachment", attachment=queued | {"origin": {"kind": "peer"}})
    driver.entry("attachment", attachment=queued)
    driver.entry(
        "attachment", attachment=queued | {"origin": {"kind": "human"}, "commandMode": "bash"}
    )
    driver.entry(
        "user", message={"role": "user", "content": "<task-notification>Done</task-notification>"}
    )


def taken_prompt(driver: ClaudeDriver) -> None:
    driver.entry(
        "attachment",
        attachment={
            "type": "queued_command",
            "commandMode": "prompt",
            "origin": {"kind": "human"},
            "prompt": f'<agent-message from="build">Noise</agent-message>{PENDING}',
        },
    )


def typed_prompt(driver: ClaudeDriver) -> None:
    content = [
        {"type": "text", "text": "Line one.<command-name>/compact</command-name>"},
        {"type": "text", "text": '<system-reminder kind="info">Injected text\n</system-reminder>'},
        {
            "type": "text",
            "text": "<cross-session-message>Injected text</cross-session-message>Line two.",
        },
    ]
    driver.entry("user", message={"role": "user", "content": content}, turnOrigin="human")


async def through(kernel: Kernel, id: str, marker: str) -> dict[str, Any]:
    with anyio.fail_after(2):
        page = await chat(kernel, id)
        while marker not in texts(page["events"]):
            await anyio.sleep(0.01)
            page = await chat(kernel, id)
    return page


async def test_only_the_person_s_turn_can_take_a_waiting_claude_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("qoqpit.kernel.core.BUILT_IN", tmp_path / "built-ins")
    show_empty_composer(monkeypatch)
    place, kernel = FakePlace(), Kernel()
    kernel.contributions.add(HARNESSES, "test", claude_code())
    kernel.contributions.add(PLACES, "test", place)
    async with kernel.running():
        session = await create(kernel, harness="claude-code")
        driver = driver_for(place, session)
        await driver.play(Takes("Start the review."))
        await through(kernel, session["id"], "Start the review.")
        sent = await send(kernel, session["id"], PENDING)
        assert sent["delivery"] == "queued"
        assert driver.typed() == f"{PENDING}\r\n".encode()
        await driver.play()
        assert driver.queued == [PENDING]

        foreign_turns(driver)
        driver.reply(usage("before"), {"type": "text", "text": "Still working."})
        before = await through(kernel, session["id"], "Still working.")
        assert before["waiting"] == [sent["event"]]
        assert [(row["kind"], row["sender"]["kind"], row["text"]) for row in before["events"]] == [
            ("message", "person", "Start the review."),
            ("notice", "kernel", "Claude Code compacted the conversation."),
            ("notice", "kernel", "Scheduled prompt."),
            ("notice", "kernel", "Background task notification."),
            ("notice", "kernel", "Message from another session."),
            ("notice", "kernel", "Claude Code started a turn."),
            ("notice", "kernel", "Message from another session."),
            ("notice", "kernel", "Claude Code queued an input."),
            ("message", "agent", "Still working."),
        ]

        taken_prompt(driver)
        driver.reply(usage("after"), {"type": "text", "text": "Working on your message."})
        after = await through(kernel, session["id"], "Working on your message.")
        assert after["waiting"] == []
        taken = after["events"][-2]
        assert (taken["kind"], taken["sender"]["kind"], taken["text"]) == (
            "message",
            "person",
            PENDING,
        )
        assert taken["uncertain"] is False

        typed_prompt(driver)
        driver.reply(usage("typed"), {"type": "text", "text": "Received both lines."})
        completed = await through(kernel, session["id"], "Received both lines.")
        typed = completed["events"][-2]
        assert (typed["sender"]["kind"], typed["text"]) == ("person", "Line one.\nLine two.")
