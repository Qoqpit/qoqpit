"""A session's cost takes the person's prices first, then the prices of the session's own
model source, then the shipped table; two sources may price one model differently. A
session resumed on its source keeps its conversation and its count."""

import json
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Usage
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.prices import Rates
from qoqpit.testing.fake_harness import Ends, FakeHarness, Finishes, Says, Takes
from qoqpit.testing.model_sources import FakeModelSource
from qoqpit.testing.places import FakePlace
from tests.chats import chat, subscribed, texts
from tests.sessions import create
from tests.test_model_sources import reply
from tests.test_usage import replies, set_prices, usage_of

pytestmark = pytest.mark.anyio

MILLION = 1_000_000
CHEAP = Rates(fresh_input=1, cache_write=1, cache_read=1, output=2)
DEAR = Rates(fresh_input=10, cache_write=10, cache_read=10, output=20, cache_write_1h=15)


def price_and_cost(usage: dict[str, Any]) -> tuple[str, float]:
    (model,) = usage["models"]
    return model["price"]["source"], model["cost"]


async def test_each_session_is_priced_by_its_own_source_after_the_person_s_prices() -> None:
    harness = FakeHarness()
    kernel = Kernel()
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", FakePlace())
    kernel.contributions.add(MODEL_SOURCES, "test", FakeModelSource("cheap", rates=CHEAP))
    kernel.contributions.add(MODEL_SOURCES, "test", FakeModelSource("dear", rates=DEAR))
    kernel.usage.interval = 0.01
    async with kernel.running():
        sessions = {
            "cheap": await create(kernel, source="cheap", model="gateway-small"),
            "dear": await create(kernel, source="dear", model="gateway-small"),
            "own": await create(kernel),
        }
        for name, session in sessions.items():
            model = "claude-haiku-4-5" if name == "own" else "gateway-small"
            reply = Usage(
                f"r-{name}",
                model,
                fresh_input=MILLION,
                cache_write=MILLION,
                cache_write_1h=MILLION,
                output=MILLION,
            )
            harness.session(session["id"]).play(Takes("Go"), Says("Done.", reply), Finishes())
        by_source = {
            name: price_and_cost(await usage_of(kernel, session["id"], replies(1)))
            for name, session in sessions.items()
        }
        asked = {"model": "gateway-small", "source": "dear", "harness": "fake"}
        listed = await kernel.call("kernel.prices.get", asked)
        await set_prices(
            kernel,
            {"gateway-small": {"freshInput": 0, "cacheWrite": 0, "cacheRead": 0, "output": 5}},
        )
        overridden = [
            price_and_cost(await kernel.call("kernel.usage.get", {"id": sessions[name]["id"]}))
            for name in ("cheap", "dear")
        ]

    assert by_source["cheap"] == ("model source cheap", 4)
    assert by_source["dear"] == ("model source dear", 45)
    assert by_source["own"][0].startswith("the table of ")
    assert listed["price"]["source"] == "model source dear"
    assert listed["price"]["rates"]["cacheWrite1h"] == 15
    assert overridden == [("your prices in settings", 5)] * 2


def contents(folder: Path) -> list[bytes]:
    return [path.read_bytes() for path in folder.rglob("*") if path.is_file()]


def kernel_with(data: Path, harness: FakeHarness) -> Kernel:
    kernel = Kernel(data)
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", FakePlace())
    kernel.contributions.add(MODEL_SOURCES, "test", FakeModelSource(rates=CHEAP))
    kernel.usage.interval = 0.01
    return kernel


async def test_a_session_resumed_on_its_source_keeps_its_conversation_and_its_count(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    reply = Usage("r1", "gateway-small", fresh_input=MILLION, output=MILLION)
    first = kernel_with(tmp_path, harness)
    async with first.running():
        session = await create(first, source="fake-source", model="gateway-small")
        id = session["id"]
        harness.session(id).play(Takes("Fix it"), Says("Fixed.", reply), Finishes())
        await usage_of(first, id, replies(1))
        harness.session(id).play(Ends())
    kernel = kernel_with(tmp_path, harness)
    again = Usage("r2", "gateway-small", fresh_input=MILLION, output=MILLION)
    async with kernel.running():
        resumed = await kernel.call("kernel.sessions.resume", {"id": id})
        watcher = subscribed(kernel)
        harness.session(id).play(Takes("Check it"), Says("Checked.", again), Finishes())
        with anyio.fail_after(5):
            counted = await usage_of(kernel, id, replies(2))
            while True:
                notification = await watcher.queue.get()
                assert isinstance(notification, str)
                change = json.loads(notification)["params"]["payload"]
                if change["session"] == id and change["event"]["text"] == "Checked.":
                    break
            conversation = await chat(kernel, id)

    kept = await anyio.to_thread.run_sync(contents, tmp_path)
    assert (resumed["source"], resumed["model"]) == ("fake-source", "gateway-small")
    assert texts(conversation["events"]) == [
        "Fix it",
        "Fixed.",
        "The agent was started again in this conversation.",
        "Check it",
        "Checked.",
    ]
    assert price_and_cost(counted) == ("model source fake-source", 6)
    assert not [content for content in kept if b"fake-source-secret" in content]


class Dated(FakeModelSource):
    """A source with an explicit price for the dated id of its model."""

    def prices(self, harness: str) -> dict[str, Rates]:  # noqa: ARG002 - the same prices for every harness
        return {"gateway-small": CHEAP, "gateway-small-20261001": DEAR}


async def test_a_dated_id_is_the_model_asked_for_only_in_its_warning_and_a_missing_price(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    kernel = kernel_with(tmp_path, harness)
    kernel.contributions.add(MODEL_SOURCES, "test", Dated("dated"))
    async with kernel.running():
        plain = await create(kernel, source="fake-source", model="gateway-small")
        explicit = await create(kernel, source="dated", model="gateway-small")
        dated = Usage("r1", "gateway-small-20261001", fresh_input=MILLION, output=MILLION)
        alias = await reply(kernel, harness, plain["id"], dated)
        priced = price_and_cost(await usage_of(kernel, plain["id"], replies(1)))
        await reply(kernel, harness, explicit["id"], dated)
        own_rate = price_and_cost(await usage_of(kernel, explicit["id"], replies(1)))
        fast = Usage("r2", "gateway-small-fast-20261001", fresh_input=MILLION, output=MILLION)
        variant = await reply(kernel, harness, plain["id"], fast)
        counted = await usage_of(kernel, plain["id"], replies(2))

    assert (alias["answered"], alias["warning"]) == ("gateway-small-20261001", None)
    assert priced == ("model source fake-source", 3)
    assert own_rate == ("model source dated", 30)
    assert variant["answered"] == "gateway-small-fast-20261001"
    assert variant["warning"] == (
        "gateway-small was asked for, but the newest reply came from gateway-small-fast-20261001"
    )
    by_model = {model["model"]: model["cost"] for model in counted["models"]}
    assert by_model == {"gateway-small-20261001": 3, "gateway-small-fast-20261001": None}
