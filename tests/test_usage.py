import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES, Usage
from qoqpit.kernel.places import PLACES
from qoqpit.kernel.usage import INTERVAL, USAGE_DIR, load
from qoqpit.testing.fake_harness import Calls, Ends, FakeHarness, Finishes, Returns, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.sessions import create, received

pytestmark = pytest.mark.anyio

SMALL = Usage("r1", "fake-small", fresh_input=100, cache_write=2_000, cache_read=30_000, output=40)
LARGE = Usage("r2", "fake-large", fresh_input=7, cache_write=500, cache_read=9_000, output=600)
LATER = Usage("r3", "fake-large", fresh_input=3, cache_write=0, cache_read=12_000, output=80)
PRICES = {
    "fake-small": {"freshInput": 1, "cacheWrite": 1.25, "cacheRead": 0.1, "output": 5},
    "fake-large": {"freshInput": 10, "cacheWrite": 12.5, "cacheRead": 1, "output": 50},
}


@asynccontextmanager
async def running(
    data: Path | None = None, harness: FakeHarness | None = None, interval: float = 0.01
) -> AsyncIterator[tuple[Kernel, FakeHarness]]:
    kernel, harness = Kernel(data), harness or FakeHarness()
    kernel.contributions.add(HARNESSES, "test", harness)
    kernel.contributions.add(PLACES, "test", FakePlace())
    kernel.usage.interval = interval
    async with kernel.running():
        yield kernel, harness


