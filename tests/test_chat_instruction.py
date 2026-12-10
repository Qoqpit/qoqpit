"""A message sent with an instruction for the agent alone, as the conversation mode sends it:
the agent gets both, the conversation shows the person's words exactly, live, after a
restart and when the same words come from the terminal; and the voice's settings."""

import json
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS, RpcError
from qoqpit.kernel.chat_records import PERSON
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.voice import BRIEF as VOICE_BRIEF
from qoqpit.testing.fake_harness import Ends, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import changes, chat, send, subscribed, texts, usage
from tests.messages import key, message, place
from tests.sessions import create, refusal, running

pytestmark = pytest.mark.anyio

BRIEF = "[Answer briefly.]"
SAID = "Co się zmieniło w testach?"
GIVEN = f"{SAID}\n\n{BRIEF}"


async def test_the_agent_gets_the_instruction_and_the_chat_shows_only_the_words() -> None:
    harness = FakeHarness(answer=lambda _: [Says("Two tests.", usage("r1")), Finishes()])
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)

        sent = await send(kernel, session["id"], SAID, instruction=BRIEF)
        page = await chat(kernel, session["id"])
        plain = await send(kernel, session["id"], "And now?")

    assert harness.session(session["id"]).received == [GIVEN, "And now?"]
    assert sent["event"]["text"] == SAID
    assert sent["delivery"] == "delivered"
    assert texts(page["events"]) == [SAID, "Two tests."]
    assert page["events"][0]["sender"]["kind"] == "person"
    assert page["waiting"] == []
    assert plain["event"]["text"] == "And now?"


async def test_a_normalized_turn_keeps_the_message_and_hides_its_multiline_instruction() -> None:
    harness = FakeHarness()
    text = "First line\r\n  Second line"
    instruction = "[Read this.\r\nThen answer.]"
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        connection = subscribed(kernel)
        sent = await send(kernel, session["id"], text, instruction=instruction)
        harness.session(session["id"]).play(
            Takes("First line\r\n  Second line\n\n[Read this.\nThen answer.]")
        )
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    assert harness.session(session["id"]).received == [f"{text}\n\n{instruction}"]
    assert page["waiting"] == []
    (event,) = page["events"]
    assert (event["text"], event["sender"]["kind"]) == (text, "person")
    _, confirmed = changes(connection)
    assert confirmed["replaces"] == sent["event"]["id"]


