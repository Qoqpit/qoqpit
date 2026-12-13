"""A running session's model, effort and auto-compact size change for that session only, a
size the harness keeps past it said to be kept: at once while the agent is idle, else once it
is, in order with the person's messages; a reply written before a change does not undo it."""

from dataclasses import replace
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Capabilities, ChangeOutcome, Usage
from qoqpit.kernel.session_records import SessionRecord, now
from qoqpit.kernel.sessions import Sessions
from qoqpit.testing.fake_harness import CHANGING, Asks, FakeHarness, Finishes, Says, Takes
from tests.sessions import create, newest_reply, received, refusal
from tests.test_model_sources import running

pytestmark = pytest.mark.anyio
TOPIC = "kernel.sessions.changes.changed"


def changing(capabilities: Capabilities = CHANGING) -> FakeHarness:
    return FakeHarness(
        capabilities=capabilities,
        answer=lambda text: [Says(f"Echo: {text}", reply(text)), Finishes()],
    )


def reply(text: str) -> Usage:
    return Usage(f"r-{text}", "fake-small", effort="low")


async def change(kernel: Kernel, id: str, kind: str, value: str) -> dict[str, Any]:
    answer: dict[str, Any] = await kernel.call(
        "kernel.sessions.change", {"id": id, "kind": kind, "value": value}
    )
    return answer


async def notices(kernel: Kernel, id: str) -> list[str]:
    chat = await kernel.call("kernel.sessions.chat", {"id": id})
    return [event["text"] for event in chat["events"] if event["kind"] == "notice"]


def fake(listed: dict[str, Any]) -> dict[str, Any]:
    return next(dict(harness) for harness in listed["harnesses"] if harness["id"] == "fake")


async def until_done(kernel: Kernel, id: str) -> dict[str, Any]:
    with anyio.fail_after(5):
        while True:
            options = await kernel.call("kernel.sessions.changes", {"id": id})
            if not options["waiting"]:
                return dict(options)
            await anyio.sleep(0.05)


async def test_an_idle_session_changes_its_model_and_effort_and_keeps_no_default() -> None:
    harness = changing()
    async with running(None, harness) as kernel:
        watcher = Connection()
        kernel.events.subscribe(watcher, [TOPIC], None)
        id = (await create(kernel))["id"]
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        await newest_reply(kernel, id, ("fake-small", "low"))
        options = await kernel.call("kernel.sessions.changes", {"id": id})
        model = await change(kernel, id, "model", "fake-large")
        effort = await change(kernel, id, "effort", "medium")
        shown = await kernel.call("kernel.sessions.get", {"id": id})
        default = await kernel.call("kernel.settings.get", {"key": "kernel.sessions.model"})
        said = await notices(kernel, id)
        events = [event["payload"] for event in received(watcher)]

    assert options["kinds"] == ["model", "effort", "compact"]
    assert (options["model"], options["effort"]) == ("fake-small", "low")
    assert [m["efforts"] for m in options["models"]] == [["low", "high"], ["low", "medium", "high"]]
    assert [c["label"] for c in options["compact"]] == ["Auto", "200k"]
    assert (model["outcome"], effort["outcome"]) == ("applied", "applied")
    given = harness.session(id).changed
    assert [(c.kind, c.value) for c in given] == [("model", "fake-large"), ("effort", "medium")]
    assert given[0].effort == "low"
    assert given[1].model is not None
    assert given[1].model.id == "fake-large"
    assert [m.id for m in given[0].models] == ["fake-small", "fake-large"]
    assert (shown["model"], shown["answered"], shown["effort"]) == ("fake-large", None, "medium")
    assert shown["warning"] is None
    assert default["value"] == ""
    assert said == [
        "Model set to Fake large for this session.",
        "Reasoning effort set to Medium for this session.",
    ]
    assert events[-1]["last"]["outcome"] == "applied"


