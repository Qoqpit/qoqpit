"""Exercise Podman's local session-resource boundary with a stateful CLI stand-in."""

import csv
import json
import os
import socket
import sys
from pathlib import Path, PurePath

import anyio
import pytest

from qoqpit.kernel.container_mounts import Bind
from qoqpit.kernel.container_runtime import SessionContainer, sweep
from qoqpit.kernel.places import PlaceError, TerminalExistsError
from qoqpit.kernel.podman_runtime import DEFAULT_IMAGE
from tests.container_git import Checkout, run


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = Path(__file__).with_name("podman_session_cli.py")
    cli = tmp_path / "podman"
    cli.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"command = [sys.executable, {str(script)!r}, {str(tmp_path)!r}, *sys.argv[1:]]\n"
        "os.execv(sys.executable, command)\n"
    )
    cli.chmod(0o700)
    (tmp_path / "resources").write_text("{}")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


@pytest.mark.anyio
async def test_creates_a_rootless_session_and_removes_only_its_resources(stand_in: Path) -> None:
    directory = stand_in / "work, tree"
    await anyio.Path(directory).mkdir()
    session = SessionContainer("owner", "example")
    assert await session.create(DEFAULT_IMAGE, directory, [Bind(directory, directory)]) == "a" * 64
    recovered = SessionContainer("owner", "example")
    assert await recovered.find("container") == "a" * 64
    assert await recovered.find("network") == "b" * 64
    await recovered.remove()
    await recovered.remove()
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"

    commands = (await anyio.Path(stand_in / "commands").read_text()).splitlines()
    network, container = (json.loads(commands[i]) for i in (4, 5))
    assert "--opt=isolate=true" in network
    assert {
        "--default-mounts-file=/dev/null",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--userns=keep-id:uid=1000,gid=1000",
        "--user=1000:1000",
        "--network=qoqpit-owner-example",
        "--http-proxy=false",
        "--pull=never",
        f"--workdir={directory}",
    } <= set(container)
    mounts = [arg.removeprefix("--mount=") for arg in container if arg.startswith("--mount=")]
    assert list(csv.reader(mounts)) == [
        [
            "type=bind",
            f"source={directory}",
            f"target={directory}",
            "bind-nonrecursive",
            "bind-propagation=private",
            "rw",
        ]
    ]


@pytest.mark.anyio
async def test_on_a_podman_machine_the_session_is_made_without_the_local_engines_options(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QOQPIT_PODMAN_MACHINE", "1")
    directory = stand_in / "worktree"
    await anyio.Path(directory).mkdir()
    session = SessionContainer("owner", "example")
    assert await session.create(DEFAULT_IMAGE, directory, [Bind(directory, directory)]) == "a" * 64
    await session.remove()
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"

    commands = (await anyio.Path(stand_in / "machine-commands").read_text()).splitlines()
    container = next(json.loads(line) for line in commands if '"create", "--name=' in line)
    assert {
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--userns=keep-id:uid=1000,gid=1000",
        "--network=qoqpit-owner-example",
    } <= set(container)
    assert ["network", "rm", "--", "b" * 64] in [json.loads(line) for line in commands]


@pytest.mark.anyio
async def test_cleans_partial_create(stand_in: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STAND_IN_FAIL_START", "1")
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match="could not start"):
        await session.create(DEFAULT_IMAGE, stand_in, [])
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"


@pytest.mark.anyio
async def test_sweep_keeps_live_sessions_and_does_not_consider_unmarked_resources(
    stand_in: Path,
) -> None:
    session = SessionContainer("owner", "example")
    await session.create(DEFAULT_IMAGE, stand_in, [])
    assert await sweep("owner", {"example"}) == {}
    assert await session.find("container") is not None
    assert await sweep("owner", set()) == {}
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"
    assert "qoqpit-owner-unmarked" not in await anyio.Path(stand_in / "commands").read_text()


@pytest.mark.anyio
async def test_refuses_unexpected_engine_mount_before_start(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAND_IN_EXTRA_MOUNT", "1")
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match="unexpected mount"):
        await session.create(DEFAULT_IMAGE, stand_in, [])
    commands = (await anyio.Path(stand_in / "commands").read_text()).splitlines()
    assert all("start" not in json.loads(command) for command in commands)
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"


@pytest.mark.anyio
async def test_ownership_collision_leaves_the_foreign_network(stand_in: Path) -> None:
    resource = json.dumps({"network": {"id": "b" * 64, "labels": {"unrelated": "owner"}}})
    file = anyio.Path(stand_in / "resources")
    await file.write_text(resource)
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match="belongs to someone else"):
        await session.create(DEFAULT_IMAGE, stand_in, [])
    with pytest.raises(PlaceError, match="belongs to someone else"):
        await session.remove()
    assert json.loads(await file.read_text()) == json.loads(resource)


