"""Verify the runtime on a real rootless Podman setup when requested: Linux's own, or macOS's
`podman machine`."""

import json
import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel.container_mounts import Bind
from qoqpit.kernel.container_runtime import SessionContainer
from qoqpit.kernel.container_worker import ContainerWorker
from qoqpit.kernel.podman_runtime import DEFAULT_IMAGE, require_image
from tests.container_git import Checkout, run


@pytest.mark.anyio
async def test_real_rootless_podman_session_runtime(tmp_path: Path) -> None:
    await require_real_podman()
    worktree = tmp_path / "worktree"
    await anyio.Path(worktree).mkdir()
    outside = tmp_path / "sibling"
    await anyio.Path(outside).write_text("outside the bind")
    session = SessionContainer(uuid4().hex, "test")
    container = await session.create(DEFAULT_IMAGE, worktree, [Bind(worktree, worktree)])
    worker = ContainerWorker(container, str(worktree))
    try:
        probe = await worker.run(
            [
                "python3",
                "-I",
                "-c",
                (
                    "import json, os, sys\n"
                    "from pathlib import Path\n"
                    "status = dict(line.split(':', 1) for line in "
                    "Path('/proc/self/status').read_text().splitlines())\n"
                    "Path('owned').touch()\n"
                    "print(json.dumps([os.getuid(), int(status['CapEff'], 16), "
                    "int(status['NoNewPrivs']), Path(sys.argv[1]).exists()]))"
                ),
                str(outside),
            ],
            4,
        )
        assert probe.exit_code == 0
        assert json.loads(probe.stdout) == [1000, 0, 1, False]
        assert (await anyio.Path(worktree / "owned").stat()).st_uid == os.getuid()
    finally:
        try:
            await worker.close()
        finally:
            await session.remove()
    assert await session.find("container") is None
    assert await session.find("network") is None


async def require_real_podman() -> None:
    if sys.platform not in ("linux", "darwin") or shutil.which("podman") is None:
        pytest.skip("Podman on Linux or macOS is unavailable")
    if os.environ.get("QOQPIT_TEST_REAL_PODMAN") != "1":
        pytest.skip("set QOQPIT_TEST_REAL_PODMAN=1 after building the session image")
    os.environ.pop("QOQPIT_PODMAN_MACHINE", None)
    await require_image(DEFAULT_IMAGE)


@pytest.mark.anyio
async def test_real_rootless_podman_publishes_two_commits(tmp_path: Path) -> None:
    await require_real_podman()
    checkout = Checkout.create(tmp_path)
    session = SessionContainer(uuid4().hex, "git")
    try:
        async with session.open_worktree(DEFAULT_IMAGE, checkout.sync) as container:
            worker = ContainerWorker(container, str(checkout.folder))
            try:
                for text in ("first agent commit", "second agent commit"):
                    (checkout.folder / "agent").write_text(text)
                    await container_git(worker, "add", "--", "agent")
                    await container_git(
                        worker,
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=test@example.invalid",
                        "commit",
                        "-qm",
                        text,
                    )
                    tip = await container_git(worker, "rev-parse", "HEAD")
                    assert checkout.host_tip() == tip
                    assert run(checkout.repo, "show", f"{tip}:agent") == text
                    assert await container_git(worker, "show", "HEAD:agent") == text
                    assert await session.find("container") == container
            finally:
                await worker.close()
    finally:
        await session.remove()
    assert await session.find("container") is None
    assert await session.find("network") is None


async def container_git(worker: ContainerWorker, *args: str) -> str:
    result = await worker.run(["git", *args], 20)
    assert result.exit_code == 0, result.stderr
    assert not result.stderr, result.stderr
    return result.stdout.decode().strip()
