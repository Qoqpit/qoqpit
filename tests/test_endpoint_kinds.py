"""The kinds of the endpoint source on a stand-in endpoint: the harnesses offered for a
kind, the variables each gets and the kind's own listed for the variable settings, Test
connection in plain words, the models read from the endpoint's list by name, and the
earlier comma form kept as ticked rows."""

import json
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.settings import SECRETS_FILE, SETTINGS_FILE
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.model_sources import KEY, closed_address, listing_endpoint
from tests.sessions import running

pytestmark = pytest.mark.anyio
OWNER = "endpoint-source"


async def write(kernel: Kernel, **values: str) -> None:
    for name, value in values.items():
        await kernel.call("kernel.settings.set", {"key": f"{OWNER}.{name}", "value": value})


async def offered(kernel: Kernel, method: str) -> list[str]:
    return [each["value"] for each in (await kernel.call(f"{OWNER}.{method}"))["values"]]


async def own(kernel: Kernel, method: str) -> dict[str, str]:
    """The one entry a variable setting lists: what it means while empty."""
    (entry,) = (await kernel.call(f"{OWNER}.{method}"))["values"]
    return dict(entry)


async def test_a_kind_offers_only_the_harnesses_that_can_use_it_and_their_variables() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        source: Any = kernel.contributions.of(MODEL_SOURCES)["endpoint"].implementation
        every = await offered(kernel, "harnesses")
        unnamed = await own(kernel, "addressVariables")
        await write(kernel, kind="anthropic", key=KEY, harnesses='["claude-code", "codex"]')
        anthropic = await offered(kernel, "harnesses")
        vendor = await source.launch("claude-code", None)
        vendor_own = await own(kernel, "addressVariables")
        served = (source.serves("claude-code"), source.serves("codex"))
        await write(kernel, kind="gateway", address="http://gateway.invalid:4000/")
        gateway = await offered(kernel, "harnesses")
        gateway_own = await own(kernel, "keyVariables")
        codex, claude = await source.launch("codex", None), await source.launch("claude-code", None)
        await write(kernel, addressVariable="OWN_ADDRESS", keyVariable="OWN_KEY")
        named = await source.launch("codex", None)
        marks = (await kernel.call(f"{OWNER}.harnesses"))["values"]

    assert {"claude-code", "codex", "fake"} <= set(every)
    assert unnamed == {"value": "", "label": "None named: choose Other… to type one"}
    assert vendor_own == {"value": "", "label": "Kind's own: ANTHROPIC_BASE_URL"}
    assert gateway_own == {
        "value": "",
        "label": "Kind's own: ANTHROPIC_AUTH_TOKEN for Claude Code, OPENAI_API_KEY for Codex",
    }
    assert anthropic == ["claude-code"]
    assert gateway == ["claude-code", "codex"]
    assert (vendor.environment, vendor.secrets) == (
        {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"},
        {"ANTHROPIC_API_KEY": KEY},
    )
    assert served == (True, False)
    assert codex.environment == {"OPENAI_BASE_URL": "http://gateway.invalid:4000/v1"}
    assert codex.secrets == {"OPENAI_API_KEY": KEY}
    assert claude.environment == {"ANTHROPIC_BASE_URL": "http://gateway.invalid:4000/"}
    assert claude.secrets == {"ANTHROPIC_AUTH_TOKEN": KEY}
    assert named.environment == {"OWN_ADDRESS": "http://gateway.invalid:4000/v1"}
    assert named.secrets == {"OWN_KEY": KEY}
    assert all(each.get("mark", "").startswith("/") for each in marks if each["value"] != "fake")


async def test_test_connection_says_what_failed_and_the_models_are_read_by_name() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        texts = [(await kernel.call(f"{OWNER}.test"))["text"]]
        with listing_endpoint() as address:
            await write(kernel, kind="anthropic-kind", address=address, key="wrong-key")
            texts.append((await kernel.call(f"{OWNER}.test"))["text"])
            await write(kernel, key=KEY)
            connected = await kernel.call(f"{OWNER}.test")
            listed = (await kernel.call(f"{OWNER}.models"))["values"]
            await write(kernel, kind="openai-kind", address=f"{address}/v1")
            openai = await offered(kernel, "models")
            await write(kernel, models='["stand-in-large", "own-model=Own model"]')
            await write(kernel, harnesses='["codex"]')
            models = await kernel.call(
                "kernel.modelSources.list", {"harness": "codex", "place": "local"}
            )
        await write(kernel, address=closed_address())
        texts.append((await kernel.call(f"{OWNER}.test"))["text"])
        unread = await kernel.call(f"{OWNER}.models")
        shown = await kernel.call("kernel.settings.list")

    assert texts[0] == "Not ready: no http or https address is set."
    assert texts[1] == "The endpoint refused the key (HTTP 401). Check the key."
    assert texts[2].startswith("The address cannot be reached: ")
    assert texts[2].endswith(". Check the address.")
    assert connected["ok"] is True
    assert connected["text"] == "Connected: the endpoint takes the key and lists 2 models."
    assert listed == [
        {"value": "stand-in-large", "label": "Stand-in large"},
        {"value": "stand-in-small", "label": "Stand-in small"},
    ]
    assert openai == ["stand-in-large", "stand-in-small"]
    endpoint = next(each for each in models["sources"] if each["id"] == "endpoint")
    assert endpoint["models"] == [
        {"id": "stand-in-large", "name": "Stand-in large"},
        {"id": "own-model", "name": "Own model"},
    ]
    assert unread["values"] == []
    assert unread["reason"].startswith("The address cannot be reached: ")
    assert KEY not in json.dumps([texts, connected, listed, unread, shown])


async def test_without_an_address_or_a_key_the_models_say_what_is_needed_not_a_failure() -> None:
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        empty = await kernel.call(f"{OWNER}.models")
        await write(kernel, kind="gateway", address="http://gateway.invalid:4000/")
        keyless = await kernel.call(f"{OWNER}.models")
        tested = (await kernel.call(f"{OWNER}.test"))["text"]
        await write(kernel, address=closed_address(), key=KEY)
        failed = await kernel.call(f"{OWNER}.models")

    needed = "The list of models appears once the address and the key are set."
    for unfinished in (empty, keyless):
        assert (unfinished["values"], unfinished["reason"], unfinished["unfinished"]) == (
            [],
            needed,
            True,
        )
    assert tested == "Not ready: no key is set."
    assert failed["reason"].startswith("The address cannot be reached: ")
    assert failed.get("unfinished", False) is False


async def test_an_existing_source_in_the_earlier_form_opens_as_ticked_rows_unchanged(
    tmp_path: Path,
) -> None:
    earlier = {
        f"{OWNER}.address": "http://127.0.0.1:9/v1",
        f"{OWNER}.harnesses": "fake, claude-code",
        f"{OWNER}.addressVariable": "QOQPIT_TEST_ADDRESS",
        f"{OWNER}.keyVariable": "QOQPIT_TEST_KEY",
        f"{OWNER}.models": "gateway-large=Gateway large, gateway-small",
    }
    (tmp_path / SETTINGS_FILE).write_text(json.dumps({"shared": earlier}))
    (tmp_path / SECRETS_FILE).write_text(json.dumps({f"{OWNER}.key": KEY}))
    kernel = Kernel(tmp_path)
    kernel.contributions.add(HARNESSES, "test", FakeHarness())
    await kernel.start()
    source: Any = kernel.contributions.of(MODEL_SOURCES)["endpoint"].implementation
    values = {
        key: (await kernel.call("kernel.settings.get", {"key": key}))["value"] for key in earlier
    }
    launch = await source.launch("fake", None)
    usable = source.unset()
    kind = (await kernel.call("kernel.settings.get", {"key": f"{OWNER}.kind"}))["value"]

    assert values[f"{OWNER}.harnesses"] == '["fake", "claude-code"]'
    assert values[f"{OWNER}.models"] == '["gateway-large=Gateway large", "gateway-small"]'
    assert values[f"{OWNER}.address"] == "http://127.0.0.1:9/v1"
    assert kind == ""
    assert (launch.environment, launch.secrets) == (
        {"QOQPIT_TEST_ADDRESS": "http://127.0.0.1:9/v1"},
        {"QOQPIT_TEST_KEY": KEY},
    )
    assert usable is None
