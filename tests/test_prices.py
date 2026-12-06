import json
from importlib.resources import files

import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.prices import Price, Rates, Table, names, own_prices_problem

pytestmark = pytest.mark.anyio

RATES = Rates(fresh_input=1, cache_write=2, cache_read=0.5, output=4)


def test_the_shipped_table_says_when_it_was_taken_and_from_which_version_of_its_source() -> None:
    table = json.loads(files("qoqpit.kernel").joinpath("prices.json").read_text())

    assert table["taken"].startswith("2026-")
    assert table["source"].startswith("https://")
    assert len(table["source"].split("/")[-2]) == 40, "the source names a commit, not a branch"
    assert table["unit"] == "USD per million tokens"
    required = {"fresh_input", "cache_write", "cache_read", "output"}
    assert all(
        required <= set(rates) <= required | {"cache_write_1h"}
        for rates in table["prices"].values()
    )


def test_a_model_is_found_by_its_plain_name() -> None:
    assert names("eu.anthropic.opus-5-5[1m]")[1] == "opus-5-5"
    assert "sol-6-1" in names("sol-6.1")
    assert "luna-6" in names("luna-6-2026-07-09")
    assert "haiku-4-5" in names("haiku-4-5-20251001")
    assert names("plain") == ["plain"]


async def test_the_lookup_takes_the_shipped_table_with_its_date_and_source() -> None:
    kernel = Kernel()

    found = await kernel.call("kernel.prices.get", {"model": "us.GPT-6-sol-2026-01-01"})
    unknown = await kernel.call("kernel.prices.get", {"model": "nobody-prices-this"})

    assert found["price"]["rates"]["output"] > 0
    assert found["price"]["source"].startswith("the table of 2026-")
    assert unknown == {"model": "nobody-prices-this", "price": None}


async def test_the_person_s_price_wins_and_a_price_source_is_asked_before_the_shipped_table() -> (
    None
):
    kernel = Kernel()
    source = Table({"gpt-6-sol": RATES, "own-model": RATES}, "a source")

    assert kernel.usage.prices.price("gpt-6-sol", source) == Price(RATES, "a source")
    own = {"gpt-6-sol": {"freshInput": 0, "cacheWrite": 0, "cacheRead": 0, "output": 0}}
    await kernel.call("kernel.settings.set", {"key": "kernel.prices", "value": json.dumps(own)})
    mine = kernel.usage.prices.price("gpt-6-sol", source)

    assert mine == Price(
        Rates(fresh_input=0, cache_write=0, cache_read=0, output=0), "your prices in settings"
    )
    assert kernel.usage.prices.price("own-model", source) == Price(RATES, "a source")
    assert kernel.usage.prices.price("own-model") is None


async def test_prices_that_do_not_fit_are_refused_with_the_reason() -> None:
    kernel = Kernel()
    reasons = []
    for text in (
        "{",
        "[]",
        '{"m": {"freshInput": 1}}',
        '{"m": {"freshInput": -1, "cacheWrite": 0, "cacheRead": 0, "output": 0}}',
    ):
        with pytest.raises(RpcError) as refused:
            await kernel.call("kernel.settings.set", {"key": "kernel.prices", "value": text})
        assert refused.value.code == INVALID_PARAMS
        reasons.append(refused.value.data["reason"])

    assert reasons[0].startswith("Invalid JSON")
    assert reasons[1] == "Input should be an object"
    assert reasons[2] == "m cacheWrite Field required"
    assert reasons[3].startswith("m freshInput Input should be greater than or equal to 0")
    assert own_prices_problem("  ") is None
    assert (await kernel.call("kernel.prices.get", {"model": "m"}))["price"] is None


def test_a_price_costs_each_kind_at_its_own_rate() -> None:
    tokens = {
        "fresh_input": 1_000_000,
        "cache_write": 1_000_000,
        "cache_read": 2_000_000,
        "output": 500_000,
    }

    assert Price(RATES, "a source").cost(tokens) == 1 + 2 + 1 + 2
