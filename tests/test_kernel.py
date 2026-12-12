import json
import signal
import socket
import urllib.request
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from websockets.sync.client import connect

from tests.kernel import StartKernel, free_port, wait_until_listening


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


def test_free_port_retries_ports_the_browser_blocks() -> None:
    with mock.patch.object(socket, "create_server") as create_server:
        listener = create_server.return_value.__enter__.return_value
        listener.getsockname.side_effect = [("127.0.0.1", port) for port in (4045, 10080, 4046)]
        port = free_port()

    assert port == 4046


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


def test_one_kernel_can_write_a_data_folder_and_a_new_one_can_take_over(
    start_kernel: StartKernel,
) -> None:
    first = start_kernel()
    theme = {"key": "kernel.theme"}
    assert first.call("kernel.settings.set", theme | {"value": "dark"})["result"]["value"] == "dark"

    second = start_kernel(wait=False)
    try:
        wait_until_listening(second)
    except RuntimeError:
        assert second.process.wait(timeout=10) == 1
    else:
        value = second.call("kernel.settings.set", theme | {"value": "light"})["result"]["value"]
        pytest.fail(f"The second kernel accepted a write to the same data folder: {value!r}")
    refusal = second.log.read_text()
    assert "already in use" in refusal
    assert str(first.data) in refusal
    assert f"PID {first.process.pid}" in refusal

    assert (
        first.call("kernel.settings.set", theme | {"value": "light"})["result"]["value"] == "light"
    )
    assert first.stop(signal.SIGKILL) == -signal.SIGKILL
    restarted = start_kernel()
    assert restarted.call("kernel.settings.get", theme)["result"]["value"] == "light"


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


def test_the_kernel_starts_with_a_broken_plugin_and_lists_it_as_failed(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    broken = tmp_path / "data" / "plugins" / "broken"
    broken.mkdir(parents=True)
    (broken / "plugin.toml").write_text("id = [")
    kernel = start_kernel()

    plugins = kernel.call("kernel.plugins.list")["result"]["plugins"]
    states = {plugin["id"]: plugin["state"] for plugin in plugins}
    assert states == {
        "analyst": "enabled",
        "basic-agents": "enabled",
        "claude-code": "enabled",
        "codex": "enabled",
        "container-place": "enabled",
        "copilot": "enabled",
        "endpoint-source": "enabled",
        "git-copy": "enabled",
        "local-place": "enabled",
        "local-voice": "enabled",
        "ona-place": "enabled",
        "place-state": "enabled",
        "ssh-place": "enabled",
        "tasks": "enabled",
        "broken": "failed",
    }


def test_settings_are_part_of_the_api_and_reading_them_writes_nothing(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel()
    initial_entries = entries_under(kernel.data)

    listed = kernel.call("kernel.settings.list")["result"]["settings"]
    assert [(s["key"], s["value"]) for s in listed] == [
        ("kernel.sessions.source", "own"),
        ("kernel.sessions.model", ""),
        ("kernel.carryCredentials", True),
        ("kernel.sessions.defaults", "{}"),
        ("kernel.sessions.harness", ""),
        ("kernel.sessions.place", ""),
        ("kernel.sessions.folder", ""),
        ("kernel.sessions.worktree", "repository"),
        ("kernel.sessions.proot", False),
        ("kernel.prices", ""),
        ("kernel.sessions.autoResume", True),
        ("kernel.sessions.autoName", True),
        ("kernel.messageQueueLimit", 100),
        ("kernel.messageRetentionDays", 7),
        ("kernel.messageLifetimeMinutes", 15),
        ("kernel.sessions.idleSleep", 60),
        ("kernel.noteTextSize", 0),
        ("kernel.pdfBrowser", ""),
        ("kernel.theme", "system"),
        ("kernel.textSize", 14),
        ("kernel.terminalCopyOnDrag", True),
        ("kernel.voice", True),
        ("kernel.voiceRate", 1.0),
        ("kernel.voiceListening", ""),
        ("kernel.voiceMode", "auto"),
        ("kernel.voicePause", 2.0),
        ("kernel.voiceTones", True),
        ("kernel.voiceProgress", True),
        ("kernel.voiceProgressEvery", 45),
        ("kernel.voiceSpeaker", "browser"),
        ("kernel.voiceWriter", "browser"),
        ("kernel.voiceSide", "man"),
        ("kernel.voicePicks", "{}"),
        ("kernel.voiceBrowserPicks", "{}"),
        ("kernel.voices", "{}"),
        ("kernel.voiceListener", "browser"),
        ("kernel.sessions.answerLength", "veryShort"),
        ("kernel.quickAnswers", True),
        ("kernel.sidebarSpending", True),
        ("kernel.spendingPeriod", "day"),
        ("analyst.enabled", True),
        ("basic-agents.enabled", True),
        ("claude-code.enabled", True),
        ("codex.enabled", True),
        ("container-place.enabled", True),
        ("container-place.image", "localhost/qoqpit-session:latest"),
        ("container-place.places", "[]"),
        ("copilot.enabled", True),
        ("copilot.approve", True),
        ("copilot.approveLeft", "[]"),
        ("endpoint-source.enabled", True),
        ("endpoint-source.kind", ""),
        ("endpoint-source.address", ""),
        ("endpoint-source.key", None),
        ("endpoint-source.harnesses", ""),
        ("endpoint-source.models", ""),
        ("endpoint-source.addressVariable", ""),
        ("endpoint-source.keyVariable", ""),
        ("git-copy.enabled", True),
        ("git-copy.repository", ""),
        ("local-place.enabled", True),
        ("local-voice.enabled", True),
        ("ona-place.enabled", True),
        ("ona-place.environmentIds", "[]"),
        ("ona-place.config", ""),
        ("ona-place.context", ""),
        ("ona-place.kernelMachineId", ""),
        ("ona-place.keepAwake", True),
        ("ona-place.letGoAfter", 15),
        ("ona-place.keepKernelAwake", True),
        ("place-state.enabled", True),
        ("place-state.diskLimit", 90),
        ("place-state.memoryLimit", 90),
        ("place-state.sidebarDisk", True),
        ("place-state.sidebarMemory", True),
        ("place-state.sidebarCpu", True),
        ("ssh-place.enabled", True),
        ("ssh-place.hosts", "[]"),
        ("tasks.enabled", True),
        ("tasks.repositories", ""),
        ("tasks.agentKind", "helpful-assistant"),
        ("tasks.place", "local"),
        ("tasks.harness", ""),
        ("tasks.maxWorking", 3),
    ]
    assert kernel.call("kernel.settings.get", {"key": "kernel.nothing"})["error"]["data"] == {
        "key": "kernel.nothing"
    }
    kernel.stop()
    assert entries_under(kernel.data) == initial_entries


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
