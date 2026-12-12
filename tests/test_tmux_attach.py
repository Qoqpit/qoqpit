"""Terminals that join and leave together leave the tmux server alive."""

import subprocess
import sys
import tempfile
import textwrap

# The load runs in an interpreter of its own, as the worker does: a test run is too big a
# process to start clients fast enough for them to meet.
LOAD = textwrap.dedent("""
    import asyncio, sys
    from pathlib import Path
    from qoqpit.remote.ssh_place import Worker

    SPEC = {"command": ["sleep", "600"], "folder": None, "environment": {},
            "width": 80, "height": 24}

    async def main():
        worker = Worker(Path(sys.argv[1]), sys.argv[1])

        async def come_and_go(name):
            for turn in range(100):
                await worker.action("attach", [f"{name}-{turn}", name])
                await worker.action("detach", [f"{name}-{turn}"])

        names = [f"s{number}" for number in range(6)]
        for name in names:
            await worker.action("start", [{**SPEC, "name": name}])
        server = await worker.tmux("display-message", "-p", "#{pid}")
        try:
            await asyncio.gather(*(come_and_go(name) for name in names))
            assert await worker.tmux("display-message", "-p", "#{pid}") == server
            await worker.action("attach", ["last", "s0"])
            assert await worker.action("output", ["last"])
        finally:
            await worker.close()
            await worker.tmux("kill-server")

    asyncio.run(main())
""")


def test_terminals_joining_as_others_leave_keep_the_server() -> None:
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:  # A short path for the socket.
        done = subprocess.run(
            [sys.executable, "-c", LOAD, folder],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode == 0, done.stderr[-2000:]
