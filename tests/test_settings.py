"""Settings through the public API: in-process through `Kernel.call`, and over HTTP and the
WebSocket through Starlette's test client, with synthetic settings of an `example` owner."""

import asyncio
import json
import logging
import stat
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest
from starlette.testclient import TestClient

from qoqpit.kernel.api.table import INVALID_PARAMS, RpcError
from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.settings import SECRETS_FILE, SETTINGS_FILE, Setting

PORT = 7800
PLACEHOLDER = "test-only-placeholder-secret-0000"
"""Not a real key: what the tests store as a secret and look for everywhere."""
CHANGES = {"topics": ["kernel.settings.changed"]}


RETRIES = Setting(
    name="retries",
    value_type=int,
    default=3,
    label="Retries",
    description="How many times to try again.",
)


def example_kernel(data: Path | None = None) -> Kernel:
    kernel = Kernel(data)
    settings: list[Setting[Any]] = [
        RETRIES,
        Setting(
            name="theme",
            value_type=str,
            default="light",
            label="Theme",
            description="Colours of the page.",
            choices=("light", "dark"),
        ),
        Setting(
            name="fontSize",
            value_type=int,
            default=14,
            label="Font size",
            description="Text size on this device.",
            scope="device",
        ),
        Setting(
            name="serviceKey",
            value_type=str,
            default="",
            label="Service key",
            description="A key for a service.",
            secret=True,
        ),
    ]
    for setting in settings:
        kernel.settings.declare("example", setting)
    return kernel


def request(method: str, params: dict[str, Any] | None = None, id: int = 1) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}


def call(client: TestClient, method: str, params: dict[str, Any] | None = None) -> Any:
    return client.post("/api/v1", json=request(method, params)).json()


def subscribe(websocket: Any, **extra: Any) -> Any:
    websocket.send_json(request("kernel.subscribe", CHANGES | extra))
    return websocket.receive_json()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(example_kernel(tmp_path), PORT)) as client:
        yield client


@pytest.mark.anyio
async def test_a_declared_setting_is_listed_with_its_description_and_value() -> None:
    kernel = example_kernel()

    every = (await kernel.call("kernel.settings.list"))["settings"]
    listed = [setting for setting in every if setting["owner"] == "example"]

    assert [setting["key"] for setting in listed] == [
        "example.retries",
        "example.theme",
        "example.fontSize",
        "example.serviceKey",
    ]
    assert listed[0] == {
        "key": "example.retries",
        "owner": "example",
        "type": "integer",
        "label": "Retries",
        "description": "How many times to try again.",
        "scope": "shared",
        "secret": False,
        "choices": None,
        "choiceLabels": None,
        "minimum": None,
        "maximum": None,
        "order": 0,
        "section": "",
        "items": None,
        "listed": True,
        "offered": None,
        "typed": False,
        "advanced": False,
        "checker": None,
        "checkerLabel": "Check",
        "default": 3,
        "value": 3,
        "isSet": False,
    }
    assert listed[1]["choices"] == ["light", "dark"]
    await kernel.call("kernel.settings.set", {"key": "example.retries", "value": 5})
    assert (await kernel.call("kernel.settings.get", {"key": "example.retries"}))["value"] == 5


def test_a_write_reaches_a_second_client_and_survives_a_restart(tmp_path: Path) -> None:
    with TestClient(create_app(example_kernel(tmp_path), PORT)) as client:
        with client.websocket_connect("/api/v1/ws") as second:
            subscribe(second)
            written = call(client, "kernel.settings.set", {"key": "example.theme", "value": "dark"})
            event = second.receive_json()["params"]

        assert written["result"]["value"] == "dark"
        assert event["topic"] == "kernel.settings.changed"
        assert event["payload"] == {
            "key": "example.theme",
            "device": None,
            "value": "dark",
            "isSet": True,
        }

    with TestClient(create_app(example_kernel(tmp_path), PORT)) as restarted:
        answer = call(restarted, "kernel.settings.get", {"key": "example.theme"})
        assert answer["result"]["value"] == "dark"
        assert answer["result"]["isSet"] is True
        call(restarted, "kernel.settings.reset", {"key": "example.theme"})

    with TestClient(create_app(example_kernel(tmp_path), PORT)) as again:
        answer = call(again, "kernel.settings.get", {"key": "example.theme"})
        assert (answer["result"]["value"], answer["result"]["isSet"]) == ("light", False)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("example.retries", "7"),
        ("example.retries", True),
        ("example.retries", 2.5),
        ("example.retries", None),
        ("example.theme", "purple"),
        ("example.theme", ["dark"]),
    ],
)
def test_a_value_of_the_wrong_type_is_refused_and_the_stored_one_stays(
    client: TestClient, tmp_path: Path, key: str, value: Any
) -> None:
    good = {"example.retries": 4, "example.theme": "dark"}[key]
    call(client, "kernel.settings.set", {"key": key, "value": good})
    before = (tmp_path / SETTINGS_FILE).read_bytes()

    answer = call(client, "kernel.settings.set", {"key": key, "value": value})

    assert answer["error"]["code"] == INVALID_PARAMS
    assert answer["error"]["data"]["key"] == key
    assert answer["error"]["data"]["reason"]
    assert call(client, "kernel.settings.get", {"key": key})["result"]["value"] == good
    assert (tmp_path / SETTINGS_FILE).read_bytes() == before


