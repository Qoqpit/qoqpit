"""Use a stand-in Podman to check the local runtime and image prerequisites."""

import json
import os
import re
import sys
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.kernel.podman_runtime import (
    AS_ROOT,
    DEFAULT_IMAGE,
    INSTALL_PODMAN,
    MACHINE_NOT_STARTING,
    NOT_STARTING,
    installed_images,
    require_image,
)


@pytest.fixture
def podman_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    podman = tmp_path / "podman"
    log = tmp_path / "podman-commands"
    podman.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        f"with open({str(log)!r}, 'a') as log:\n"
        "    log.write(json.dumps(args) + '\\n')\n"
        "if os.environ.get('QOQPIT_PODMAN_MACHINE') == '1':\n"
        "    assert '--remote=false' not in args\n"
        "    args = ['--remote=false', *args]\n"
        "assert args[0] == '--remote=false'\n"
        "if args[1:3] == ['images', '--format']:\n"
        "    sys.exit(int(os.environ.get('STAND_IN_IMAGES_STATUS', '0')))\n"
        "if args[1:] == ['info', '--format', '{{.Host.Security.Rootless}}']:\n"
        "    print(os.environ.get('STAND_IN_INFO', 'true'))\n"
        "    print('untrusted Podman diagnostic', file=sys.stderr)\n"
        "    sys.exit(int(os.environ.get('STAND_IN_INFO_STATUS', '0')))\n"
        "assert args[1:4] == ['image', 'exists', '--'] and len(args) == 5\n"
        "sys.exit(int(os.environ.get('STAND_IN_IMAGE_STATUS', '0')))\n"
    )
    podman.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    return log


@pytest.mark.anyio
async def test_checks_local_storage_without_building_or_pulling(podman_cli: Path) -> None:
    image = "localhost/my-session:qa"
    await require_image(image)
    recorded = await anyio.Path(podman_cli).read_text()
    assert [json.loads(line) for line in recorded.splitlines()] == [
        ["--remote=false", "info", "--format", "{{.Host.Security.Rootless}}"],
        ["--remote=false", "image", "exists", "--", image],
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("variables", "message", "calls"),
    [
        ({"STAND_IN_INFO": "false"}, AS_ROOT, 1),
        ({"STAND_IN_INFO": "wrong"}, NOT_STARTING, 1),
        ({"STAND_IN_INFO_STATUS": "125"}, NOT_STARTING, 1),
        ({"STAND_IN_IMAGE_STATUS": "1"}, "podman build", 2),
        ({"STAND_IN_IMAGE_STATUS": "125"}, "Podman could not read its images", 2),
    ],
)
async def test_each_preflight_refusal_stops_before_creating_resources(
    podman_cli: Path,
    monkeypatch: pytest.MonkeyPatch,
    variables: dict[str, str],
    message: str,
    calls: int,
) -> None:
    for key, value in variables.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(PlaceUnreachableError, match=re.escape(message)) as refused:
        await require_image(DEFAULT_IMAGE)
    assert "untrusted Podman diagnostic" not in str(refused.value)
    assert len((await anyio.Path(podman_cli).read_text()).splitlines()) == calls


@pytest.mark.anyio
async def test_missing_podman(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", os.fspath(tmp_path))
    with pytest.raises(PlaceUnreachableError, match=re.escape(INSTALL_PODMAN)):
        await require_image(DEFAULT_IMAGE)


@pytest.mark.anyio
async def test_on_a_podman_machine_podman_is_asked_as_its_client_and_its_hints_say_so(
    podman_cli: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QOQPIT_PODMAN_MACHINE", "1")
    image = "localhost/my-session:qa"
    await require_image(image)
    recorded = await anyio.Path(podman_cli).read_text()
    assert [json.loads(line) for line in recorded.splitlines()] == [
        ["info", "--format", "{{.Host.Security.Rootless}}"],
        ["image", "exists", "--", image],
    ]
    monkeypatch.setenv("STAND_IN_INFO_STATUS", "125")
    with pytest.raises(PlaceUnreachableError, match=re.escape(MACHINE_NOT_STARTING)):
        await require_image(image)
    monkeypatch.setenv("STAND_IN_IMAGES_STATUS", "125")
    with pytest.raises(PlaceUnreachableError) as refused:
        await installed_images()
    assert "`podman images`" in str(refused.value)
    assert "--remote=false" not in str(refused.value)
