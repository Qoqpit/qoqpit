"""A newly created Ona place can start a session using just its own package manager."""

import json
import shlex
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.ona_place import NEW, PROVIDER, OnaStandIn, admit_manually, configured
from tests.page import Opened, choose_agent, served, unfold_advanced
from tests.sessions import IN_A_TERMINAL, create, listed, refusal
from tests.ssh_place import script

pytestmark = pytest.mark.anyio


def blank_machine(data: Path) -> Path:
    home, tmux = data / "machine", shutil.which("tmux")
    assert tmux is not None
    tools = home / "bin"
    tools.mkdir(parents=True)
    (tools / "env").symlink_to("/usr/bin/env")
    script(tools / "id", "echo 0")
    script(
        tools / "apt-get",
        (
            'printf "%s\\n" "$*" >> "$HOME/packages.log"\n'
            'if [ "$1" = "-y" ]; then\n'
            '  test "$DEBIAN_FRONTEND" = noninteractive || exit 98\n'
            '  while [ -e "$HOME/hold-install" ]; do /bin/sleep 0.02; done\n'
            '  if [ -e "$HOME/broken-packages" ]; then echo fixture-error >&2; exit 1; fi\n'
            '  if [ ! -e "$HOME/keep-tools-missing" ]; then\n'
            f'    /bin/ln -sf {shlex.quote(sys.executable)} "$HOME/bin/python3"\n'
            f'    /bin/ln -sf {shlex.quote(tmux)} "$HOME/bin/tmux"\n'
            "  fi\n"
            "fi"
        ),
    )
    return home


def terminal_harness() -> FakeHarness:
    harness = FakeHarness(capabilities=IN_A_TERMINAL)
    harness.program = ("/bin/sleep", "60")
    return harness


def add_harness(kernel: Kernel) -> None:
    kernel.contributions.add(HARNESSES, "fake", terminal_harness())


async def new_machine(ona: OnaStandIn) -> str:
    machine = await ona.kernel.call(
        "kernel.places.create", {"provider": PROVIDER, "name": "Blank fixture"}
    )
    place: str = machine["id"]
    assert place == f"ona-{NEW}"
    ona.change(visible=True, phase="RUNNING")
    await ona.refresh()
    return place


async def first_session(kernel: Kernel, place: str, home: Path, *, installs: bool = True) -> None:
    session = await create(kernel, place=place, folder=str(home))
    try:
        assert session["terminal"]
        log = home / "packages.log"
        if installs:
            assert log.read_text().splitlines() == [
                "update",
                "-y --no-install-recommends install python3 tmux",
            ]
        else:
            assert not log.exists()
    finally:
        await kernel.call("kernel.sessions.end", {"id": session["id"]})


@pytest.mark.parametrize("restart", [False, True], ids=["first-connection", "after-kernel-restart"])
async def test_a_new_ona_machine_prepares_missing_tools_before_its_first_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, restart: bool
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home, data = blank_machine(ona.data), ona.data / "qoqpit"
        place = await new_machine(ona)
        if not restart:
            add_harness(ona.kernel)
            await first_session(ona.kernel, place, home)
    if restart:
        restarted = Kernel(data)
        async with restarted.running():
            add_harness(restarted)
            await first_session(restarted, place, home)


async def assert_not_installed(kernel: Kernel, id: str, home: Path) -> None:
    add_harness(kernel)
    failed = await refusal(
        kernel, "kernel.sessions.create", {"harness": "fake", "place": id, "folder": str(home)}
    )
    assert failed.code == REFUSED
    assert "python3 is not installed" in failed.data["reason"]
    assert not (home / "packages.log").exists()
    assert await listed(kernel) == []


