"""The models a harness reads on each computer and account, offered by its own login for a
new session: kept, read again when asked for and once old, a failure shown with its reason,
and in PRoot the isolated account's own."""

import json
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_models import AGE, RETRY
from qoqpit.kernel.harnesses import Model, ModelReader, Usage
from qoqpit.kernel.places import CommandResult
from qoqpit.kernel.session_isolation import HOME_MARKER
from qoqpit.testing.fake_harness import Ends, FakeHarness
from qoqpit.testing.places import FakePlace
from tests.sessions import IN_A_TERMINAL, create, refusal, running
from tests.test_model_sources import answered, reply

pytestmark = pytest.mark.anyio
LIST = "list-models"
HOST = json.dumps([["large-1m", "Large", "large"], ["small", "Small"]]).encode()
ISOLATED = json.dumps([["large", "Large"]]).encode()
UNREADABLE = "the stand-in's answer could not be read"


def rows(output: bytes) -> tuple[Model, ...]:
    try:
        return tuple(Model(*row) for row in json.loads(output))
    except (ValueError, TypeError):
        raise ValueError(UNREADABLE) from None


def reading() -> FakeHarness:
    reader = ModelReader((LIST,), rows)
    return FakeHarness(capabilities=replace(IN_A_TERMINAL, model_reader=reader))


class ModelsPlace(FakePlace):
    """A place where the harness's reader prints `answer`, or `isolated` in PRoot."""

    def __init__(self, answer: bytes = HOST, isolated: bytes = ISOLATED, **how: Any) -> None:
        super().__init__()
        self.answer, self.isolated = answer, isolated
        self.proot, self.exit_code = how.get("proot", True), how.get("exit_code", 0)
        self.stderr, self.hangs = how.get("stderr", b""), how.get("hangs", False)
        self.wait = how.get("wait", 0.0)

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if tuple(command[:3]) == ("proot", "-v", "-1"):
            return CommandResult(0 if self.proot else 1, b"", b"", timed_out=False)
        if command[-1] != LIST:
            return await super().run(command, time_limit, folder)
        self.runs.append((tuple(command), folder))
        await anyio.sleep(self.wait)
        if self.hangs:
            return CommandResult(None, b"", b"", timed_out=True)
        answer = self.isolated if command[0] == "python3" else self.answer
        return CommandResult(self.exit_code, answer, self.stderr, timed_out=False)

    def readings(self) -> list[tuple[tuple[str, ...], str | None]]:
        return [run for run in self.runs if run[0][-1] == LIST]


async def own_models(kernel: Kernel, **params: object) -> dict[str, Any]:
    query = {"harness": "fake", "place": "fake"} | params
    listed = await kernel.call("kernel.modelSources.list", query)
    own: dict[str, Any] = next(s for s in listed["sources"] if s["id"] == "own")
    return own


def ids(source: dict[str, Any]) -> list[str]:
    return [model["id"] for model in source["models"]]


async def test_the_own_login_offers_the_models_read_in_the_place_and_keeps_them() -> None:
    place = ModelsPlace()
    async with running(None, reading(), place) as kernel:
        first = await own_models(kernel)
        again = await own_models(kernel)
        harnesses = await kernel.call("kernel.harnesses.list")

    large, small = {"id": "large-1m", "name": "Large"}, {"id": "small", "name": "Small"}
    assert first["models"] == [large, small]
    assert "modelsReason" not in first
    assert again == first
    assert place.readings() == [((LIST,), f"{place.LAUNCHES}/models-fake")]
    fake = next(each for each in harnesses["harnesses"] if each["id"] == "fake")
    capabilities = fake["capabilities"]
    assert (capabilities["models"], capabilities["readsModels"]) == ([], True)


async def test_the_models_are_read_again_when_asked_for_and_once_old() -> None:
    place, now = ModelsPlace(), [0.0]
    async with running(None, reading(), place) as kernel:
        kernel.sessions.sources.models.clock = lambda: now[0]
        await own_models(kernel)
        place.answer = ISOLATED
        kept = await own_models(kernel)
        asked = await own_models(kernel, fresh=True)
        place.answer = HOST
        now[0] += AGE - 1
        young = await own_models(kernel)
        now[0] += 2
        old = await own_models(kernel)

    assert (ids(kept), ids(asked), ids(young)) == (["large-1m", "small"], ["large"], ["large"])
    assert ids(old) == ["large-1m", "small"]
    assert len(place.readings()) == 3


