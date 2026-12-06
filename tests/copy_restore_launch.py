"""Exercise the normal CLI with test-only process interruptions."""

import os
import signal
import sys
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from qoqpit.kernel import copy_restore, data_copy
from qoqpit.kernel.cli import main
from qoqpit.kernel.copy_state import CopyState


def launch(mode: str, arguments: list[str]) -> int:
    install = copy_restore._install  # noqa: SLF001 - interrupt at the actual installation boundary
    record = data_copy.DataCopy._record  # noqa: SLF001 - interrupt between Git and the local acknowledgement
    discard = copy_restore._discard_completed  # noqa: SLF001 - interrupt after the completed journal is renamed

    def interrupt_install(data: Path, name: PurePosixPath, saved: Path) -> None:
        install(data, name, saved)
        os.kill(os.getpid(), signal.SIGKILL)

    def interrupt_cleanup(work: Path) -> None:
        if work.exists():
            os.kill(os.getpid(), signal.SIGKILL)
        discard(work)

    async def interrupt_after_push(
        worker: data_copy.DataCopy, data: Path, state: CopyState
    ) -> None:
        if state.destinations and all(item.pending is None for item in state.destinations.values()):
            os.kill(os.getpid(), signal.SIGKILL)
        await record(worker, data, state)

    with patch.object(data_copy, "DELAY", 0.2):
        if mode == "interrupt-install":
            with patch.object(copy_restore, "_install", interrupt_install):
                return main(arguments)
        if mode == "interrupt-cleanup":
            with patch.object(copy_restore, "_discard_completed", interrupt_cleanup):
                return main(arguments)
        if mode == "interrupt-push":
            with patch.object(data_copy.DataCopy, "_record", interrupt_after_push):
                return main(arguments)
        return main(arguments)


if __name__ == "__main__":
    sys.exit(launch(sys.argv[1], sys.argv[2:]))
