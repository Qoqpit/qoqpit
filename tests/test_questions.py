"""Answering an agent's question from the chat through the public API: the question in
the session's record, the answer sent once, the chat's notice of who answered it, the
refusal of a question that changed, and a message kept while a question waits."""

from collections.abc import AsyncIterator, Callable
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Running
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.question_methods import ANSWERED, CHANGED
from qoqpit.kernel.questions import UNSENT, AnsweringSession, WordsUnsentError
from qoqpit.plugin_api import moves
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.chats import chat, send
from tests.claude_code import claude_screen, recorded
from tests.sessions import IN_A_TERMINAL, create, refusal, running
from tests.test_claude_code_questions import SCREENS, ClaudeQuestions

pytestmark = pytest.mark.anyio
Shows = Callable[[dict[str, Any] | None], bool]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def asking() -> AsyncIterator[tuple[Kernel, str, ClaudeQuestions]]:
    kernel, place = Kernel(), FakePlace()
    kernel.contributions.add(PLACES, "test", place)
    async with kernel.running():
        session = await kernel.call(
            "kernel.sessions.create",
            {"harness": "claude-code", "place": place.id, "folder": "/work"},
        )
        record = kernel.sessions.record(session["id"])
        assert record.launch is not None
        running = Running(record.id, record.launch.launch(), record.terminal)
        yield kernel, record.id, ClaudeQuestions(place, running)


async def shown(kernel: Kernel, id: str, shows: Shows = bool) -> dict[str, Any]:
    with anyio.fail_after(10):
        while True:
            info: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
            if shows(info.get("question")):
                return info
            await anyio.sleep(0.05)


async def notices(kernel: Kernel, id: str, count: int) -> list[str]:
    with anyio.fail_after(10):
        while True:
            events = (await chat(kernel, id))["events"]
            said = [event["text"] for event in events if event["kind"] == "notice"]
            if len(said) >= count:
                return said
            await anyio.sleep(0.05)


async def test_a_permission_answered_from_the_chat_is_sent_once_and_said_in_the_chat(
    asking: tuple[Kernel, str, ClaudeQuestions],
) -> None:
    kernel, id, driver = asking
    await driver.ask("permission")
    info = await shown(kernel, id)
    question = info["question"]
    assert (info["state"], info["waitingFor"]) == ("waiting", "permission")
    assert (question["asks"], question["title"], question["action"]) == (
        "permission",
        "Bash command",
        "mkdir probe-dir",
    )
    assert [choice["wider"] for choice in question["choices"]] == [False, True, True, False]

    answer = {"id": id, "question": question["id"], "choice": 3}
    assert await kernel.call("kernel.sessions.answer", answer) == {"answer": "No"}
    again = await refusal(kernel, "kernel.sessions.answer", answer)

    assert again.data["reason"] == ANSWERED
    assert driver.typed() == b"4"
    await shown(kernel, id, lambda question: question is None)
    await driver.answer_in_terminal()
    assert await notices(kernel, id, 1) == [
        "Answered from the chat with “No”. Bash command: mkdir probe-dir"
    ]
    await anyio.sleep(0.3)
    assert len(await notices(kernel, id, 1)) == 1


async def test_a_question_answered_in_the_terminal_is_said_in_the_chat(
    asking: tuple[Kernel, str, ClaudeQuestions],
) -> None:
    kernel, id, driver = asking
    await driver.ask("question")
    question = (await shown(kernel, id))["question"]
    await driver.answer_in_terminal()

    assert await notices(kernel, id, 1) == [
        "Answered or dismissed outside the chat. Ask · Create file"
    ]
    answer = {"id": id, "question": question["id"], "choice": 0}
    assert (await refusal(kernel, "kernel.sessions.answer", answer)).data["reason"] == CHANGED
    assert driver.typed() == b""


async def test_an_answer_to_a_question_that_changed_sends_nothing(
    asking: tuple[Kernel, str, ClaudeQuestions],
) -> None:
    kernel, id, driver = asking
    await driver.ask("question")
    question = (await shown(kernel, id))["question"]
    await driver.change()

    answer = {"id": id, "question": question["id"], "choice": 0}
    failure = await refusal(kernel, "kernel.sessions.answer", answer)

    assert failure.data["reason"] == CHANGED
    assert driver.typed() == b""
    now = await shown(kernel, id, lambda asked: asked is not None and asked["id"] != question["id"])
    assert now["question"]["title"] == "Bash command"