async def test_a_change_waits_while_the_agent_works_and_keeps_its_place_among_messages() -> None:
    harness = FakeHarness(capabilities=CHANGING)
    async with running(None, harness) as kernel:
        id = (await create(kernel, model="fake-small"))["id"]
        session = harness.session(id)
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Before"})
        session.play(Takes("Before"))
        with anyio.fail_after(5):
            while (await kernel.call("kernel.sessions.get", {"id": id}))["state"] != "working":  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.02)
        waiting = await change(kernel, id, "effort", "high")
        await kernel.call("kernel.sessions.send", {"id": id, "text": "After"})
        await anyio.sleep(0.3)
        held = (list(session.received), list(session.changed))
        session.play(Says("Done.", reply("Before")), Finishes())
        await until_done(kernel, id)
        with anyio.fail_after(5):
            while "After" not in session.received:  # noqa: ASYNC110 - poll the fake's record
                await anyio.sleep(0.02)

    assert waiting["outcome"] == "waiting"
    assert waiting["reason"] == "Waits until the agent is idle."
    assert [w["label"] for w in waiting["state"]["waiting"]] == ["High"]
    assert held == (["Before"], [])
    assert [(c.kind, c.value) for c in session.changed] == [("effort", "high")]
    assert session.received == ["Before", "After"]


async def test_a_reply_written_before_a_change_does_not_undo_it_but_a_newer_one_counts() -> None:
    harness = changing()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        before = now()
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        await newest_reply(kernel, id, ("fake-small", "low"))
        await change(kernel, id, "effort", "high")
        late = Usage("r-late", "fake-small", effort="low", at=before)
        harness.session(id).play(Takes("Late"), Says("Late.", late), Finishes())
        with anyio.fail_after(5):
            while "r-late" not in kernel.usage.replies.get(id, {}):  # noqa: ASYNC110 - poll the kernel's reading
                await anyio.sleep(0.02)
        await anyio.sleep(0.3)
        kept = await kernel.call("kernel.sessions.get", {"id": id})
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Next"})
        newer = await newest_reply(kernel, id, ("fake-small", "low"))

    assert (kept["answered"], kept["effort"]) == ("fake-small", "high")
    assert newer == ("fake-small", "low")


async def test_an_auto_compact_size_kept_past_the_session_is_said_to_be_kept() -> None:
    assert CHANGING.changes is not None
    changes = replace(CHANGING.changes, compact_kept=True)
    harness = changing(replace(CHANGING, changes=changes))
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        await newest_reply(kernel, id, ("fake-small", "low"))
        options = await kernel.call("kernel.sessions.changes", {"id": id})
        window = await change(kernel, id, "compact", "200k")
        effort = await change(kernel, id, "effort", "high")
        said = await notices(kernel, id)

    assert options["compactKept"] is True
    assert (window["outcome"], effort["outcome"]) == ("applied", "applied")
    assert said == [
        (
            "Auto-compact set to 200k. Fake keeps this size for Fake small on this computer "
            "and account, past this session."
        ),
        "Reasoning effort set to High for this session.",
    ]


async def test_a_waiting_change_can_be_withdrawn_and_is_never_made() -> None:
    harness = FakeHarness(capabilities=CHANGING)
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.play(Takes("Busy"))
        with anyio.fail_after(5):
            while (await kernel.call("kernel.sessions.get", {"id": id}))["state"] != "working":  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.02)
        await change(kernel, id, "model", "fake-large")
        newer = await change(kernel, id, "model", "fake-small")
        withdrawn = await kernel.call("kernel.sessions.withdrawChange", {"id": id, "kind": "model"})
        session.play(Finishes())
        await anyio.sleep(0.8)
        shown = await kernel.call("kernel.sessions.get", {"id": id})

    assert [w["value"] for w in newer["state"]["waiting"]] == ["fake-small"]
    assert withdrawn["waiting"] == []
    assert session.changed == []
    assert shown["model"] is None