async def test_a_manual_place_does_not_authorize_ona_package_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home = blank_machine(ona.data)
        ona.change(visible=True, name="Existing fixture", phase="RUNNING", desired="RUNNING")
        await admit_manually(ona.kernel, NEW)
        await ona.refresh()
        await assert_not_installed(ona.kernel, f"ona-{NEW}", home)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "different-fixture-user"),
        ("organizationId", "different-fixture-org"),
        ("host", "https://different.test.invalid"),
    ],
    ids=["account", "organization", "host"],
)
async def test_the_same_ona_id_under_a_different_identity_is_not_authorized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home, data = blank_machine(ona.data), ona.data / "qoqpit"
        place = await new_machine(ona)
        identity = json.loads(ona.config.read_text())
    ona.config.write_text(json.dumps({**identity, field: value}))
    restarted = Kernel(data)
    async with restarted.running():
        listing = await restarted.call("kernel.terminals.list")
        assert place not in {entry["id"] for entry in listing["places"]}
        await admit_manually(restarted, NEW)
        await restarted.call("kernel.plugins.disable", {"id": PROVIDER})
        await restarted.call("kernel.plugins.enable", {"id": PROVIDER})
        await assert_not_installed(restarted, place, home)


async def test_a_previously_created_machine_now_running_the_kernel_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home, data = blank_machine(ona.data), ona.data / "qoqpit"
        place = await new_machine(ona)
        await admit_manually(ona.kernel, NEW)
        ona.change(own=NEW, visible=False)
    monkeypatch.setenv("ONA_ENVIRONMENT_ID", NEW)
    restarted = Kernel(data)
    async with restarted.running():
        listing = await restarted.call("kernel.terminals.list")
        assert place not in {entry["id"] for entry in listing["places"]}
        assert not (home / "packages.log").exists()
    assert not any(args[:2] == ["environment", "ssh"] for args in ona.calls())


async def test_a_stopped_ona_machine_is_not_contacted_for_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home = blank_machine(ona.data)
        place = await new_machine(ona)
        ona.change(phase="STOPPED", desired="STOPPED")
        await ona.refresh()
        add_harness(ona.kernel)
        failed = await refusal(
            ona.kernel,
            "kernel.sessions.create",
            {"harness": "fake", "place": place, "folder": str(home)},
        )
        assert failed.code == REFUSED
        assert failed.data["reason"] == "the machine is stopped"
        assert not any(args[:3] == ["environment", "ssh", NEW] for args in ona.calls())
        assert not (home / "packages.log").exists()


async def test_an_ona_machine_with_both_tools_runs_no_package_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home, tmux = blank_machine(ona.data), shutil.which("tmux")
        assert tmux is not None
        (home / "bin/python3").symlink_to(sys.executable)
        (home / "bin/tmux").symlink_to(tmux)
        add_harness(ona.kernel)
        await first_session(ona.kernel, await new_machine(ona), home, installs=False)


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("no-manager", "The Ona machine does not have a supported package manager."),
        ("no-rights", "The Ona machine does not allow package installation without a password."),
        ("broken-packages", "The Ona machine's package manager failed to install Python or tmux."),
        (
            "keep-tools-missing",
            "The Ona machine still needs Python 3.11 or later and tmux after installation.",
        ),
    ],
)
async def test_preparation_refusal_stays_visible_and_does_not_repeat_the_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, reason: str
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home = blank_machine(ona.data)
        if failure == "no-manager":
            (home / "bin/apt-get").unlink()
        elif failure == "no-rights":
            script(home / "bin/id", "echo 1000")
            script(home / "bin/sudo", "echo must-not-leak >&2; exit 1")
        else:
            (home / failure).touch()
        place = await new_machine(ona)
        add_harness(ona.kernel)
        params = {"harness": "fake", "place": place, "folder": str(home)}
        failed = await refusal(ona.kernel, "kernel.sessions.create", params)
        launch_error = f"the agent did not start: {reason}"
        assert (failed.code, failed.data["reason"]) == (REFUSED, launch_error)
        assert await listed(ona.kernel) == []
        places = (await ona.kernel.call("kernel.terminals.list"))["places"]
        entry = next(item for item in places if item["id"] == place)
        assert (entry["reachable"], entry["reason"]) == (False, reason)
        repeated = await refusal(ona.kernel, "kernel.sessions.create", params)
        assert (repeated.code, repeated.data["reason"]) == (REFUSED, launch_error)
        assert sum(args[:3] == ["environment", "ssh", NEW] for args in ona.calls()) == 1