async def test_a_message_sent_while_a_question_waits_is_kept_and_typed_after_the_answer(
    asking: tuple[Kernel, str, ClaudeQuestions],
) -> None:
    kernel, id, driver = asking
    await driver.ask("permission")
    question = (await shown(kernel, id))["question"]

    sent = await send(kernel, id, "Also check the logs")
    await anyio.sleep(0.3)

    assert sent["delivery"] == "queued"
    assert driver.typed() == b""
    answer = {"id": id, "question": question["id"], "choice": 0}
    assert await kernel.call("kernel.sessions.answer", answer) == {"answer": "Yes"}
    answered = len(driver.terminal.screen)
    driver.terminal.capture = lambda keys: claude_screen(keys[answered:])
    driver.claude.hook("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})
    driver.claude.hook("Stop", last_assistant_message="Done.", stop_hook_active=False)
    with anyio.fail_after(10):
        while not driver.typed().endswith(b"\r\n"):  # noqa: ASYNC110 - the terminal is polled
            await anyio.sleep(0.05)
    typed = driver.typed()
    assert typed.startswith(b"1")
    assert b"Also check the logs" in typed


async def test_a_question_of_an_agent_whose_harness_does_not_answer_is_refused() -> None:
    harness, place = FakeHarness(capabilities=IN_A_TERMINAL), FakePlace()
    async with running(None, harness, place) as kernel:
        id = (await create(kernel))["id"]
        failure = await refusal(
            kernel, "kernel.sessions.answer", {"id": id, "question": "any", "choice": 0}
        )

    assert failure.data["reason"] == "This agent's questions are answered in its terminal."


async def test_quick_answers_are_on_until_the_person_turns_them_off() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        setting = await kernel.call("kernel.settings.get", {"key": "kernel.quickAnswers"})
        await kernel.call("kernel.settings.set", {"key": "kernel.quickAnswers", "value": False})
        off = await kernel.call("kernel.settings.get", {"key": "kernel.quickAnswers"})

    assert (setting["value"], off["value"]) == (True, False)


async def test_an_answer_that_could_not_reach_the_terminal_may_be_pressed_again(
    asking: tuple[Kernel, str, ClaudeQuestions], monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, id, driver = asking
    await driver.ask("permission")
    question = (await shown(kernel, id))["question"]
    session = kernel.sessions.live[id].session
    assert isinstance(session, AnsweringSession)
    reach = session.answer

    async def unreachable(*_answer: object) -> str:
        monkeypatch.setattr(session, "answer", reach)
        raise OSError("the terminal could not be reached")

    monkeypatch.setattr(session, "answer", unreachable)
    answer = {"id": id, "question": question["id"], "choice": 3}
    with pytest.raises(RpcError, match="Internal"):
        await kernel.call("kernel.sessions.answer", answer)
    assert driver.typed() == b""

    assert await kernel.call("kernel.sessions.answer", answer) == {"answer": "No"}
    assert driver.typed() == b"4"


async def test_words_left_unsent_in_the_terminal_are_never_typed_again_from_the_chat(
    asking: tuple[Kernel, str, ClaudeQuestions], monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, id, driver = asking
    await driver.ask("permission")
    question = (await shown(kernel, id))["question"]
    session = kernel.sessions.live[id].session
    presses: list[object] = []

    async def unsent(*answer: object) -> str:
        presses.append(answer)
        raise WordsUnsentError(UNSENT)

    monkeypatch.setattr(session, "answer", unsent)
    answer = {"id": id, "question": question["id"], "text": "Use the other file"}
    first = await refusal(kernel, "kernel.sessions.answer", answer)
    again = await refusal(kernel, "kernel.sessions.answer", {**answer, "text": None, "choice": 0})

    assert first.data["reason"] == again.data["reason"] == UNSENT
    assert len(presses) == 1


async def test_no_enter_sends_words_once_another_question_shows_after_them(
    asking: tuple[Kernel, str, ClaudeQuestions],
) -> None:
    kernel, id, driver = asking
    await driver.ask("question")
    question = (await shown(kernel, id))["question"]
    reach, words = moves(0, 2), b"Use the other file"
    other = recorded(SCREENS["permission"])
    driver.terminal.capture = lambda _keys: (
        other if driver.typed().endswith(reach + words) else driver.screen()
    )

    answer = {"id": id, "question": question["id"], "text": "Use the other file"}
    failure = await refusal(kernel, "kernel.sessions.answer", answer)
    again = await refusal(kernel, "kernel.sessions.answer", answer)

    assert question["typed"] is True
    assert failure.data["reason"] == again.data["reason"] == UNSENT
    assert driver.typed() == reach + words