async def usage_of(
    kernel: Kernel, id: str, until: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    """The session's usage once `until` holds for it."""
    with anyio.fail_after(5):
        while True:
            usage: dict[str, Any] = await kernel.call("kernel.usage.get", {"id": id})
            if until(usage):
                return usage
            await anyio.sleep(0.01)


def replies(count: int) -> Callable[[dict[str, Any]], bool]:
    return lambda usage: sum(model["replies"] for model in usage["models"]) == count


async def set_prices(kernel: Kernel, prices: dict[str, Any]) -> None:
    await kernel.call("kernel.settings.set", {"key": "kernel.prices", "value": json.dumps(prices)})


def per_million(tokens: Usage, rates: dict[str, float]) -> float:
    return (
        tokens.fresh_input * rates["freshInput"]
        + tokens.cache_write * rates["cacheWrite"]
        + tokens.cache_read * rates["cacheRead"]
        + tokens.output * rates["output"]
    ) / 1_000_000


async def test_replies_from_two_models_give_tokens_by_kind_and_by_model_equal_to_the_script() -> (
    None
):
    async with running() as (kernel, harness):
        await set_prices(kernel, PRICES)
        session = await create(kernel)
        harness.session(session["id"]).play(
            Takes("Fix the test"),
            Says("Looking.", SMALL),
            Calls("bash", '{"command": "make"}', "c1", LARGE),
            Returns("c1", "ok"),
            Says("Fixed.", LATER),
            Finishes(),
        )

        usage = await usage_of(kernel, session["id"], replies(3))

    script = (SMALL, LARGE, LATER)
    assert usage["tokens"] == {
        "freshInput": 110,
        "cacheWrite": 2_500,
        "cacheRead": 51_000,
        "output": 720,
        "input": sum(reply.input for reply in script),
    }
    small, large = sorted(usage["models"], key=lambda model: model["model"], reverse=True)
    assert (small["model"], small["replies"]) == ("fake-small", 1)
    assert small["tokens"]["cacheRead"] == SMALL.cache_read
    assert (large["model"], large["replies"]) == ("fake-large", 2)
    assert large["tokens"]["output"] == LARGE.output + LATER.output
    expected_small = per_million(SMALL, PRICES["fake-small"])
    expected_large = per_million(LARGE, PRICES["fake-large"]) + per_million(
        LATER, PRICES["fake-large"]
    )
    assert small["cost"] == pytest.approx(expected_small)
    assert large["cost"] == pytest.approx(expected_large)
    assert usage["cost"] == pytest.approx(expected_small + expected_large)
    assert usage["unpriced"] == []
    assert small["price"]["source"] == "your prices in settings"


async def test_a_reply_the_harness_delivers_twice_is_counted_once_with_its_newest_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with running() as (kernel, harness):
        session = await create(kernel)
        fake = harness.session(session["id"])
        delivered = fake.usage

        async def twice() -> list[Usage]:
            return [*await delivered(), *await delivered()]

        monkeypatch.setattr(fake, "usage", twice)
        fake.play(
            Takes("Go"), Says("One.", SMALL), Says("Two.", Usage("r1", "fake-small", output=90))
        )
        fake.play(Finishes())

        usage = await usage_of(kernel, session["id"], lambda u: u["tokens"]["output"] == 90)

    (model,) = usage["models"]
    assert model["replies"] == 1
    assert usage["tokens"] == {
        "freshInput": 0,
        "cacheWrite": 0,
        "cacheRead": 0,
        "output": 90,
        "input": 0,
    }


async def test_cache_writes_are_priced_by_lifetime_with_a_fallback() -> None:
    model = "claude-opus-5-5"
    async with running() as (kernel, harness):
        session = await create(kernel)
        id = session["id"]
        harness.session(id).play(
            Takes("Go"),
            Says("One.", Usage("r1", model, cache_write=1_000_000)),
            Says("Two.", Usage("r2", model, cache_write=1_500_000, cache_write_1h=1_000_000)),
            Finishes(),
        )
        shipped = await usage_of(kernel, id, replies(2))
        override = {"freshInput": 0, "cacheWrite": 3, "cacheRead": 0, "output": 0}
        await set_prices(kernel, {model: override})
        legacy = await kernel.call("kernel.usage.get", {"id": id})
        await set_prices(kernel, {model: override | {"cacheWrite1h": 0}})
        explicit = await kernel.call("kernel.usage.get", {"id": id})

    assert shipped["tokens"]["cacheWrite"] == shipped["tokens"]["input"] == 2_500_000
    assert shipped["tokens"]["cacheWrite1h"] == 1_000_000
    assert shipped["cost"] == 15.5
    assert legacy["cost"] == 7.5
    assert explicit["cost"] == 4.5


async def test_after_a_restart_the_figures_are_unchanged_and_a_reply_made_meanwhile_is_added_once(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness) as (kernel, _):
        session = await create(kernel)
        id = session["id"]
        harness.session(id).play(Takes("Go"), Says("One.", SMALL), Finishes())
        before = await usage_of(kernel, id, replies(1))

    async with running(tmp_path, harness) as (kernel, _):
        await anyio.sleep(0.05)
        again = await kernel.call("kernel.usage.get", {"id": id})
    harness.session(id).play(Takes("More"), Says("Two.", LARGE), Finishes())

    async with running(tmp_path, harness) as (kernel, _):
        after = await usage_of(kernel, id, replies(2))
        await anyio.sleep(0.05)
        settled = await kernel.call("kernel.usage.get", {"id": id})

    assert again == before
    assert settled == after
    assert after["tokens"]["output"] == SMALL.output + LARGE.output
    assert after["tokens"]["input"] == SMALL.input + LARGE.input
    assert after["lastReply"] > before["lastReply"]


async def test_the_time_of_a_reply_is_the_harness_s_or_the_first_reading_s() -> None:
    written = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    async with running() as (kernel, harness):
        session = await create(kernel)
        fake = harness.session(session["id"])
        fake.play(Takes("Go"), Says("One.", Usage("r1", "fake-small", output=1, at=written)))
        fake.play(Finishes())

        usage = await usage_of(kernel, session["id"], replies(1))

    assert datetime.fromisoformat(usage["lastReply"]) == written


async def test_a_model_without_a_price_is_unpriced_and_the_cost_covers_the_priced_part() -> None:
    async with running() as (kernel, harness):
        await set_prices(kernel, {"fake-small": PRICES["fake-small"]})
        session = await create(kernel)
        harness.session(session["id"]).play(
            Takes("Go"), Says("One.", SMALL), Says("Two.", LARGE), Finishes()
        )
        await usage_of(kernel, session["id"], replies(2))

        got = await kernel.call("kernel.usage.get", {"id": session["id"]})
        (listed,) = (await kernel.call("kernel.usage.list"))["sessions"]
        await set_prices(kernel, {"fake-small": dict.fromkeys(PRICES["fake-small"], 0)})
        free = await kernel.call("kernel.usage.get", {"id": session["id"]})

    assert listed == got
    small, large = (next(m for m in got["models"] if m["model"] == n) for n in PRICES)
    assert (large["price"], large["cost"]) == (None, None)
    assert large["tokens"]["output"] == LARGE.output
    assert got["unpriced"] == ["fake-large"]
    assert got["cost"] == pytest.approx(per_million(SMALL, PRICES["fake-small"]))
    assert got["cost"] == pytest.approx(small["cost"])
    zero = next(m for m in free["models"] if m["model"] == "fake-small")
    assert zero["price"] is not None
    assert zero["cost"] == 0
    assert (free["cost"], free["unpriced"]) == (0, ["fake-large"])


async def test_a_price_in_settings_replaces_the_shipped_one_at_once_and_tells_subscribers() -> None:
    reply = Usage("r1", "gpt-6-sol", fresh_input=1_000_000, output=1_000_000)
    async with running() as (kernel, harness):
        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Go"), Says("One.", reply), Finishes())
        shipped = await usage_of(kernel, session["id"], replies(1))
        subscriber = Connection()
        kernel.events.subscribe(subscriber, ["kernel.usage.changed"], None)

        await set_prices(
            kernel,
            {"gpt-6-sol": {"freshInput": 1, "cacheWrite": 1, "cacheRead": 1, "output": 1}},
        )
        own = await kernel.call("kernel.usage.get", {"id": session["id"]})
        await anyio.sleep(0.05)

    (model,) = shipped["models"]
    assert model["price"]["source"].startswith("the table of ")
    assert shipped["cost"] == pytest.approx(
        model["price"]["rates"]["freshInput"] + model["price"]["rates"]["output"]
    )
    assert own["cost"] == pytest.approx(2)
    assert own["models"][0]["price"]["source"] == "your prices in settings"
    (event,) = received(subscriber)
    assert event["payload"]["cost"] == pytest.approx(2)


async def test_a_subscriber_is_told_after_a_new_reply_and_at_most_once_an_interval() -> None:
    interval = 0.2
    async with running(interval=interval) as (kernel, harness):
        session = await create(kernel)
        fake = harness.session(session["id"])
        told: list[tuple[float, ApiModel]] = []
        publish = kernel.usage.publish
        subscriber = Connection()
        kernel.events.subscribe(subscriber, ["kernel.usage.changed"], None)

        def record(topic: str, payload: ApiModel) -> object:
            told.append((time.monotonic(), payload))
            return publish(topic, payload)

        kernel.usage.publish = record
        fake.play(Takes("Write a long answer"))
        for output in range(1, 60):
            fake.play(Says("More.", Usage("r1", "fake-small", output=output)))
            await anyio.sleep(0.02)
        fake.play(Finishes())
        await usage_of(kernel, session["id"], lambda u: u["tokens"]["output"] == 59)
        await anyio.sleep(2 * interval)

    times = [moment for moment, _ in told]
    assert 2 <= len(told) <= 1 + (times[-1] - times[0]) / interval
    assert all(later - earlier >= interval for earlier, later in pairwise(times))
    assert told[-1][1].model_dump()["tokens"]["output"] == 59
    events = received(subscriber)
    assert [event["payload"]["session"] for event in events] == [session["id"]] * len(told)


async def test_a_failed_reading_is_logged_and_tried_again(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async with running() as (kernel, harness):
        session = await create(kernel)
        fake = harness.session(session["id"])
        delivered, failures = fake.usage, [RuntimeError("transcript gone")]

        async def flaky() -> list[Usage]:
            if failures:
                raise failures.pop()
            return await delivered()

        monkeypatch.setattr(fake, "usage", flaky)
        fake.play(Takes("Go"), Says("One.", SMALL), Finishes())

        usage = await usage_of(kernel, session["id"], replies(1))

    assert usage["tokens"]["output"] == SMALL.output
    assert "could not be read: transcript gone" in caplog.text


async def test_a_removed_session_takes_its_usage_with_it(tmp_path: Path) -> None:
    async with running(tmp_path) as (kernel, harness):
        session = await create(kernel)
        id = session["id"]
        harness.session(id).play(Takes("Go"), Says("One.", SMALL), Finishes())
        await usage_of(kernel, id, replies(1))
        kept = tmp_path / USAGE_DIR / f"{id}.json"
        assert kept.is_file()

        await kernel.call("kernel.sessions.end", {"id": id})
        ended = await kernel.call("kernel.usage.get", {"id": id})
        await kernel.call("kernel.sessions.remove", {"id": id})

        with pytest.raises(RpcError) as unknown:
            await kernel.call("kernel.usage.get", {"id": id})

    assert ended["tokens"]["output"] == SMALL.output
    assert unknown.value.code == INVALID_PARAMS
    assert not kept.exists()
    assert (await Kernel().call("kernel.usage.list")) == {"sessions": []}


async def test_a_session_without_replies_has_no_tokens_and_no_cost() -> None:
    async with running() as (kernel, _):
        session = await create(kernel)

        usage = await kernel.call("kernel.usage.get", {"id": session["id"]})

    assert usage == {
        "session": session["id"],
        "tokens": {"freshInput": 0, "cacheWrite": 0, "cacheRead": 0, "output": 0, "input": 0},
        "models": [],
        "cost": 0,
        "unpriced": [],
        "lastReply": None,
    }


def test_kept_usage_that_cannot_be_read_is_left_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / USAGE_DIR
    folder.mkdir()
    (folder / "good.json").write_text(
        json.dumps(
            {
                "replies": {
                    "r1": {
                        "model": "m",
                        "freshInput": 1,
                        "cacheWrite": 0,
                        "cacheRead": 0,
                        "output": 2,
                        "at": "2026-12-01T09:30:00Z",
                    }
                }
            }
        )
    )
    (folder / "bad.json").write_text(json.dumps({"replies": {"r1": {"model": "m"}}}))
    (folder / "odd.json").write_text(json.dumps({"replies": []}))

    kept = load(folder)

    assert list(kept) == ["good"]
    assert kept["good"]["r1"].output == 2
    assert "usage/bad.json is unreadable" in caplog.text
    assert load(tmp_path / "none") == {}


async def test_the_methods_and_the_event_are_in_the_schema_with_cost_as_an_estimate() -> None:
    schema = await Kernel().call("rpc.discover")

    methods = {method["name"]: method for method in schema["methods"]}
    assert {"kernel.usage.get", "kernel.usage.list", "kernel.prices.get"} <= methods.keys()
    assert "estimate at list prices" in methods["kernel.usage.get"]["summary"]
    topics = {topic["name"]: topic for topic in schema["x-events"]["topics"]}
    assert "estimate at list prices" in topics["kernel.usage.changed"]["summary"]
    usage = schema["components"]["schemas"]["SessionUsage"]["properties"]
    assert "estimate at list prices" in usage["cost"]["description"]
    model = schema["components"]["schemas"]["ModelUsage"]["properties"]
    assert "not a cost of zero" in model["cost"]["description"]


async def test_a_change_soon_after_an_event_is_told_once_when_the_interval_has_passed() -> None:
    interval = 0.3
    async with running(interval=interval) as (kernel, harness):
        session = await create(kernel)
        told: list[tuple[float, ApiModel]] = []
        publish = kernel.usage.publish

        def record(topic: str, payload: ApiModel) -> object:
            told.append((time.monotonic(), payload))
            return publish(topic, payload)

        kernel.usage.publish = record
        harness.session(session["id"]).play(Takes("Go"), Says("One.", SMALL), Finishes())
        await usage_of(kernel, session["id"], replies(1))
        await set_prices(kernel, {"fake-small": PRICES["fake-small"]})
        await set_prices(kernel, PRICES)
        assert len(told) == 1
        await anyio.sleep(2 * interval)

    (first, _), (second, payload) = told
    assert second - first >= interval
    assert payload.model_dump()["cost"] == pytest.approx(per_million(SMALL, PRICES["fake-small"]))


async def test_the_replies_of_an_agent_that_ends_before_the_first_reading_count_once(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running(tmp_path, harness, interval=INTERVAL) as (kernel, _):
        session = await create(kernel)
        id = session["id"]
        harness.session(id).play(Takes("Go"), Says("One.", SMALL), Finishes(), Ends())
        with anyio.fail_after(INTERVAL / 2):
            while True:
                state = (await kernel.call("kernel.sessions.get", {"id": id}))["state"]
                if state == "interrupted":
                    break
                await anyio.sleep(0.01)
        short = await kernel.call("kernel.usage.get", {"id": id})

    async with running(tmp_path, harness) as (kernel, _):
        await anyio.sleep(0.05)
        again = await kernel.call("kernel.usage.get", {"id": id})

    (model,) = short["models"]
    assert (model["replies"], model["tokens"]["output"]) == (1, SMALL.output)
    assert again == short


async def test_the_replies_of_a_session_ended_while_it_works_count() -> None:
    async with running(interval=INTERVAL) as (kernel, harness):
        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Go"), Says("One.", SMALL))

        await kernel.call("kernel.sessions.end", {"id": session["id"]})
        await anyio.wait_all_tasks_blocked()
        usage = await kernel.call("kernel.usage.get", {"id": session["id"]})

    assert usage["tokens"]["output"] == SMALL.output


async def test_a_reading_under_way_when_the_session_is_removed_leaves_no_file_and_no_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running(tmp_path, interval=60) as (kernel, harness):
        session = await create(kernel)
        id = session["id"]
        fake = harness.session(id)
        fake.play(Takes("Go"), Says("One.", SMALL), Finishes())
        delivered, gate = fake.usage, anyio.Event()

        async def held() -> list[Usage]:
            await gate.wait()
            return await delivered()

        monkeypatch.setattr(fake, "usage", held)
        subscriber = Connection()
        kernel.events.subscribe(subscriber, ["kernel.usage.changed"], None)
        await kernel.call("kernel.sessions.end", {"id": id})
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(kernel.call, "kernel.sessions.remove", {"id": id})
            await anyio.wait_all_tasks_blocked()
            gate.set()
        await anyio.wait_all_tasks_blocked()

        with pytest.raises(RpcError):
            await kernel.call("kernel.usage.get", {"id": id})

    assert received(subscriber) == []
    assert not (tmp_path / USAGE_DIR / f"{id}.json").exists()
    assert id not in kernel.usage.replies
