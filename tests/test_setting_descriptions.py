"""What a setting's description gives a client to draw its control with: the labels of its
choices, a number's range, its order on the page and whether the page lists it."""

from dataclasses import replace

import pytest

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.settings import Setting

RETRIES = Setting(
    name="retries", value_type=int, default=3, label="Retries", description="How many tries."
)
NAME = Setting(name="name", value_type=str, default="", label="Name", description="A name.")


def test_labels_and_a_range_are_checked_when_declared() -> None:
    settings = Kernel().settings
    with pytest.raises(TypeError, match="choice labels name each of the choices"):
        settings.declare("example", replace(RETRIES, name="few", choice_labels=("Three",)))
    with pytest.raises(TypeError, match="choice labels name each of the choices"):
        settings.declare(
            "example", replace(RETRIES, name="few", choices=(3, 4), choice_labels=("Three",))
        )
    with pytest.raises(TypeError, match="only an integer or a number has a range"):
        settings.declare("example", replace(NAME, minimum="a"))
    with pytest.raises(TypeError, match="the default does not fit: Input should be at least 5"):
        settings.declare("example", replace(RETRIES, name="many", minimum=5))


@pytest.mark.anyio
async def test_a_described_range_and_choice_labels_reach_the_client_and_bound_a_write() -> None:
    kernel = Kernel()
    level = Setting(
        name="level",
        value_type=float,
        default=0.5,
        label="Level",
        description="How loud.",
        minimum=0.0,
        maximum=1.0,
        order=3,
    )
    level = kernel.settings.declare("example", level)
    shown = await kernel.call("kernel.settings.get", {"key": "example.level"})
    assert (shown["minimum"], shown["maximum"], shown["order"]) == (0.0, 1.0, 3)

    for value, reason in ((1.5, "at most 1.0"), (-1.0, "at least 0.0")):
        with pytest.raises(RpcError) as refused:
            await kernel.call("kernel.settings.set", {"key": "example.level", "value": value})
        assert refused.value.data == {"key": "example.level", "reason": f"Input should be {reason}"}
    await kernel.call("kernel.settings.set", {"key": "example.level", "value": 1.0})
    assert kernel.settings.value(level) == 1.0

    theme = await kernel.call("kernel.settings.get", {"key": "kernel.theme"})
    assert list(zip(theme["choices"], theme["choiceLabels"], strict=True)) == [
        ("system", "As the system"),
        ("light", "Light"),
        ("dark", "Dark"),
    ]
    size = await kernel.call("kernel.settings.get", {"key": "kernel.textSize"})
    assert (size["scope"], size["value"], size["listed"]) == ("device", 14, True)
    await kernel.start()
    plugin_switch = await kernel.call("kernel.settings.get", {"key": "local-place.enabled"})
    assert plugin_switch["listed"] is False
