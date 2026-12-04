import json
import signal
import socket
import struct
import urllib.request
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.client import connect

from qoqpit.kernel.api.events import QUEUE
from tests.kernel import SilentWebSocket, StartKernel


def outward_address() -> str | None:
    """This computer's non-loopback address, found without sending a packet."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return None
        address: str = probe.getsockname()[0]
    return None if address.startswith("127.") else address


def test_kernel_info_answers_with_name_and_versions(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel()

    assert kernel.call("kernel.info")["result"] == {
        "name": "qoqpit",
        "version": version("qoqpit"),
        "apiVersion": "v1",
    }


def test_the_kernel_serves_its_page_at_its_address(start_kernel: StartKernel) -> None:
    kernel = start_kernel()

    with urllib.request.urlopen(f"http://127.0.0.1:{kernel.port}/", timeout=5) as page:
        text = page.read().decode()

    assert "<title>Qoqpit</title>" in text
    assert 'data-slot="sessions"' in text


def test_port_can_come_from_the_environment(start_kernel: StartKernel) -> None:
    kernel = start_kernel(port_variable=True)

    assert kernel.call("kernel.info")["result"]["name"] == "qoqpit"


def test_listens_on_loopback_only(start_kernel: StartKernel) -> None:
    address = outward_address()
    if address is None:
        pytest.skip("this computer has no non-loopback interface")
    kernel = start_kernel()

    with pytest.raises(ConnectionRefusedError):
        socket.create_connection((address, kernel.port), timeout=5).close()
    assert kernel.call("kernel.info")["result"]["name"] == "qoqpit"


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_stops_cleanly_on_a_signal(start_kernel: StartKernel, signum: int) -> None:
    kernel = start_kernel()
    kernel.call("kernel.info")

    assert kernel.stop(signum) == 0


def entries_under(root: Path) -> set[Path]:
    return set(root.rglob("*"))


def test_writes_nothing_outside_the_data_directory(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    kernel = start_kernel()
    kernel.call("kernel.info")
    kernel.stop()

    outside = {path for path in entries_under(tmp_path) if not path.is_relative_to(kernel.data)}
    assert kernel.data.is_dir()
    assert outside == {kernel.home, tmp_path / "work"}


def test_data_directory_defaults_to_the_home_directory(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel(data_variable=False)
    kernel.stop()

    assert kernel.data == kernel.home / ".qoqpit"
    assert kernel.data.is_dir()


def test_events_reach_a_websocket_client(start_kernel: StartKernel) -> None:
    kernel = start_kernel()
    with connect(f"ws://127.0.0.1:{kernel.port}/api/v1/ws") as websocket:
        websocket.send(json.dumps(subscribe_request()))
        assert json.loads(websocket.recv(timeout=5))["result"]["reload"] is False
        kernel.call("kernel.ping", {"message": "hello"})
        event = json.loads(websocket.recv(timeout=5))

    assert event["params"]["payload"] == {"message": "hello"}


def rpc_request(method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def subscribe_request() -> dict[str, Any]:
    return rpc_request("kernel.subscribe", {"topics": ["kernel.ping"]})


def test_a_websocket_client_that_never_reads_is_closed_with_a_reason(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel()
    silent = SilentWebSocket(kernel.port)
    silent.send(subscribe_request())
    big = "x" * 65536
    before = kernel.memory()
    with connect(f"ws://127.0.0.1:{kernel.port}/api/v1/ws") as reading:
        reading.send(json.dumps(subscribe_request()))
        json.loads(reading.recv(timeout=5))
        for _ in range(QUEUE + 300):
            kernel.call("kernel.ping", {"message": big})
            assert json.loads(reading.recv(timeout=5))["params"]["payload"]["message"] == big
    grown = kernel.memory() - before
    close_frame = b"\x88" + bytes([len(TOO_SLOW) + 2]) + struct.pack(">H", 1008) + TOO_SLOW
    received = silent.read_until(close_frame)

    assert received.endswith(close_frame)
    assert len(received) < (QUEUE + 300) * len(big) / 2
    assert grown < MEMORY_BOUND, f"the kernel grew by {grown} bytes"


MEMORY_BOUND = 16 * 1024 * 1024
"""The kept history (HISTORY_SIZE) and socket buffers, with room; the test publishes 36 MiB."""

TOO_SLOW = f"too slow: {QUEUE} messages were waiting".encode()


def test_the_kernel_starts_with_a_broken_plugin_and_lists_it_as_failed(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    broken = tmp_path / "data" / "plugins" / "broken"
    broken.mkdir(parents=True)
    (broken / "plugin.toml").write_text("id = [")
    kernel = start_kernel()

    plugins = kernel.call("kernel.plugins.list")["result"]["plugins"]
    states = {plugin["id"]: plugin["state"] for plugin in plugins}
    assert states == {"basic-agents": "enabled", "local-place": "enabled", "broken": "failed"}


def test_settings_are_part_of_the_api_and_reading_them_writes_nothing(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel()

    listed = kernel.call("kernel.settings.list")["result"]["settings"]
    assert [(s["key"], s["value"]) for s in listed] == [
        ("kernel.prices", ""),
        ("basic-agents.enabled", True),
        ("local-place.enabled", True),
    ]
    assert kernel.call("kernel.settings.get", {"key": "kernel.nothing"})["error"]["data"] == {
        "key": "kernel.nothing"
    }
    kernel.stop()
    assert entries_under(kernel.data) == set()


def test_the_kernel_log_holds_no_websocket_message(start_kernel: StartKernel) -> None:
    kernel = start_kernel()
    placeholder = "test-only-placeholder-secret-log"
    with connect(f"ws://127.0.0.1:{kernel.port}/api/v1/ws") as websocket:
        websocket.send(json.dumps(subscribe_request()))
        json.loads(websocket.recv(timeout=5))
        websocket.send(json.dumps(rpc_request("kernel.ping", {"message": placeholder})))
        received = {json.loads(websocket.recv(timeout=5)).get("method") for _ in range(2)}
        assert received == {None, "kernel.event"}
        refused = {"key": "basic-agents.enabled", "value": placeholder}
        websocket.send(json.dumps(rpc_request("kernel.settings.set", refused)))
        assert json.loads(websocket.recv(timeout=5))["error"]["message"] == "Invalid value"
    kernel.stop()

    log = kernel.log.read_text()
    assert "Uvicorn running" in log
    assert placeholder not in log