async def test_a_waiting_message_keeps_its_words_and_binding_after_a_restart(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()
        sent = await send(kernel, session["id"], SAID, instruction=BRIEF)

    async with running(tmp_path, harness, FakePlace()) as kernel:
        waiting = (await chat(kernel, session["id"]))["waiting"]
        agent.play(Finishes(), Takes(GIVEN), Says("Two tests.", usage("r1")))
        await anyio.wait_all_tasks_blocked()
        live = await chat(kernel, session["id"])

    async with running(tmp_path, harness, FakePlace()) as kernel:
        again = await chat(kernel, session["id"])

    assert texts(waiting) == [SAID]
    assert texts(live["events"]) == ["Start.", SAID, "Two tests."]
    assert live["waiting"] == []
    assert again == live
    kept = json.loads((tmp_path / "chats" / f"{session['id']}.json").read_text())
    assert kept["instructions"] == {live["events"][1]["id"]: BRIEF}
    assert sent["event"]["id"] not in kept["instructions"]


async def test_the_same_words_typed_in_the_terminal_are_not_taken_for_the_spoken_ones() -> None:
    harness = FakeHarness()
    async with running(None, harness, FakePlace()) as kernel:
        session = await create(kernel)
        agent = harness.session(session["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()

        await send(kernel, session["id"], SAID, instruction=BRIEF)
        agent.play(Finishes(), Takes(SAID), Takes(GIVEN), Takes(SAID))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, session["id"])

    shown = [(e["text"], e["uncertain"]) for e in page["events"][1:]]
    assert shown == [(SAID, False), (SAID, False), (SAID, False)]
    assert page["waiting"] == []


async def test_a_refused_message_leaves_no_instruction_behind(tmp_path: Path) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Ends())
        live = kernel.sessions.live[session["id"]]
        with pytest.raises(RpcError) as raised:
            await kernel.sessions.chats.send(
                session["id"], live.session, Outgoing(SAID, BRIEF), PERSON
            )
        page = await chat(kernel, session["id"])

    assert raised.value.data["reason"].startswith("the agent took no message")
    assert page["waiting"] == []
    kept = json.loads((tmp_path / "chats" / f"{session['id']}.json").read_text())
    assert kept["instructions"] == {}


async def test_an_empty_instruction_is_refused() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        session = await create(kernel)
        refused = await refusal(
            kernel, "kernel.sessions.send", {"id": session["id"], "text": SAID, "instruction": " "}
        )

    assert refused.code == INVALID_PARAMS


async def test_the_voice_settings_are_declared_shared_and_for_the_device() -> None:
    kernel = Kernel()
    listed = (await kernel.call("kernel.settings.list", {"device": "phone"}))["settings"]
    lengths = await kernel.call("kernel.answerLengths.list")
    voice = {s["key"]: s for s in listed if s["key"].startswith("kernel.voice")}

    assert {key: (s["scope"], s["listed"]) for key, s in voice.items()} == {
        "kernel.voice": ("shared", False),
        "kernel.voiceRate": ("shared", False),
        "kernel.voiceListening": ("device", False),
        "kernel.voiceMode": ("shared", False),
        "kernel.voicePause": ("shared", False),
        "kernel.voiceTones": ("shared", False),
        "kernel.voiceProgress": ("shared", False),
        "kernel.voiceProgressEvery": ("shared", False),
        "kernel.voiceSpeaker": ("shared", False),
        "kernel.voiceWriter": ("shared", False),
        "kernel.voiceSide": ("shared", False),
        "kernel.voicePicks": ("shared", False),
        "kernel.voiceBrowserPicks": ("device", False),
        "kernel.voices": ("device", False),
        "kernel.voiceListener": ("device", False),
    }
    assert (voice["kernel.voiceSpeaker"]["value"], voice["kernel.voiceWriter"]["value"]) == (
        "browser",
        "browser",
    )
    assert voice["kernel.voiceSide"]["choices"] == ["woman", "man"]
    assert voice["kernel.voiceSide"]["choiceLabels"] == ["Woman's voice", "Man's voice"]
    assert (voice["kernel.voicePicks"]["value"], voice["kernel.voiceBrowserPicks"]["value"]) == (
        "{}",
        "{}",
    )
    assert voice["kernel.voice"]["value"] is True
    assert voice["kernel.voiceListening"]["value"] == ""
    assert lengths["spoken"] == VOICE_BRIEF
    assert (voice["kernel.voiceMode"]["value"], voice["kernel.voicePause"]["value"]) == (
        "auto",
        2.0,
    )
    assert voice["kernel.voiceMode"]["choices"] == ["manual", "auto"]
    assert voice["kernel.voiceProgress"]["value"] is True
    assert voice["kernel.voiceProgressEvery"]["value"] == 45


async def test_brief_spoken_answers_and_reading_new_answers_are_no_longer_kept(
    tmp_path: Path,
) -> None:
    kept = {
        "shared": {"kernel.voiceBriefAnswers": False, "kernel.voiceReadNew": True},
        "devices": {"phone": {"kernel.voiceReadNew": True, "kernel.voiceListening": "pl-PL"}},
    }
    (tmp_path / "settings.json").write_text(json.dumps(kept))
    kernel = Kernel(tmp_path)
    listed = (await kernel.call("kernel.settings.list", {"device": "phone"}))["settings"]
    await kernel.call("kernel.settings.set", {"key": "kernel.voiceRate", "value": 1.25})

    assert not {"kernel.voiceBriefAnswers", "kernel.voiceReadNew"} & {s["key"] for s in listed}
    assert json.loads((tmp_path / "settings.json").read_text()) == {
        "shared": {"kernel.voiceRate": 1.25},
        "devices": {"phone": {"kernel.voiceListening": "pl-PL"}},
    }


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("kernel.voiceListening", "Polish please", "A language tag"),
        ("kernel.voices", "[]", "An object"),
        ("kernel.voices", "{not json", "An object"),
        ("kernel.voiceSpeaker", "Eleven Labs", "A voice engine's id"),
        ("kernel.voiceWriter", "", "A voice engine's id"),
        ("kernel.voices", '{"pl": 3}', "An object"),
        ("kernel.voicePicks", '{"local": {"girl": {"pl": "dorota"}}}', "An object of each"),
        ("kernel.voicePicks", '{"local": {"woman": {"pl": 3}}}', "An object of each"),
        ("kernel.voiceBrowserPicks", '{"browser": []}', "An object of each"),
        ("kernel.voiceSide", "child", "Input should be one of"),
        ("kernel.voiceRate", 3.0, "one of 0.8"),
        ("kernel.voiceRate", 1.3, "one of 0.8"),
        ("kernel.voiceMode", "push", "Input should be one of"),
        ("kernel.voicePause", 2.5, "Input should be one of"),
        ("kernel.voiceProgressEvery", 15, "Input should be one of"),
    ],
)
async def test_a_voice_setting_that_does_not_fit_is_refused(
    key: str, value: object, reason: str
) -> None:
    kernel = Kernel()
    refused = await refusal(
        kernel, "kernel.settings.set", {"key": key, "value": value, "device": "phone"}
    )

    assert reason in refused.data["reason"]