async def test_a_missing_creation_proof_keeps_the_package_manager_unused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home = blank_machine(ona.data)
        proof = ona.data / "qoqpit" / "plugin-data" / PROVIDER / "kept" / "created-machines.json"
        proof.parent.mkdir(parents=True, exist_ok=True)
        proof.write_bytes(b'{"damaged":')
        place = await new_machine(ona)
        await assert_not_installed(ona.kernel, place, home)
        assert proof.read_bytes() == b'{"damaged":'


async def test_an_explicit_stop_and_start_allow_the_next_preparation_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        home = blank_machine(ona.data)
        manager = home / "bin/apt-get"
        saved = manager.read_text()
        manager.unlink()
        place = await new_machine(ona)
        add_harness(ona.kernel)
        failed = await refusal(
            ona.kernel,
            "kernel.sessions.create",
            {"harness": "fake", "place": place, "folder": str(home)},
        )
        assert failed.data["reason"].endswith(
            "The Ona machine does not have a supported package manager."
        )
        # Restore the same stand-in without creating a second shebang.
        manager.write_text(saved)
        manager.chmod(0o700)
        ona.change(automatic=True)
        for action in ("stop", "start"):
            await ona.kernel.call(f"kernel.places.{action}", {"id": place})
            await ona.refresh()
        await ona.kernel.call("kernel.terminals.list")
        assert not (home / "packages.log").exists()
        await first_session(ona.kernel, place, home)


async def page_fixture(folder: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, str]:
    async with configured(folder, None, monkeypatch) as ona:
        return ona.data / "qoqpit", blank_machine(ona.data), await new_machine(ona)


@pytest.mark.parametrize("choose_folder", [True, False], ids=["on-start", "on-workspace-preview"])
def test_the_new_session_dialog_shows_ona_preparation_until_the_worker_is_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser: Browser, *, choose_folder: bool
) -> None:
    with ThreadPoolExecutor(max_workers=1) as setup:
        data, home, place = setup.submit(
            anyio.run, page_fixture, tmp_path / "ona", monkeypatch
        ).result()
    gate = home / "hold-install"
    gate.touch()
    with served(data, free_port(), terminal_harness()) as kernel:
        opened = Opened(browser.new_context(), kernel.address)
        page = opened.page
        try:
            page.click("#new-session")
            dialog = page.locator("#create-dialog")
            dialog.locator("[name=place]").select_option(place)
            choose_agent(dialog, "fake")
            if choose_folder:
                unfold_advanced(dialog)
                dialog.locator("[name=workspace]").select_option("folder")
            dialog.locator("[name=folder]").fill(str(home))
            dialog.locator("[name=name]").fill("Prepared session")
            start = dialog.get_by_role("button", name="Start")
            status = dialog.get_by_role("status")
            if choose_folder:
                start.click()
                expect(status).to_have_text("Installing Python and tmux on the Ona machine")
                (starting,) = kernel.call("kernel.sessions.list")["sessions"]
                assert (starting["state"], starting["terminal"]) == ("starting", None)
            else:
                expect(status).to_have_text("Installing Python and tmux on the Ona machine")
                assert kernel.call("kernel.sessions.list")["sessions"] == []
                start.click()
            gate.unlink()
            expect(opened.row("Prepared session")).to_be_visible()
            expect(dialog).to_be_hidden()
            (session,) = kernel.call("kernel.sessions.list")["sessions"]
            kernel.call("kernel.sessions.end", {"id": session["id"]})
        finally:
            gate.unlink(missing_ok=True)
            opened.close()
