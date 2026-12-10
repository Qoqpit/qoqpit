"""Copilot's model catalog read, cancelled as a stopping kernel cancels its plugin job, again at
each await, still ends and collects the CLI's process: none is left for a later test's garbage
collection to report."""

import os
import runpy
import sys
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.plugins import BUILT_IN

pytestmark = pytest.mark.anyio
CATALOG = runpy.run_path(str(BUILT_IN / "copilot" / "catalog.py"))


async def test_a_cancelled_catalog_read_collects_the_process(tmp_path: Path) -> None:
    program = tmp_path / "copilot"
    started = tmp_path / "catalog-pid"
    program.write_text(
        f"#!{sys.executable}\n"
        "import os, time\n"
        "from pathlib import Path\n"
        f"Path({str(started)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(30)\n"
    )
    program.chmod(0o700)

    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(CATALOG["read_models"], str(program), dict(os.environ))
            while not started.exists():  # noqa: ASYNC110 - the program says it runs in a file
                await anyio.sleep(0.02)
            tasks.cancel_scope.cancel()
    with pytest.raises(ProcessLookupError):
        os.kill(int(started.read_text()), 0)
