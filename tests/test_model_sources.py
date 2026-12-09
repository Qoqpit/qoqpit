import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Launch, LaunchRequest, Usage
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.places import PLACES, Place
from qoqpit.testing.fake_harness import Ends, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.model_sources import FakeModelSource
from qoqpit.testing.places import FakePlace
from tests.sessions import CHANGED, create, listed, received, refusal

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def running(
    data: Path | None, harness: FakeHarness, *sources: FakeModelSource
) -> AsyncIterator[Kernel]:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", FakePlace())
    for source in sources:
        kernel.contributions.add(MODEL_SOURCES, "test", source)
    kernel.usage.interval = 0.01
    async with kernel.running():
        yield kernel


async def test_without_configuration_a_session_uses_the_harness_s_own_login() -> None:
    harness = FakeHarness()
    async with running(None, harness) as kernel:
        session = await create(kernel)

    launch = harness.launches[session["id"]]
    assert (session["source"], session["model"], session["warning"]) == ("own", None, None)
    assert launch.command == ["fake-agent", "--conversation", f"conversation-{session['id']}"]
    # Every place gets the message folder now, and the stand-in its instructions.
    assert set(launch.environment) == {
        "FAKE_SESSION",
        "FAKE_COMMAND",
        FOLDER_VARIABLE,
        "FAKE_INSTRUCTIONS",
    }


async def test_the_sources_of_a_harness_are_listed_with_their_check() -> None:
    broken = FakeModelSource("broken", reason="nobody is signed in")
    other = FakeModelSource("other", harnesses=("another-harness",))
    async with running(None, FakeHarness(), FakeModelSource(), broken, other) as kernel:
        listed = await kernel.call("kernel.modelSources.list", {"harness": "fake", "place": "fake"})
        refused = await refusal(kernel, "kernel.sessions.create", fake_session(source="broken"))
        sessions = await kernel.call("kernel.sessions.list")

    assert [(s["id"], s["usable"], s["reason"]) for s in listed["sources"]] == [
        ("broken", False, "nobody is signed in"),
        ("fake-source", True, None),
        ("own", True, None),
    ]
    assert listed["sources"][1]["models"] == [{"id": "gateway-small", "name": "Gateway small"}]
    assert listed["default"] == "own"
    assert refused.code == REFUSED
    assert refused.data == {
        "reason": "Fake source cannot be used: nobody is signed in",
        "source": "broken",
    }
    assert sessions == {"sessions": []}


def fake_session(**params: str) -> dict[str, str]:
    return {"harness": "fake", "place": "fake", "folder": "/work"} | params


async def test_a_session_takes_only_a_source_that_serves_its_harness_and_its_models() -> None:
    other = FakeModelSource("other", harnesses=("another-harness",))
    async with running(None, FakeHarness(), FakeModelSource(), other) as kernel:
        create = "kernel.sessions.create"
        unknown = await refusal(kernel, create, fake_session(source="nowhere"))
        unserved = await refusal(kernel, create, fake_session(source="other"))
        no_model = await refusal(kernel, create, fake_session(source="fake-source", model="x"))
        no_list = await refusal(kernel, "kernel.modelSources.list", {"harness": "x", "place": "p"})

    assert (unknown.code, unknown.message) == (INVALID_PARAMS, "Unknown model source")
    assert unserved.message == "The model source does not serve the harness"
    assert no_model.data == {"model": "x", "source": "fake-source"}
    assert no_list.message == "Unknown harness"


async def test_a_new_session_takes_its_source_and_model_from_the_settings() -> None:
    other = FakeModelSource("other", harnesses=("another-harness",))
    harness = FakeHarness()
    async with running(None, harness, FakeModelSource(), other) as kernel:
        await set_setting(kernel, "kernel.sessions.source", "fake-source")
        await set_setting(kernel, "kernel.sessions.model", "gateway-small")
        by_default = await create(kernel)
        listed = await kernel.call("kernel.modelSources.list", {"harness": "fake", "place": "fake"})
        own = await create(kernel, source="own")
        await set_setting(kernel, "kernel.sessions.source", "other")
        unserved = await create(kernel)
        await set_setting(kernel, "kernel.sessions.source", "gone")
        gone = await refusal(kernel, "kernel.sessions.create", fake_session())
        listed_gone = await kernel.call(
            "kernel.modelSources.list", {"harness": "fake", "place": "fake"}
        )

    assert (by_default["source"], by_default["model"]) == ("fake-source", "gateway-small")
    assert listed["default"] == "fake-source"
    assert harness.launches[by_default["id"]].environment["FAKE_SOURCE_MODEL"] == "gateway-small"
    assert (own["source"], own["model"]) == ("own", None)
    assert (unserved["source"], unserved["model"]) == ("own", None)
    assert gone.data == {"reason": "the default model source gone is not available"}
    assert listed_gone["default"] == "gone"


async def set_setting(kernel: Kernel, key: str, value: str) -> None:
    await kernel.call("kernel.settings.set", {"key": key, "value": value})


