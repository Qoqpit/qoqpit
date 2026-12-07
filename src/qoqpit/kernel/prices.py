"""Prices of models' tokens: for a model, its list price per million tokens of each kind,
or none when nobody gives one.

The lookup asks its sources in order: the person's own prices from the setting
`kernel.prices`, then the prices of the session's model source, when it gives any, then
the table shipped with the kernel, `prices.json`, with the date it was taken and its
source. The kernel never fetches prices from the network.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from typing import Protocol, runtime_checkable

from pydantic import Field, TypeAdapter, ValidationError

from qoqpit.kernel.api.table import ApiModel

KINDS = ("fresh_input", "cache_write", "cache_read", "output")
"""The kinds of tokens, each with a price of its own."""
REGION = re.compile(r"^(?:(?:eu|us|us-gov|apac|au|jp|global)\.)?(?:anthropic\.)?")
"""What a cloud's id of a model may begin with, `eu.anthropic.`, as the page's
`model-name.js` takes it off too."""
VERSION = r"-v\d+(?::\d+)?"
"""A cloud's version suffix, `-v1:0`."""
SUFFIX = re.compile(rf"(?:\[[^\]]*\]|-\d{{8}}|{VERSION})$")
DATED = re.compile(r"-\d{4}-\d{2}-\d{2}$")


class Rates(ApiModel):
    """US dollars per million tokens of each kind."""

    fresh_input: float = Field(ge=0)
    cache_write: float = Field(ge=0)
    cache_read: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_write_1h: float | None = Field(
        default=None,
        alias="cacheWrite1h",
        ge=0,
        exclude_if=lambda rate: rate is None,
        description="The one-hour cache-write rate. When omitted, cacheWrite applies.",
    )


OWN = TypeAdapter(dict[str, Rates])


@dataclass(frozen=True)
class Price:
    rates: Rates
    source: str
    """Where the price comes from, for people."""

    def cost(self, tokens: Mapping[str, int]) -> float:
        """The cost of `tokens` by kind, in US dollars."""
        rates = self.rates
        one_hour = tokens.get("cache_write_1h", 0)
        one_hour_rate = rates.cache_write if rates.cache_write_1h is None else rates.cache_write_1h
        return (
            tokens["fresh_input"] * rates.fresh_input
            + (tokens["cache_write"] - one_hour) * rates.cache_write
            + one_hour * one_hour_rate
            + tokens["cache_read"] * rates.cache_read
            + tokens["output"] * rates.output
        ) / 1_000_000


@runtime_checkable
class PriceSource(Protocol):
    def price(self, model: str) -> Price | None:
        """The price of the model of exactly this name, or None."""
        ...


def names(model: str) -> list[str]:
    """The names to look a model up by: as given, then without a region, a provider, a
    bracketed variant or a version suffix, then without any remaining date, version
    or bracketed suffixes, then each of those with dashes for dots."""
    name = SUFFIX.sub("", REGION.sub("", model.lower()))
    plain = [name]
    while suffix := DATED.search(name) or SUFFIX.search(name):
        name = name[: suffix.start()]
        plain.append(name)
    return list(dict.fromkeys([model, *plain, *(each.replace(".", "-") for each in plain)]))


class Table:
    """Prices by model name, all from one source."""

    def __init__(self, rates: Mapping[str, Rates], source: str) -> None:
        self.rates = {name.lower(): rate for name, rate in rates.items()}
        self.source = source

    def price(self, model: str) -> Price | None:
        rates = self.rates.get(model.lower())
        return None if rates is None else Price(rates, self.source)


def shipped() -> Table:
    """The table shipped with the kernel."""
    content = json.loads(files("qoqpit.kernel").joinpath("prices.json").read_text())
    rates = {name: Rates.model_validate(rate) for name, rate in content["prices"].items()}
    return Table(rates, f"the table of {content['taken'][:10]}, from {content['source']}")


def own_rates(text: str) -> dict[str, Rates]:
    """The person's prices written as JSON, `{"model": {"freshInput": 3, ...}}`; nothing
    for an empty text. `ValueError` with the reason when they do not fit."""
    if not text.strip():
        return {}
    try:
        return OWN.validate_json(text)
    except ValidationError as error:
        problem = error.errors()[0]
        raise ValueError(" ".join([*map(str, problem["loc"]), problem["msg"]])) from None


def own_prices_problem(text: str) -> str | None:
    """Why the text of `kernel.prices` does not fit, or None."""
    try:
        own_rates(text)
    except ValueError as error:
        return str(error)
    return None


class OwnPrices:
    """The person's prices, read from the setting's current text."""

    def __init__(self, text: Callable[[], str]) -> None:
        self._text = text
        self._read: tuple[str, Table] | None = None

    def price(self, model: str) -> Price | None:
        text = self._text()
        if self._read is None or self._read[0] != text:
            self._read = text, Table(own_rates(text), "your prices in settings")
        return self._read[1].price(model)


class Prices:
    """The price lookup: the first source that has a price for one of a model's names."""

    def __init__(self, own: PriceSource, table: PriceSource) -> None:
        self.own, self.table = own, table

    def price(self, model: str, source: PriceSource | None = None) -> Price | None:
        """The model's price; `source` is asked after the person's prices and before the
        shipped table, as a session's model source is."""
        asked: list[PriceSource] = [self.own, self.table]
        if source is not None:
            asked.insert(1, source)
        for each in asked:
            for name in names(model):
                price = each.price(name)
                if price is not None:
                    return price
        return None
