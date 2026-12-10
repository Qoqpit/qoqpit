"""Register the configured endpoint as a model source, with its line of the set-up
checklist, the lists its harnesses and models are ticked from, and Test connection."""

from qoqpit.plugin_api import (
    MODEL_SOURCES,
    SETUP,
    CheckResult,
    NoParams,
    OfferedValue,
    OfferedValues,
    Plugin,
)

from .kinds import ListingError
from .source import HARNESSES, MODELS, EndpointSource, as_rows, listed

UNFINISHED = "The list of models appears once the address and the key are set."


async def offered_models(source: EndpointSource) -> OfferedValues:
    if source.unset(any_harness=True) is not None:
        return OfferedValues(values=[], reason=UNFINISHED, unfinished=True)
    try:
        found = await source.listing()
    except ListingError as error:
        return OfferedValues(values=[], reason=str(error))
    ticked = {item.partition("=")[0]: item for item in listed(source.stored(MODELS))}
    return OfferedValues(
        values=[OfferedValue(value=ticked.get(id, id), label=name) for id, name in found]
    )


async def setup(plugin: Plugin) -> None:
    source = EndpointSource(plugin)
    for setting in (HARNESSES, MODELS):
        earlier = as_rows(source.stored(setting))
        if earlier is not None:
            await plugin.call("kernel.settings.set", {"key": source.key(setting), "value": earlier})
    await source.read_harnesses()
    plugin.contribute(MODEL_SOURCES, source)
    plugin.contribute(SETUP, source)

    @plugin.method("harnesses")
    async def harnesses(_params: NoParams) -> OfferedValues:
        """The harnesses that can use the endpoint's kind, which Harnesses are ticked from,
        each with its mark."""
        found = await source.read_harnesses()
        return OfferedValues(
            values=[
                OfferedValue(value=each["id"], label=each["name"], mark=each.get("mark"))
                for each in found
                if source.usable_by(each["id"])
            ]
        )

    @plugin.method("models")
    async def models(_params: NoParams) -> OfferedValues:
        """The models the endpoint lists, read with the key, which Models are ticked from;
        a model ticked with its name keeps it; while the address or the key is not set,
        what is still needed."""
        return await offered_models(source)

    async def own(part: str) -> OfferedValues:
        found = await source.read_harnesses()
        names = {each["id"]: each["name"] for each in found}
        return OfferedValues(
            values=[OfferedValue(value="", label=source.own_variables(part, names))]
        )

    @plugin.method("addressVariables")
    async def address_variables(_params: NoParams) -> OfferedValues:
        """What Address variable means while empty: the kind's own variables; another is
        typed."""
        return await own("address")

    @plugin.method("keyVariables")
    async def key_variables(_params: NoParams) -> OfferedValues:
        """What Key variable means while empty: the kind's own variables; another is typed."""
        return await own("key")

    @plugin.method("test")
    async def test(_params: NoParams) -> CheckResult:
        """Whether the endpoint answers at its address and takes the key, in plain words."""
        return await source.test()
