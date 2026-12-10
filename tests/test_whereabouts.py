"""Where the running kernel is: its code, Python, data folder, log and address, as an agent
that looks after Qoqpit learns them from the kernel itself."""

import os
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import pytest

import qoqpit
from qoqpit.kernel.core import Kernel
from tests.kernel import StartKernel

pytestmark = pytest.mark.anyio

CODE = Path(qoqpit.__file__).parent
CHECKOUT = Path(__file__).parents[1]


async def test_a_kernel_in_this_process_says_where_it_runs(tmp_path: Path) -> None:
    before = datetime.now(UTC)
    kernel = Kernel(tmp_path)
    await kernel.start()

    found = await kernel.call("kernel.whereabouts")

    assert found["code"] == str(CODE)
    assert found["repository"] == str(CHECKOUT)
    assert found["python"] == sys.executable
    assert found["data"] == str(tmp_path)
    assert found["pid"] == os.getpid()
    assert found["version"] == version("qoqpit")
    assert before <= datetime.fromisoformat(found["started"]) <= datetime.now(UTC)
    assert found["api"] is None


async def test_a_kernel_in_memory_has_no_data_folder() -> None:
    kernel = Kernel()
    await kernel.start()

    assert (await kernel.call("kernel.whereabouts"))["data"] is None


def test_a_served_kernel_names_its_log_and_its_address(start_kernel: StartKernel) -> None:
    kernel = start_kernel()

    found = kernel.call("kernel.whereabouts")["result"]

    assert found["log"] == str(kernel.log.resolve())
    assert found["api"] == f"http://127.0.0.1:{kernel.port}/api/v1"
    assert found["data"] == str(kernel.data)
    assert found["pid"] == kernel.process.pid
    assert found["repository"] == str(CHECKOUT)
