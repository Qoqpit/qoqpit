"""The public API of token use and cost: `kernel.usage.*`, `kernel.prices.get` and the
setting `kernel.prices`."""

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.prices import OwnPrices, Prices, own_prices_problem, shipped
from qoqpit.kernel.session_sources import SessionSources
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.setting_lists import ItemField, SettingList
from qoqpit.kernel.settings import Setting, Settings
from qoqpit.kernel.usage import PriceInfo, SessionUsage, UsageBook

PRICES = Setting(
    name="prices",
    value_type=str,
    default="",
    label="Model prices",
    description="Your own list prices in US dollars per million tokens. "
    "A model named here takes these prices instead of the shipped table's.",
    valid=own_prices_problem,
    items=SettingList(
        item="model",
        fields=(
            ItemField(name="model", label="Model", example="gpt-6-sol"),
            ItemField(name="freshInput", label="Fresh input", number=True, example="2"),
            ItemField(name="cacheWrite", label="Cache write", number=True, example="2.5"),
            ItemField(
                name="cacheWrite1h",
                label="One-hour cache write",
                number=True,
                optional=True,
                example="4",
            ),
            ItemField(name="cacheRead", label="Cache read", number=True, example="0.2"),
            ItemField(name="output", label="Output", number=True, example="10"),
        ),
        shape="keyed",
    ),
    order=10,
    section="Other",
)


class SessionId(ApiModel):
    id: str


class UsageList(ApiModel):
    sessions: list[SessionUsage]


class ModelName(ApiModel):
    model: str
    source: str | None = None
    """A model source, whose prices for `harness` are asked after the person's."""
    harness: str | None = None


class ModelPrice(ApiModel):
    model: str
    price: PriceInfo | None
    """Null when nobody gives the model a price."""


def prices(settings: Settings) -> Prices:
    """The price lookup with the person's prices, read from `kernel.prices`."""
    setting = settings.declare("kernel", PRICES)
    return Prices(OwnPrices(lambda: settings.value(setting)), shipped())


def declare(
    kernel: Namespace,
    sessions: Sessions,
    book: UsageBook,
    settings: Settings,
    sources: SessionSources,
) -> None:
    settings.watch(settings.setting("kernel.prices"), lambda _value, _device: book.announce_all())
    kernel.topic(
        "usage.changed",
        SessionUsage,
        "A session's token use changed, or the prices of its models did; with its tokens and "
        "its cost, an estimate at list prices. At most one a second per session.",
    )

    @kernel.method("usage.get")
    async def get(params: SessionId) -> SessionUsage:
        """A session's tokens by kind and by model, and its cost: an estimate at list prices,
        which leaves out the models without a price and names them."""
        sessions.record(params.id)
        return book.usage(params.id)

    @kernel.method("usage.list")
    async def list_usage(_params: NoParams) -> UsageList:
        """The same as kernel.usage.get for every session, the oldest first, in one call."""
        records = sorted(sessions.records.values(), key=lambda record: record.created)
        return UsageList(sessions=[book.usage(record.id) for record in records])

    @kernel.method("prices.get")
    async def get_price(params: ModelName) -> ModelPrice:
        """A model's list price per million tokens of each kind, and where it comes from:
        the person's prices in settings, else, with `source` and `harness`, that model
        source's prices, else the table shipped with the kernel."""
        source = None
        if params.source is not None and params.harness is not None:
            source = sources.prices(params.source, params.harness)
        price = book.prices.price(params.model, source)
        info = None if price is None else PriceInfo(rates=price.rates, source=price.source)
        return ModelPrice(model=params.model, price=info)
