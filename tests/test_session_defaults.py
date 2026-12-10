"""A new session's reasoning effort, permission mode and auto-compact size: named when it is
created, or else each harness's own defaults in Settings, given through the harness's start
options for that session only, kept in its record for a resume, a permission mode kept as
none resumed in the default, and refused where the harness or the model does not take
them."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.testing.fake_harness import STARTING, Ends, FakeHarness
from qoqpit.testing.model_sources import FakeModelSource
from qoqpit.testing.start_choices import holds
from tests.sessions import create, refusal
from tests.test_model_sources import running, set_setting
from tests.test_session_changes import changing

pytestmark = pytest.mark.anyio
CHOSEN = ["--effort", "medium", "--permission-mode", "auto", "--compact", "200k"]


def starting() -> FakeHarness:
    return changing(STARTING)


async def defaults(kernel: Kernel, **values: Any) -> dict[str, Any]:
    kept: dict[str, Any] = await kernel.call(
        "kernel.sessionDefaults.set", {"harness": "fake"} | values
    )
    return kept


async def test_a_session_starts_with_its_choices_shows_them_at_once_and_resumes_with_them(
    tmp_path: Path,
) -> None:
    harness = starting()
    async with running(tmp_path, harness) as kernel:
        made = await create(
            kernel, model="fake-large", effort="medium", permissionMode="auto", compact="200k"
        )
        first = list(harness.launches[made["id"]].command)
        harness.session(made["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(tmp_path, harness) as kernel:
        await defaults(kernel, effort="high", permissionMode="ask")
        resumed = await kernel.call("kernel.sessions.resume", {"id": made["id"]})

    assert (made["effort"], made["permissionMode"], made["compact"]) == ("medium", "auto", "200k")
    assert first[-8:] == ["--model", "fake-large", *CHOSEN]
    assert harness.launches[made["id"]].command[-9:] == [
        "--resume",
        "--model",
        "fake-large",
        *CHOSEN,
    ]
    assert (resumed["effort"], resumed["permissionMode"]) == ("medium", "auto")


async def test_a_choice_the_harness_or_its_model_does_not_take_is_refused() -> None:
    async with running(None, starting()) as kernel:
        unknown = await refusal(kernel, "kernel.sessions.create", where(effort="max"))
        small = await refusal(
            kernel, "kernel.sessions.create", where(model="fake-small", effort="medium")
        )
        mode = await refusal(kernel, "kernel.sessions.create", where(permissionMode="yolo"))
    async with running(None, FakeHarness()) as kernel:
        plain = await refusal(kernel, "kernel.sessions.create", where(effort="low"))
        size = await refusal(kernel, "kernel.sessions.create", where(compact="200k"))

    assert {error.code for error in (unknown, small, mode, plain, size)} == {INVALID_PARAMS}
    assert (unknown.message, unknown.data) == (
        "The harness offers no such effort",
        {"effort": "max"},
    )
    assert small.data == {"effort": "medium"}
    assert mode.data == {"permission mode": "yolo"}
    assert size.message == "The harness offers no such auto-compact size"


async def test_each_harness_s_defaults_start_its_new_sessions_where_they_are_taken() -> None:
    harness = starting()
    async with running(None, harness) as kernel:
        kept = await defaults(
            kernel, model="fake-large", effort="medium", permissionMode="auto", compact="200k"
        )
        by_default = await create(kernel)
        small = await create(kernel, model="fake-small")
        own = await kernel.call("kernel.sessions.create", {**where(), "useDefaults": False})
        named = await create(kernel, effort="high", permissionMode="ask")

    assert kept == {
        "harness": "fake",
        "source": None,
        "model": "fake-large",
        "effort": "medium",
        "permissionMode": "auto",
        "compact": "200k",
    }
    assert by_default["model"] == "fake-large"
    assert harness.launches[by_default["id"]].command[-8:] == ["--model", "fake-large", *CHOSEN]
    assert (small["model"], small["effort"], small["permissionMode"]) == (
        "fake-small",
        None,
        "auto",
    )
    assert harness.launches[own["id"]].command[1:] == [
        "--conversation",
        f"conversation-{own['id']}",
    ]
    assert (named["effort"], named["permissionMode"], named["compact"]) == ("high", "ask", "200k")


async def test_a_harness_s_own_auto_compact_size_starts_a_session_nobody_names_one_for() -> None:
    assert STARTING.start is not None
    harness = changing(replace(STARTING, start=replace(STARTING.start, compact_default="200k")))
    async with running(None, harness) as kernel:
        start = (await kernel.call("kernel.harnesses.list"))["harnesses"]
        listed = ours(await kernel.call("kernel.sessionDefaults.list"))
        by_default = await create(kernel)
        own = await kernel.call("kernel.sessions.create", {**where(), "useDefaults": False})
        named = await create(kernel, compact="auto")
        low = await defaults(kernel, effort="low")
        kept = await defaults(kernel, effort="low", compact="auto")
        from_settings = await create(kernel)

    (fake,) = (h["capabilities"]["start"] for h in start if h["id"] == "fake")
    assert fake["compactDefault"] == "200k"
    assert (listed[0]["compact"], low["compact"]) == ("200k", "200k")
    assert harness.launches[by_default["id"]].command[-2:] == ["--compact", "200k"]
    assert by_default["compact"] == "200k"
    assert "--compact" not in harness.launches[own["id"]].command
    assert (named["compact"], from_settings["compact"], kept["compact"]) == ("auto",) * 3


async def test_the_shared_source_and_model_become_each_harness_s_own_without_asking() -> None:
    other = FakeHarness("other", "Other", capabilities=STARTING)
    async with running(None, starting(), FakeModelSource()) as kernel:
        kernel.contributions.add(HARNESSES, "test", other)
        await set_setting(kernel, "kernel.sessions.source", "fake-source")
        await set_setting(kernel, "kernel.sessions.model", "gateway-small")
        moved = ours(await kernel.call("kernel.sessionDefaults.list"))
        by_default = await create(kernel)
        await defaults(kernel, source="fake-source", model="gateway-small", effort="low")
        await set_setting(kernel, "kernel.sessions.model", "")
        kept = ours(await kernel.call("kernel.sessionDefaults.list"))
        still = await create(kernel)
        settings = await kernel.call("kernel.settings.list")

    assert [(entry["harness"], entry["model"]) for entry in moved] == [
        ("fake", "gateway-small"),
        ("other", "gateway-small"),
    ]
    assert (by_default["source"], by_default["model"]) == ("fake-source", "gateway-small")
    assert [(entry["harness"], entry["model"]) for entry in kept] == [
        ("fake", "gateway-small"),
        ("other", None),
    ]
    assert (still["source"], still["model"], still["effort"]) == (
        "fake-source",
        "gateway-small",
        "low",
    )
    shown = {
        s["key"]: s["listed"]
        for s in settings["settings"]
        if s["key"].startswith("kernel.sessions.")
    }
    assert not shown["kernel.sessions.source"]
    assert not shown["kernel.sessions.model"]
    assert not shown["kernel.sessions.defaults"]


async def test_defaults_the_harness_does_not_offer_are_refused_and_nothing_is_kept() -> None:
    async with running(None, starting(), FakeModelSource("elsewhere", harnesses=("x",))) as kernel:
        mode = await refusal(
            kernel, "kernel.sessionDefaults.set", {"harness": "fake", "permissionMode": "yolo"}
        )
        effort = await refusal(
            kernel, "kernel.sessionDefaults.set", {"harness": "fake", "effort": "max"}
        )
        source = await refusal(
            kernel, "kernel.sessionDefaults.set", {"harness": "fake", "source": "elsewhere"}
        )
        unknown = await refusal(kernel, "kernel.sessionDefaults.set", {"harness": "gone"})
        listed = ours(await kernel.call("kernel.sessionDefaults.list"))

    assert mode.data == {"permission mode": "yolo"}
    assert effort.data == {"effort": "max"}
    assert source.message == "The model source does not serve the harness"
    assert unknown.message == "Unknown harness"
    assert listed == [
        {
            "harness": "fake",
            "source": None,
            "model": None,
            "effort": None,
            "permissionMode": None,
            "compact": None,
        }
    ]


async def test_the_harness_list_names_what_a_session_can_start_with() -> None:
    async with running(None, starting()) as kernel:
        harnesses = (await kernel.call("kernel.harnesses.list"))["harnesses"]
    async with running(None, FakeHarness()) as kernel:
        plain = (await kernel.call("kernel.harnesses.list"))["harnesses"]
    (fake,) = (h for h in harnesses if h["id"] == "fake")
    (plain_fake,) = (h for h in plain if h["id"] == "fake")

    assert fake["capabilities"]["start"] == {
        "efforts": ["low", "medium", "high"],
        "permissionModes": [
            {"id": "ask", "name": "Ask", "note": "Asks before each change.", "unattended": False},
            {"id": "auto", "name": "Auto", "note": "Acts without asking.", "unattended": True},
        ],
        "compact": ["auto", "200k"],
        "permissionDefault": None,
        "compactDefault": None,
    }
    assert "start" not in plain_fake["capabilities"]


async def test_an_effort_or_size_changed_for_the_session_is_the_one_it_resumes_with(
    tmp_path: Path,
) -> None:
    harness = starting()
    async with running(tmp_path, harness) as kernel:
        id = (await create(kernel, model="fake-large", effort="low", compact="auto"))["id"]
        await kernel.call("kernel.sessions.send", {"id": id, "text": "Hi"})
        for kind, value in (("effort", "high"), ("compact", "200k")):
            await kernel.call("kernel.sessions.change", {"id": id, "kind": kind, "value": value})
        with anyio.fail_after(5):
            while (await kernel.call("kernel.sessions.changes", {"id": id}))["waiting"]:  # noqa: ASYNC110 - the API is polled
                await anyio.sleep(0.01)
        harness.session(id).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(tmp_path, harness) as kernel:
        await kernel.call("kernel.sessions.resume", {"id": id})

    assert harness.launches[id].command[-4:] == ["--effort", "high", "--compact", "200k"]


async def test_a_session_kept_with_no_permission_mode_resumes_in_the_default_and_keeps_it(
    tmp_path: Path,
) -> None:
    assert STARTING.start is not None
    harness = changing(replace(STARTING, start=replace(STARTING.start, permission_default="auto")))
    async with running(tmp_path, harness) as kernel:
        bare = {**where(), "useDefaults": False}
        first, second = [(await kernel.call("kernel.sessions.create", bare))["id"] for _ in "12"]
        started = [list(harness.launches[id].command) for id in (first, second)]
        for id in (first, second):
            harness.session(id).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(tmp_path, harness) as kernel:
        resumed = await kernel.call("kernel.sessions.resume", {"id": first})
        await defaults(kernel, permissionMode="ask")
        picked = await kernel.call("kernel.sessions.resume", {"id": second})
        commands = [list(harness.launches[id].command) for id in (first, second)]
        for id in (first, second):
            harness.session(id).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(tmp_path, harness) as kernel:
        kept = await kernel.call("kernel.sessions.get", {"id": first})

    assert not any("--permission-mode" in command for command in started)
    assert holds(commands[0], ["--permission-mode", "auto"])
    assert holds(commands[1], ["--permission-mode", "ask"])
    assert (resumed["permissionMode"], picked["permissionMode"]) == ("auto", "ask")
    assert kept["permissionMode"] == "auto"


def ours(listed: dict[str, Any]) -> list[dict[str, Any]]:
    """The defaults of the test's own harnesses, without the built-in ones."""
    return [entry for entry in listed["harnesses"] if entry["harness"] in {"fake", "other"}]


def where(**params: str) -> dict[str, str]:
    return {"harness": "fake", "place": "fake", "folder": "/work"} | params