async def test_readings_asked_for_together_share_one() -> None:
    place = ModelsPlace(wait=0.05)
    async with running(None, reading(), place) as kernel, anyio.create_task_group() as tasks:
        for _ in range(3):
            tasks.start_soon(partial(own_models, kernel, fresh=True))

    assert len(place.readings()) == 1


@pytest.mark.parametrize(
    ("how", "reason"),
    [
        pytest.param(
            {"exit_code": 1, "stderr": b"starting\nThe picker did not open\n"},
            "The picker did not open",
            id="picker-does-not-open",
        ),
        pytest.param(
            {"exit_code": 127, "stderr": b"sh: 1: list-models: not found\n"},
            "list-models is not installed there, which reading the models needs",
            id="program-missing",
        ),
        pytest.param({"answer": b"<unknown layout>"}, UNREADABLE, id="unknown-layout"),
        pytest.param({"hangs": True}, "Fake did not list its models in 30 seconds", id="silent"),
    ],
)
async def test_models_that_cannot_be_read_leave_only_the_default_model_with_the_reason(
    how: dict[str, Any], reason: str
) -> None:
    place = ModelsPlace(**how)
    async with running(None, reading(), place) as kernel:
        own = await own_models(kernel)
        refused = await refusal(
            kernel,
            "kernel.sessions.create",
            {"harness": "fake", "place": "fake", "folder": "/work", "model": "small"},
        )
        session = await create(kernel)
        await own_models(kernel)
        place.exit_code, place.hangs, place.answer = 0, False, HOST
        retried = await own_models(kernel, fresh=True)

    assert (own["models"], own["modelsReason"]) == ([], reason)
    assert refused.code == INVALID_PARAMS
    assert refused.data == {"model": "small", "source": "own", "reason": reason}
    assert (session["source"], session["model"]) == ("own", None)
    assert len(place.readings()) == 2
    assert ids(retried) == ["large-1m", "small"]
    assert RETRY < AGE


async def test_a_session_in_proot_is_offered_its_isolated_account_s_models() -> None:
    place = ModelsPlace()
    async with running(None, reading(), place) as kernel:
        host = await own_models(kernel)
        isolated = await own_models(kernel, runInProot=True)
        refused = await refusal(
            kernel,
            "kernel.sessions.create",
            {"harness": "fake", "place": "fake", "folder": "/work"}
            | {"runInProot": True, "model": "small"},
        )

    assert (ids(host), ids(isolated)) == (["large-1m", "small"], ["large"])
    assert refused.data == {"model": "small", "source": "own"}
    (command, folder) = place.readings()[1]
    home = f"{place.LAUNCHES}/models-fake-proot"
    assert (command[:3], command[4:]) == (("python3", "-I", "-c"), (home, "[]", LIST))
    assert folder == f"{place.LAUNCHES}/models-fake"
    assert f"{home}/{HOME_MARKER}" in place.files


async def test_without_proot_a_session_in_proot_is_offered_only_the_default_model() -> None:
    place = ModelsPlace(proot=False)
    async with running(None, reading(), place) as kernel:
        own = await own_models(kernel, runInProot=True)

    assert own["models"] == []
    assert "cannot run PRoot" in own["modelsReason"]
    assert place.readings() == []


async def test_a_session_starts_with_the_model_read_and_keeps_it_through_a_resume(
    tmp_path: Path,
) -> None:
    harness = reading()
    async with running(tmp_path, harness, ModelsPlace()) as kernel:
        session = await create(kernel, model="large-1m")
        first = await reply(kernel, harness, session["id"], Usage("r1", "eu.anthropic.large-v1:0"))
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()

    async with running(tmp_path, harness, ModelsPlace(answer=b"[]")) as kernel:
        resumed = await kernel.call("kernel.sessions.resume", {"id": session["id"]})
        other = await reply(kernel, harness, session["id"], Usage("r2", "small"))

    warning = "large-1m was asked for, but the newest reply came from small"
    assert answered(first) == ("large-1m", "eu.anthropic.large-v1:0", None)
    assert harness.launches[session["id"]].command[-3:] == ["--resume", "--model", "large-1m"]
    assert resumed["model"] == "large-1m"
    assert answered(other) == ("large-1m", "small", warning)
