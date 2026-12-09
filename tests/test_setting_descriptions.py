"""What a setting's description gives a client to draw its control with: the labels of its
choices, a number's range, its order and section on the page, the fields of a list, the
method an offered string is chosen from, and whether the page lists it."""

from dataclasses import replace

import pytest

from qoqpit.kernel.api.table import RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.setting_lists import ItemField, SettingList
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
    with pytest.raises(TypeError, match="only a string that is not a secret, a choice or a"):
        settings.declare("example", replace(RETRIES, offered="found"))
    with pytest.raises(TypeError, match="only a string that is not a secret, a choice or a"):
        settings.declare("example", replace(NAME, offered="found", secret=True))
    offered = settings.info(settings.declare("example", replace(NAME, offered="found")))
    plain = settings.info(settings.declare("example", RETRIES))
    assert (offered.offered, plain.offered) == ("example.found", None)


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


HOSTS = SettingList(
    item="computer",
    fields=(
        ItemField(name="id", label="ID", example="box"),
        ItemField(name="folder", label="Folder", optional=True),
    ),
    place="box-{id}",
)


def test_a_list_is_checked_when_declared() -> None:
    settings = Kernel().settings
    with pytest.raises(TypeError, match="only a string that is not a secret"):
        settings.declare("example", replace(RETRIES, items=HOSTS))
    with pytest.raises(TypeError, match="a list of strings has exactly one field"):
        settings.declare("example", replace(NAME, items=replace(HOSTS, shape="strings")))
    keyed = replace(HOSTS, shape="keyed", fields=(HOSTS.fields[1], HOSTS.fields[0]))
    with pytest.raises(TypeError, match="a keyed list has a key field that is not optional"):
        settings.declare("example", replace(NAME, items=keyed))
    twice = replace(HOSTS, fields=HOSTS.fields[:1] * 2)
    with pytest.raises(TypeError, match="the fields of a list have different names"):
        settings.declare("example", replace(NAME, items=twice))


@pytest.mark.anyio
async def test_a_section_and_the_fields_of_a_list_reach_the_client() -> None:
    kernel = Kernel()
    kernel.settings.declare("example", replace(NAME, default="[]", section="Hosts", items=HOSTS))
    shown = await kernel.call("kernel.settings.get", {"key": "example.name"})
    assert shown["section"] == "Hosts"
    assert shown["items"] == {
        "item": "computer",
        "fields": [
            {"name": "id", "label": "ID", "number": False, "optional": False, "example": "box"},
            {
                "name": "folder",
                "label": "Folder",
                "number": False,
                "optional": True,
                "example": "",
            },
        ],
        "shape": "objects",
        "place": "box-{id}",
    }
    theme = await kernel.call("kernel.settings.get", {"key": "kernel.theme"})
    assert (theme["section"], theme["items"]) == ("Appearance", None)
    prices = await kernel.call("kernel.settings.get", {"key": "kernel.prices"})
    assert (prices["items"]["shape"], prices["items"]["place"]) == ("keyed", None)