async def test_a_resumed_session_uses_the_source_and_model_it_was_created_with(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, FakeModelSource()) as kernel:
        session = await create(kernel, source="fake-source", model="gateway-small")
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(tmp_path, harness, FakeModelSource()) as kernel:
        await set_setting(kernel, "kernel.sessions.source", "own")
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})

    launch = harness.launches[session["id"]]
    assert (resumed["source"], resumed["model"]) == ("fake-source", "gateway-small")
    assert launch.command[-3:] == ["--resume", "--model", "gateway-small"]
    assert "--fake-source" in launch.command
    assert launch.environment["FAKE_SOURCE_KEY"] == "fake-source-secret"


async def test_a_resume_is_refused_while_its_source_cannot_be_used(tmp_path: Path) -> None:
    harness, source = FakeHarness(), FakeModelSource()
    async with running(tmp_path, harness, source) as kernel:
        session = await create(kernel, source="fake-source")
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        source.reason = "the key expired"
        expired = await refusal(kernel, "kernel.sessions.resume", {"id": session["id"]})

    async with running(tmp_path, harness) as kernel:
        gone = await refusal(kernel, "kernel.sessions.resume", {"id": session["id"]})

    assert expired.data["reason"] == (
        "the agent did not start: Fake source cannot be used: the key expired"
    )
    assert gone.data["reason"] == (
        "the agent did not start: the model source fake-source is not available"
    )


async def reply(kernel: Kernel, harness: FakeHarness, id: str, usage: Usage) -> dict[str, Any]:
    """The session once the agent wrote a reply with `usage` and its usage was counted."""
    harness.session(id).play(Takes("Hi"), Says("Hi.", usage), Finishes())
    with anyio.fail_after(5):
        while True:
            got: dict[str, Any] = await kernel.call("kernel.sessions.get", {"id": id})
            if got["answered"] == usage.model:
                return got
            await anyio.sleep(0.01)


def answered(session: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    return session["model"], session["answered"], session["warning"]


async def published_warning(watcher: Connection) -> str:
    """The first warning the session's changes published, once one has."""
    with anyio.fail_after(5):
        while True:
            for event in received(watcher):
                if warning := event["payload"]["warning"]:
                    return str(warning)
            await anyio.sleep(0.01)


async def test_a_session_warns_while_its_newest_reply_is_from_another_model(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness) as kernel:
        watcher = Connection()
        kernel.events.subscribe(watcher, [CHANGED], None)
        session = await create(kernel, model="fake-small")
        id = session["id"]
        other = await reply(kernel, harness, id, Usage("r1", "fake-large"))
        warned = await published_warning(watcher)
    async with running(tmp_path, harness) as kernel:
        other_after = await listed(kernel)
        back = await reply(kernel, harness, id, Usage("r2", "fake-small"))
    async with running(tmp_path, harness) as kernel:
        back_after = await listed(kernel)

    warning = "fake-small was asked for, but the newest reply came from fake-large"
    assert answered(session) == ("fake-small", None, None)
    assert answered(other) == answered(other_after[0]) == ("fake-small", "fake-large", warning)
    assert warned == warning
    assert answered(back) == answered(back_after[0]) == ("fake-small", "fake-small", None)


async def test_a_session_on_the_harness_s_default_model_shows_it_without_a_warning(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness) as kernel:
        session = await create(kernel)
        first = await reply(kernel, harness, session["id"], Usage("r1", "fake-large"))
        second = await reply(kernel, harness, session["id"], Usage("r2", "fake-small"))
    async with running(tmp_path, harness) as kernel:
        after = await listed(kernel)

    assert answered(first) == (None, "fake-large", None)
    assert answered(second) == answered(after[0]) == (None, "fake-small", None)


async def test_a_source_s_files_are_written_for_the_launch_and_removed_at_its_end() -> None:
    harness, place = FakeHarness(), FakePlace()
    source = FakeModelSource(files={"ca.pem": b"synthetic"}, options=("--ca", "{files}/ca.pem"))
    kernel = Kernel()
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", place)
    kernel.contributions.add(MODEL_SOURCES, "test", source)
    async with kernel.running():
        session = await create(kernel, source="fake-source")
        path = f"{FakePlace.LAUNCHES}/{session['id']}-source/ca.pem"
        written = await place.read_file(path)
        await kernel.call("kernel.sessions.end", {"id": session["id"]})

    assert written == b"synthetic"
    assert harness.launches[session["id"]].command[1:3] == ["--ca", path]
    assert path not in place.files


class Refusing(FakeHarness):
    async def launch(self, request: LaunchRequest, place: Place) -> Launch:  # noqa: ARG002 - it never gets as far as the place
        source = request.source
        secrets = "" if source is None else ", ".join(source.secrets.values())
        raise ValueError(f"the key {secrets} was turned down")


async def test_a_failed_start_does_not_show_the_source_s_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    async with running(None, Refusing(), FakeModelSource()) as kernel:
        refused = await refusal(
            kernel, "kernel.sessions.create", fake_session(source="fake-source")
        )

    assert refused.data == {"reason": "the agent did not start: the key *** was turned down"}
    assert "fake-source-secret" not in caplog.text