@pytest.mark.anyio
async def test_concurrent_writes_leave_a_valid_file_holding_one_of_the_values(
    tmp_path: Path,
) -> None:
    kernel = example_kernel(tmp_path)
    for _ in range(20):
        await asyncio.gather(
            kernel.call("kernel.settings.set", {"key": "example.retries", "value": 1}),
            kernel.call("kernel.settings.set", {"key": "example.retries", "value": 2}),
        )
        stored = json.loads(await anyio.Path(tmp_path / SETTINGS_FILE).read_text())
        assert stored["shared"]["example.retries"] in (1, 2)
        current = await kernel.call("kernel.settings.get", {"key": "example.retries"})
        assert current["value"] == stored["shared"]["example.retries"]

    assert [path.name async for path in anyio.Path(tmp_path).iterdir()] == [SETTINGS_FILE]
    reloaded = await example_kernel(tmp_path).call(
        "kernel.settings.get", {"key": "example.retries"}
    )
    assert reloaded["value"] == stored["shared"]["example.retries"]


def test_a_secret_never_appears_in_a_result_an_event_or_the_log(
    client: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    seen: list[Any] = []
    with client.websocket_connect("/api/v1/ws") as watcher:
        subscribe(watcher)
        key = {"key": "example.serviceKey"}
        seen.append(call(client, "kernel.settings.set", {**key, "value": PLACEHOLDER}))
        seen.append(watcher.receive_json())
        seen.append(call(client, "kernel.settings.set", {**key, "value": 1234}))
        seen.append(call(client, "kernel.settings.get", key))
        seen.append(call(client, "kernel.settings.list", {"device": "phone"}))
        seen.append(call(client, "rpc.discover"))
        watcher.send_json(request("kernel.settings.get", key))
        seen.append(watcher.receive_json())

    assert all(PLACEHOLDER not in json.dumps(answer) for answer in seen)
    assert PLACEHOLDER not in caplog.text
    assert seen[0]["result"]["value"] is None
    assert seen[0]["result"]["isSet"] is True
    assert seen[1]["params"]["payload"] == {
        "key": "example.serviceKey",
        "device": None,
        "value": None,
        "isSet": True,
    }
    assert seen[2]["error"]["code"] == INVALID_PARAMS
    secrets = tmp_path / SECRETS_FILE
    assert json.loads(secrets.read_text()) == {"example.serviceKey": PLACEHOLDER}
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert not (tmp_path / SETTINGS_FILE).exists()

    call(client, "kernel.settings.reset", key)
    assert call(client, "kernel.settings.get", key)["result"]["isSet"] is False
    assert PLACEHOLDER not in secrets.read_text()


def test_a_device_setting_belongs_to_its_device_only(client: TestClient) -> None:
    def font_size(device: str | None = None) -> Any:
        params = {"key": "example.fontSize"} | ({"device": device} if device else {})
        return call(client, "kernel.settings.get", params)["result"]

    with client.websocket_connect("/api/v1/ws") as watcher:
        subscribe(watcher, device="laptop")
        params = {"key": "example.fontSize", "value": 18, "device": "laptop"}
        assert call(client, "kernel.settings.set", params)["result"]["value"] == 18
        assert watcher.receive_json()["params"]["payload"]["device"] == "laptop"

    assert (font_size("laptop")["value"], font_size("laptop")["isSet"]) == (18, True)
    assert (font_size("phone")["value"], font_size("phone")["isSet"]) == (14, False)
    assert font_size()["value"] == 14
    listed = call(client, "kernel.settings.list", {"device": "phone"})["result"]["settings"]
    assert next(s for s in listed if s["key"] == "example.fontSize")["value"] == 14

    refused = call(client, "kernel.settings.set", {"key": "example.fontSize", "value": 20})
    assert refused["error"]["code"] == INVALID_PARAMS
    bad_device = {"key": "example.fontSize", "value": 20, "device": "../laptop"}
    assert call(client, "kernel.settings.set", bad_device)["error"]["code"] == INVALID_PARAMS
    call(client, "kernel.settings.reset", {"key": "example.fontSize", "device": "laptop"})
    assert font_size("laptop")["value"] == 14


def changes(websocket: Any, count: int) -> list[tuple[str, str | None, Any]]:
    received = [websocket.receive_json()["params"]["payload"] for _ in range(count)]
    return [(p["key"], p["device"], p["value"]) for p in received]


def test_a_device_setting_change_reaches_only_that_device_live_and_replayed(
    client: TestClient,
) -> None:
    def write(key: str, value: Any, device: str | None = None) -> None:
        params = {"key": key, "value": value} | ({"device": device} if device else {})
        assert "result" in call(client, "kernel.settings.set", params)

    with (
        client.websocket_connect("/api/v1/ws") as laptop,
        client.websocket_connect("/api/v1/ws") as phone,
        client.websocket_connect("/api/v1/ws") as anyone,
    ):
        subscribe(laptop, device="laptop")
        subscribe(phone, device="phone")
        subscribe(anyone)
        write("example.fontSize", 18, "laptop")
        write("example.fontSize", 11, "phone")
        write("example.theme", "dark")

        assert changes(laptop, 2) == [
            ("example.fontSize", "laptop", 18),
            ("example.theme", None, "dark"),
        ]
        assert changes(phone, 2) == [
            ("example.fontSize", "phone", 11),
            ("example.theme", None, "dark"),
        ]
        assert changes(anyone, 1) == [("example.theme", None, "dark")]

    def replayed(device: str | None) -> list[tuple[str, str | None, Any]]:
        with client.websocket_connect("/api/v1/ws") as again:
            named = {} if device is None else {"device": device}
            again.send_json(request("kernel.subscribe", CHANGES | {"after": 0} | named))
            payloads = []
            while "result" not in (message := again.receive_json()):
                payloads.append(message["params"]["payload"])
        assert message["result"]["reload"] is False
        return [(p["key"], p["device"], p["value"]) for p in payloads]

    assert replayed("laptop") == [
        ("example.fontSize", "laptop", 18),
        ("example.theme", None, "dark"),
    ]
    assert replayed("phone") == [("example.fontSize", "phone", 11), ("example.theme", None, "dark")]
    assert replayed(None) == [("example.theme", None, "dark")]


def test_a_failing_watcher_of_a_secret_logs_neither_its_text_nor_its_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    kernel = example_kernel()
    secret = kernel.settings.declared["example.serviceKey"]

    def leaky(value: str, _device: str | None) -> None:
        raise RuntimeError(f"cannot use {value}")

    kernel.settings.watch(secret, leaky)
    caplog.set_level(logging.DEBUG)
    params = {"key": "example.serviceKey", "value": PLACEHOLDER}

    assert anyio.run(kernel.call, "kernel.settings.set", params)["isSet"] is True
    assert PLACEHOLDER not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    assert "a watcher of example.serviceKey failed: RuntimeError" in caplog.text


@pytest.mark.anyio
async def test_kernel_code_reads_a_setting_with_its_type_and_is_told_of_changes() -> None:
    kernel = Kernel()
    retries = kernel.settings.declare("example", RETRIES)
    told: list[tuple[int, str | None]] = []
    stop = kernel.settings.watch(retries, lambda value, device: told.append((value, device)))

    await kernel.call("kernel.settings.set", {"key": "example.retries", "value": 5})
    assert kernel.settings.value(retries) == 5
    await kernel.call("kernel.settings.reset", {"key": "example.retries"})
    stop()
    await kernel.call("kernel.settings.set", {"key": "example.retries", "value": 9})

    assert told == [(5, None), (3, None)]


@pytest.mark.anyio
async def test_a_forgotten_owner_keeps_its_values_for_when_it_returns(tmp_path: Path) -> None:
    kernel = example_kernel(tmp_path)
    await kernel.call("kernel.settings.set", {"key": "example.retries", "value": 8})

    kernel.settings.forget("example")
    listed = (await kernel.call("kernel.settings.list"))["settings"]
    assert [setting["key"] for setting in listed if setting["owner"] != "kernel"] == []
    with pytest.raises(RpcError) as unknown:
        await kernel.call("kernel.settings.get", {"key": "example.retries"})
    assert unknown.value.code == INVALID_PARAMS

    returned = kernel.settings.declare("example", RETRIES)
    assert kernel.settings.value(returned) == 8


def test_a_declaration_is_checked() -> None:
    settings = Kernel().settings
    settings.declare("example", RETRIES)

    with pytest.raises(ValueError, match="declared twice"):
        settings.declare("example", RETRIES)
    with pytest.raises(ValueError, match="not a setting key"):
        settings.declare("Example", RETRIES)
    ratio = Setting(name="ratio", value_type=int, default=0.5, label="Ratio", description="")
    with pytest.raises(TypeError, match="the default does not fit"):
        settings.declare("example", ratio)
    with pytest.raises(TypeError, match="the default does not fit"):
        settings.declare("example", replace(RETRIES, name="few", choices=(1, 2)))
    token = Setting(
        name="token",
        value_type=str,
        default="",
        label="Token",
        description="A token.",
        scope="device",
        secret=True,
    )
    with pytest.raises(TypeError, match="a secret is a shared string"):
        settings.declare("example", token)


def test_an_unreadable_file_is_moved_aside_and_the_defaults_apply(tmp_path: Path) -> None:
    (tmp_path / SETTINGS_FILE).write_text("{not json")

    kernel = example_kernel(tmp_path)

    assert kernel.settings.value(kernel.settings.declared["example.retries"]) == 3
    assert (tmp_path / f"{SETTINGS_FILE}.unreadable").read_text() == "{not json"
    assert not (tmp_path / SETTINGS_FILE).exists()


def test_a_stored_value_that_no_longer_fits_gives_the_default(tmp_path: Path) -> None:
    stored = {"shared": {"example.retries": "many"}, "devices": {"phone": "not values"}}
    (tmp_path / SETTINGS_FILE).write_text(json.dumps(stored))
    kernel = example_kernel(tmp_path)
    assert kernel.settings.value(kernel.settings.declared["example.retries"]) == 3
    assert kernel.settings.info(kernel.settings.declared["example.fontSize"], "phone").value == 14

    (tmp_path / SETTINGS_FILE).write_text(json.dumps({"shared": ["not", "a", "table"]}))
    assert example_kernel(tmp_path).settings.value(RETRIES) == 3


def test_a_failing_watcher_is_logged_and_the_others_are_still_told(
    caplog: pytest.LogCaptureFixture,
) -> None:
    kernel = Kernel()
    retries = kernel.settings.declare("example", RETRIES)
    told: list[int] = []

    def failing(_value: int, _device: str | None) -> None:
        raise RuntimeError("watcher broke")

    kernel.settings.watch(retries, failing)
    kernel.settings.watch(retries, lambda value, _device: told.append(value))

    anyio.run(kernel.call, "kernel.settings.set", {"key": "example.retries", "value": 4})

    assert told == [4]
    assert "a watcher of example.retries failed" in caplog.text
    assert "watcher broke" in caplog.text


def test_a_failed_write_leaves_the_file_and_the_value_as_they_were(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = example_kernel(tmp_path)
    params = {"key": "example.retries", "value": 4}
    anyio.run(kernel.call, "kernel.settings.set", params)
    before = (tmp_path / SETTINGS_FILE).read_bytes()

    def full_disk(_descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("qoqpit.kernel.data.os.fsync", full_disk)
    with pytest.raises(RpcError, match="Internal error"):
        anyio.run(kernel.call, "kernel.settings.set", params | {"value": 5})

    assert (tmp_path / SETTINGS_FILE).read_bytes() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == [SETTINGS_FILE]
    assert kernel.settings.value(kernel.settings.declared["example.retries"]) == 4


def test_a_setting_has_one_of_the_four_types() -> None:
    listed = Setting[Any](name="tags", value_type=list, default=[], label="Tags", description="")

    with pytest.raises(TypeError, match="a setting is a boolean, integer, number or string"):
        Kernel().settings.declare("example", listed)