@pytest.fixture
def binding(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("bind")
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(os.fspath(folder / "service.sock"))
    return folder


@pytest.mark.anyio
@pytest.mark.parametrize("direct", [True, False])
async def test_refuses_socket_sources_before_resource_creation(
    stand_in: Path, binding: Path, *, direct: bool
) -> None:
    source = binding / "service.sock" if direct else binding
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match="host socket"):
        await session.create(DEFAULT_IMAGE, stand_in, [Bind(source, source)])
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"


@pytest.mark.anyio
async def test_reopens_a_container_with_the_private_git_checkout(stand_in: Path) -> None:
    checkout = Checkout.create(stand_in)
    original_gitfile = (checkout.folder / ".git").read_text()
    session = SessionContainer("owner", "example")
    try:
        async with session.open_worktree(DEFAULT_IMAGE, checkout.sync) as original:
            assert original == "a" * 64
            resource = json.loads((stand_in / "resources").read_text())["container"]
            assert [(Path(m["Source"]).name, m["RW"]) for m in resource["Mounts"]] == [
                ("linked", True),
                ("gitfile", False),
                ("git", True),
                ("outbox", True),
                ("receipts", False),
            ]
        async with session.open_worktree(DEFAULT_IMAGE, checkout.sync) as reopened:
            assert reopened == original
            (checkout.folder / "agent").write_text("reopened commit")
            checkout.guest("add", "--", "agent")
            result = await anyio.to_thread.run_sync(checkout.guest, "commit", "-qm", "reopened")
            assert not result.stderr
            assert run(checkout.repo, "show", f"{checkout.host_tip()}:agent") == "reopened commit"
            assert (checkout.folder / ".git").read_text() == original_gitfile
    finally:
        await session.remove()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("operation", "reason"),
    [
        ("network.create", "create the session's isolated network"),
        ("container.create", "create the session's container"),
        ("container.mounts", "verify the session's mount list"),
    ],
)
async def test_a_failed_create_removes_any_resources_it_created(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch, operation: str, reason: str
) -> None:
    monkeypatch.setenv("STAND_IN_FAIL_CALL", operation)
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match=reason):
        await session.create(DEFAULT_IMAGE, stand_in, [])
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"


@pytest.mark.anyio
async def test_a_failed_cleanup_is_reported_and_the_sweeper_retries_it(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAND_IN_FAIL_START", "1")
    monkeypatch.setenv("STAND_IN_FAIL_CALL", "network.rm")
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match=r"could not start.*could not remove"):
        await session.create(DEFAULT_IMAGE, stand_in, [])
    assert await session.find("container") is None
    assert await session.find("network") == "b" * 64
    assert await sweep("owner", set()) == {
        "example": "Podman could not remove the session's network."
    }

    monkeypatch.delenv("STAND_IN_FAIL_CALL")
    assert await sweep("owner", set()) == {}
    assert await session.find("network") is None
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"


