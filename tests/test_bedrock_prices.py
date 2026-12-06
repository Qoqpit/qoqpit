import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Model, Usage
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.prices import Rates
from qoqpit.testing.fake_harness import Finishes, Says, Takes
from qoqpit.testing.model_sources import FakeModelSource
from tests.sessions import create
from tests.test_usage import replies, running, set_prices, usage_of

pytestmark = pytest.mark.anyio

HAIKU = "claude-haiku-4-5"
BEDROCK = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
UNKNOWN = "us.anthropic.claude-haiku-4-5-preview-20251001-v1:0[1m]"
SHIPPED_RATES = {
    "freshInput": 1,
    "cacheWrite": 1.25,
    "cacheRead": 0.1,
    "output": 5,
    "cacheWrite1h": 2,
}
EXACT_RATES = {
    "freshInput": 3,
    "cacheWrite": 4,
    "cacheRead": 0.5,
    "output": 6,
    "cacheWrite1h": 7,
}


async def test_the_price_lookup_resolves_dated_and_versioned_haiku_ids() -> None:
    kernel = Kernel()
    plain = await kernel.call("kernel.prices.get", {"model": HAIKU})
    assert plain["price"]["rates"] == SHIPPED_RATES
    assert plain["price"]["source"].startswith("the table of ")
    for model in (
        f"{HAIKU}-20251001",
        BEDROCK,
        f"{BEDROCK}[1m]",
        f"global.anthropic.{HAIKU}-2025-10-01-v1:0[1m]",
    ):
        found = await kernel.call("kernel.prices.get", {"model": model})
        assert found == {"model": model, "price": plain["price"]}
    assert await kernel.call("kernel.prices.get", {"model": UNKNOWN}) == {
        "model": UNKNOWN,
        "price": None,
    }


async def test_session_cost_resolves_bedrock_prices_without_changing_reported_usage() -> None:
    source = FakeModelSource(
        given=(Model(HAIKU, "Synthetic Haiku"),),
        rates=Rates(fresh_input=1, cache_write=1, cache_read=1, output=2),
    )
    reported = Usage(
        "bedrock",
        BEDROCK,
        fresh_input=1_000,
        cache_write=400,
        cache_read=300,
        output=200,
        cache_write_1h=150,
    )
    async with running() as (kernel, harness):
        kernel.contributions.add(MODEL_SOURCES, "test", source)
        default = await create(kernel)
        selected = await create(kernel, source=source.id, model=HAIKU)
        for session in (default, selected):
            harness.session(session["id"]).play(
                Takes("Count this"),
                Says("Counted.", reported),
                Says("Unknown variant.", Usage("other", UNKNOWN, output=50)),
                Finishes(),
            )

        for session, price_query, cost, price_source in (
            (default, {"model": BEDROCK}, 0.0026425, "the table of "),
            (
                selected,
                {"model": BEDROCK, "source": source.id, "harness": "fake"},
                0.0021,
                "model source fake-source",
            ),
        ):
            usage = await usage_of(kernel, session["id"], replies(2))
            models = {model["model"]: model for model in usage["models"]}
            price = await kernel.call("kernel.prices.get", price_query)
            assert models[BEDROCK]["cost"] == pytest.approx(cost)
            assert models[BEDROCK]["price"] == price["price"]
            assert price["price"]["source"].startswith(price_source)
            assert models[BEDROCK]["tokens"] == {
                "freshInput": 1_000,
                "cacheWrite": 400,
                "cacheRead": 300,
                "output": 200,
                "input": 1_700,
                "cacheWrite1h": 150,
            }
            assert models[UNKNOWN]["tokens"]["output"] == 50
            assert models[UNKNOWN]["price"] is None
            assert models[UNKNOWN]["cost"] is None
            assert usage["unpriced"] == [UNKNOWN]
            assert usage["cost"] == pytest.approx(cost)

        await set_prices(kernel, {HAIKU: SHIPPED_RATES, BEDROCK: EXACT_RATES})
        scoped_query = {"model": BEDROCK, "source": source.id, "harness": "fake"}
        override = await kernel.call("kernel.prices.get", scoped_query)
        assert override == {
            "model": BEDROCK,
            "price": {"rates": EXACT_RATES, "source": "your prices in settings"},
        }
        updated = await kernel.call("kernel.usage.get", {"id": selected["id"]})
        assert updated["cost"] == pytest.approx(0.0064)
        priced = next(model for model in updated["models"] if model["model"] == BEDROCK)
        assert priced["price"] == override["price"]
