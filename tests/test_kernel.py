import signal
import socket
from importlib.metadata import version
from pathlib import Path

import pytest

from tests.kernel import StartKernel


def outward_address() -> str | None:
    """This computer's non-loopback address, found without sending a packet."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return None
        address: str = probe.getsockname()[0]
    return None if address.startswith("127.") else address


def test_version_request_answers_with_name_and_version(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel()

    assert kernel.get("/version") == {"name": "qoqpit", "version": version("qoqpit")}


def test_port_can_come_from_the_environment(start_kernel: StartKernel) -> None:
    kernel = start_kernel(port_variable=True)

    assert kernel.get("/version")["name"] == "qoqpit"


def test_listens_on_loopback_only(start_kernel: StartKernel) -> None:
    address = outward_address()
    if address is None:
        pytest.skip("this computer has no non-loopback interface")
    kernel = start_kernel()

    with pytest.raises(ConnectionRefusedError):
        socket.create_connection((address, kernel.port), timeout=5).close()
    assert kernel.get("/version")["name"] == "qoqpit"


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_stops_cleanly_on_a_signal(start_kernel: StartKernel, signum: int) -> None:
    kernel = start_kernel()
    kernel.get("/version")

    assert kernel.stop(signum) == 0


def entries_under(root: Path) -> set[Path]:
    return set(root.rglob("*"))


def test_writes_nothing_outside_the_data_directory(
    start_kernel: StartKernel, tmp_path: Path
) -> None:
    kernel = start_kernel()
    kernel.get("/version")
    kernel.stop()

    outside = {
        path for path in entries_under(tmp_path) if not path.is_relative_to(kernel.data)
    }
    assert kernel.data.is_dir()
    assert outside == {kernel.home, tmp_path / "work"}


def test_data_directory_defaults_to_the_home_directory(
    start_kernel: StartKernel,
) -> None:
    kernel = start_kernel(data_variable=False)
    kernel.stop()

    assert kernel.data == kernel.home / ".qoqpit"
    assert kernel.data.is_dir()