async def test_a_made_change_is_kept_in_the_session_before_it_stops_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release = anyio.Event(), anyio.Event()
    update = Sessions.update

    async def held(sessions: Sessions, id: str, **fields: Any) -> SessionRecord:
        if "asked_effort" in fields:
            entered.set()
            await release.wait()
        return await update(sessions, id, **fields)

    monkeypatch.setattr(Sessions, "update", held)
    harness = changing()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        await newest_reply(kernel, id, ("fake-small", "low"))
        answers: list[dict[str, Any]] = []

        async def asked() -> None:
            answers.append(await change(kernel, id, "effort", "high"))

        async with anyio.create_task_group() as group:
            group.start_soon(asked)
            with anyio.fail_after(5):
                await entered.wait()
            meanwhile = await kernel.call("kernel.sessions.changes", {"id": id})
            shown = await kernel.call("kernel.sessions.get", {"id": id})
            withdrawing = await refusal(
                kernel, "kernel.sessions.withdrawChange", {"id": id, "kind": "effort"}
            )
            release.set()
        options = await until_done(kernel, id)
        kept = await kernel.call("kernel.sessions.get", {"id": id})

    assert [w["label"] for w in meanwhile["waiting"]] == ["High"]
    assert meanwhile["making"]["label"] == "High"
    assert meanwhile["last"] is None
    assert shown["effort"] == "low"
    assert (withdrawing.code, withdrawing.data["reason"]) == (
        REFUSED,
        "The change is being made in the agent now.",
    )
    assert answers[0]["outcome"] == "applied"
    assert (options["last"]["kind"], options["last"]["outcome"]) == ("effort", "applied")
    assert kept["effort"] == "high"


async def test_a_busy_harness_keeps_the_change_waiting_and_a_refusal_is_shown() -> None:
    harness = FakeHarness(capabilities=CHANGING)
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.outcomes = [
            ChangeOutcome("busy", "The message box holds text."),
            ChangeOutcome("refused", "The picker does not offer it."),
        ]
        busy = await change(kernel, id, "compact", "200k")
        done = await until_done(kernel, id)
        shown = await kernel.call("kernel.sessions.get", {"id": id})
        said = await notices(kernel, id)

    assert (busy["outcome"], busy["reason"]) == ("waiting", "The message box holds text.")
    assert done["last"]["outcome"] == "refused"
    assert done["last"]["reason"] == "The picker does not offer it."
    assert len(session.changed) == 2
    assert shown["model"] is None
    assert said == ["Auto-compact was not set to 200k: The picker does not offer it."]


async def test_what_is_not_offered_is_refused_and_a_harness_without_changes_shows_none() -> None:
    plain = FakeHarness()
    async with running(None, plain) as kernel:
        id = (await create(kernel))["id"]
        options = await kernel.call("kernel.sessions.changes", {"id": id})
        cannot = await refusal(
            kernel, "kernel.sessions.change", {"id": id, "kind": "model", "value": "fake-large"}
        )
        listed = await kernel.call("kernel.harnesses.list")
    harness = FakeHarness(capabilities=CHANGING)
    async with running(None, harness) as kernel:
        id = (await create(kernel, model="fake-small"))["id"]
        effort = await refusal(
            kernel, "kernel.sessions.change", {"id": id, "kind": "effort", "value": "medium"}
        )
        await kernel.call("kernel.sessions.end", {"id": id})
        ended = await refusal(
            kernel, "kernel.sessions.change", {"id": id, "kind": "effort", "value": "low"}
        )
        changing_list = await kernel.call("kernel.harnesses.list")

    assert (options["kinds"], options["reason"]) == (
        [],
        "The agent cannot change this while it runs.",
    )
    assert cannot.code == REFUSED
    assert "changes" not in fake(listed)["capabilities"]
    assert effort.code == INVALID_PARAMS
    assert effort.data == {"kind": "effort", "value": "medium", "offered": ["low", "high"]}
    assert ended.code == REFUSED
    assert fake(changing_list)["capabilities"]["changes"] == ["model", "effort", "compact"]


async def test_a_turn_that_ended_in_a_question_does_not_hold_a_change_or_later_messages() -> None:
    harness = changing()
    async with running(None, harness) as kernel:
        id = (await create(kernel))["id"]
        session = harness.session(id)
        session.play(Takes("Hi"), Asks("Shall I?", reply("Hi")), Finishes())
        with anyio.fail_after(5):
            while (await kernel.call("kernel.sessions.get", {"id": id}))["state"] != "waiting":  # noqa: ASYNC110 - poll the public API
                await anyio.sleep(0.02)
        changed = await change(kernel, id, "effort", "high")
        sent = await kernel.call("kernel.sessions.send", {"id": id, "text": "Yes"})

    assert changed["outcome"] == "applied"
    assert sent["delivery"] == "delivered"