@pytest.mark.anyio
async def test_duplicate_start_keeps_the_existing_container(stand_in: Path) -> None:
    session = SessionContainer("owner", "example")
    original = await session.create(DEFAULT_IMAGE, stand_in, [])
    try:
        with pytest.raises(TerminalExistsError):
            await session.create(DEFAULT_IMAGE, stand_in, [])
        assert await session.find("container") == original
    finally:
        await session.remove()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("operation", "reason"),
    [
        ("container.exists", "could not check the session's container"),
        ("container.inspect", "could not inspect the session's container"),
        ("container.ls", "could not list the marked container resources"),
    ],
)
async def test_a_failed_inventory_query_cannot_authorize_removal(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch, operation: str, reason: str
) -> None:
    session = SessionContainer("owner", "example")
    await session.create(DEFAULT_IMAGE, stand_in, [])
    try:
        original = (stand_in / "resources").read_bytes()
        monkeypatch.setenv("STAND_IN_FAIL_CALL", operation)
        cleanup = sweep("owner", set()) if operation == "container.ls" else session.remove()
        with pytest.raises(PlaceError, match=reason):
            await cleanup
        assert (stand_in / "resources").read_bytes() == original
    finally:
        monkeypatch.delenv("STAND_IN_FAIL_CALL")
        await session.remove()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("operation", "reason"),
    [
        ("container.inspect", "invalid session container"),
        ("container.ls", "invalid list of marked container"),
        ("container.mounts", "invalid session mount list"),
    ],
)
async def test_a_malformed_podman_reply_is_refused(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch, operation: str, reason: str
) -> None:
    session = SessionContainer("owner", "example")
    monkeypatch.setenv("STAND_IN_INVALID_REPLY", operation)
    if operation == "container.ls":
        with pytest.raises(PlaceError, match=reason):
            await sweep("owner", set())
    elif operation == "container.mounts":
        with pytest.raises(PlaceError, match=reason):
            await session.create(DEFAULT_IMAGE, stand_in, [])
        assert await anyio.Path(stand_in / "resources").read_text() == "{}"
    else:
        await session.create(DEFAULT_IMAGE, stand_in, [])
        try:
            with pytest.raises(PlaceError, match=reason):
                await session.find("container")
        finally:
            monkeypatch.delenv("STAND_IN_INVALID_REPLY")
            await session.remove()


@pytest.mark.anyio
async def test_a_container_removal_failure_keeps_its_network_for_retry(
    stand_in: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = SessionContainer("owner", "example")
    original = await session.create(DEFAULT_IMAGE, stand_in, [])
    monkeypatch.setenv("STAND_IN_FAIL_CALL", "container.rm")
    with pytest.raises(PlaceError, match="could not remove the session's container"):
        await session.remove()
    assert await session.find("container") == original
    assert await session.find("network") == "b" * 64

    monkeypatch.delenv("STAND_IN_FAIL_CALL")
    assert await sweep("owner", set()) == {}
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"


@pytest.mark.anyio
async def test_podman_cannot_authorize_removal_with_a_malformed_container_id(
    stand_in: Path,
) -> None:
    session = SessionContainer("owner", "example")
    await session.create(DEFAULT_IMAGE, stand_in, [])
    file = anyio.Path(stand_in / "resources")
    original = await file.read_bytes()
    reported = json.loads(original)
    reported["container"]["Id"] = "not-a-container-id"
    await file.write_text(json.dumps(reported))
    try:
        with pytest.raises(PlaceError, match="invalid session container ID"):
            await session.remove()
        assert json.loads(await file.read_bytes()) == reported
    finally:
        await file.write_bytes(original)
        await session.remove()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("relative-target", "specific absolute target"),
        ("root-target", "specific absolute target"),
        ("ancestor-target", "specific absolute target"),
        ("symlink-source", "canonical, absolute mount source"),
        ("missing-source", "mount source could not be verified"),
        ("special-source", "special file"),
    ],
)
async def test_an_unsafe_bind_is_refused_before_podman_creates_resources(
    stand_in: Path, case: str, reason: str
) -> None:
    source = stand_in / "source"
    target = PurePath("/work")
    if case == "symlink-source":
        source.symlink_to(stand_in)
    elif case == "special-source":
        os.mkfifo(source)
    elif case != "missing-source":
        source.mkdir()
        target = {
            "relative-target": PurePath("work"),
            "root-target": PurePath("/"),
            "ancestor-target": PurePath("/work/../outside"),
        }[case]
    session = SessionContainer("owner", "example")
    with pytest.raises(PlaceError, match=reason):
        await session.create(DEFAULT_IMAGE, stand_in, [Bind(source, target)])
    assert await anyio.Path(stand_in / "resources").read_text() == "{}"