async def test_browser_voices_stay_on_the_device_and_the_others_hold_everywhere() -> None:
    kernel = Kernel()
    browser = '{"browser": {"woman": {"pl": "Zosia"}}}'
    local = '{"local": {"woman": {"pl": "dorota"}, "man": {"pl": "jerzy"}}}'
    for key, value in (
        ("kernel.voiceBrowserPicks", browser),
        ("kernel.voicePicks", local),
        ("kernel.voiceListening", "pl-PL"),
        ("kernel.voiceSide", "woman"),
    ):
        await kernel.call("kernel.settings.set", {"key": key, "value": value, "device": "phone"})
    phone = (await kernel.call("kernel.settings.list", {"device": "phone"}))["settings"]
    laptop = (await kernel.call("kernel.settings.list", {"device": "laptop"}))["settings"]

    def value(settings: list[dict[str, object]], key: str) -> object:
        return next(s["value"] for s in settings if s["key"] == key)

    assert value(phone, "kernel.voiceBrowserPicks") == browser
    assert value(phone, "kernel.voiceListening") == "pl-PL"
    assert value(laptop, "kernel.voiceBrowserPicks") == "{}"
    assert value(laptop, "kernel.voicePicks") == local
    assert value(laptop, "kernel.voiceSide") == "woman"


async def test_a_spoken_message_and_an_agent_message_each_appear_once_from_their_sender() -> None:
    harness, local = FakeHarness(), place()
    async with running(None, harness, local) as kernel:
        planner = await create(kernel, place="local", name="Planner")
        worker = await create(kernel, place="local", name="Worker")
        agent = harness.session(worker["id"])
        agent.play(Takes("Start."))
        await anyio.wait_all_tasks_blocked()

        await send(kernel, worker["id"], SAID, instruction=BRIEF)
        planned = key(local, planner["id"])
        await message(kernel, "send", key=planned, to=worker["id"], text="Run the tests.")
        given = list(agent.received)
        agent.play(Finishes(), *(Takes(text) for text in given))
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, worker["id"])

    assert given[0] == GIVEN
    start, spoken, relayed = page["events"]
    assert (start["text"], start["sender"]["kind"]) == ("Start.", "person")
    assert (spoken["text"], spoken["sender"]["kind"], spoken["uncertain"]) == (
        SAID,
        "person",
        False,
    )
    assert relayed["sender"] == {"kind": "session", "session": planner["id"]}
    assert relayed["text"].endswith("\nRun the tests.")
    assert page["waiting"] == []
