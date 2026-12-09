"""Browse the selected computer and launch a session in the chosen folder."""

import base64
import json
import os
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, WebSocketRoute, expect

from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.kernel.ssh_transport import Transport
from qoqpit.testing.fake_harness import FakeHarness
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced
from tests.places import own_tmux
from tests.sessions import refusal
from tests.ssh_place import ALIAS, SETTING, computer, connected
from tests.test_page_terminal import shell
from tests.test_sessions_local import running

BROWSE = "kernel.places.folders"
PROJECT = "Projekt Łódź i testy"


@pytest.mark.anyio
async def test_public_folders_use_the_place_workspace_and_the_container_repository_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    project = workspace / PROJECT
    project.mkdir(parents=True)
    (workspace / "document.txt").write_text("not a folder")
    (workspace / "Shortcut").symlink_to(project, target_is_directory=True)
    blocked = workspace / "Private"
    blocked.mkdir(mode=0o000)
    monkeypatch.chdir(workspace)
    async with running(tmp_path / "data", FakeHarness()) as (kernel, _):
        root = await kernel.call(BROWSE, {"place": "local"})
        assert root["computer"] == "This computer"
        assert root["folder"] == str(workspace)
        assert root["parent"] == str(tmp_path)
        assert root["locations"][:2] == [
            {"name": "Workspace", "path": str(workspace)},
            {"name": "Home", "path": str(Path.home())},
        ]
        assert root["children"] == [
            {"name": name, "path": str(workspace / name)}
            for name in ("Private", PROJECT, "Shortcut")
        ]
        host = await kernel.call(BROWSE, {"place": "container", "folder": str(project)})
        assert (host["computer"], host["folder"], host["parent"], host["children"]) == (
            "This computer",
            str(project),
            str(workspace),
            [],
        )
        if not os.access(blocked, os.X_OK):
            denied = await refusal(kernel, BROWSE, {"place": "local", "folder": str(blocked)})
            assert "access" in denied.data["reason"]
        project.rmdir()
        gone = await refusal(kernel, BROWSE, {"place": "local", "folder": str(project)})
        assert "no longer exists" in gone.data["reason"]
        invalid = await refusal(kernel, BROWSE, {"place": "local", "folder": "relative"})
        assert invalid.code == INVALID_PARAMS


@pytest.mark.anyio
async def test_public_folders_list_directories_through_the_selected_ssh_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    with computer(remote, monkeypatch) as machine:
        root = machine.home / "Remote workspace"
        (root / PROJECT).mkdir(parents=True)
        async with connected(tmp_path / "data", machine) as (kernel, _):
            shown = await kernel.call(BROWSE, {"place": "ssh-test", "folder": str(root)})
            assert shown["computer"] == "SSH test"
            assert {"name": "Home", "path": str(machine.home)} in shown["locations"]
            assert shown["children"] == [{"name": PROJECT, "path": str(root / PROJECT)}]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("disconnected", "the worker lost its connection"),
        ("invalid-listing", "the computer did not return folders"),
    ],
)
async def test_public_folders_retries_an_unavailable_directory_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, reason: str
) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    request = Transport.ask
    with computer(remote, monkeypatch) as machine:
        root = machine.home / "Remote workspace"
        project = root / PROJECT
        project.mkdir(parents=True)
        async with connected(tmp_path / "data", machine) as (kernel, _):
            params = {"place": "ssh-test", "folder": str(root)}
            shown = await kernel.call(BROWSE, params)
            assert shown["children"] == [{"name": PROJECT, "path": str(project)}]

            async def lost_listing(transport: Transport, operation: str, *args: object) -> object:
                if operation == "run":
                    if failure == "disconnected":
                        raise PlaceUnreachableError("the worker lost its connection")
                    return 0, base64.b64encode(b'{"children": null}').decode("ascii"), "", False
                return await request(transport, operation, *args)

            with monkeypatch.context() as outage:
                outage.setattr(Transport, "ask", lost_listing)
                failed = await refusal(kernel, BROWSE, params)
            assert failed.data["place"] == "ssh-test"
            assert failed.data["reason"] == reason
            assert (await kernel.call("kernel.sessions.list"))["sessions"] == []
            assert set(root.iterdir()) == {project}
            assert await kernel.call(BROWSE, params) == shown


def test_browsing_selects_the_working_directory_of_a_running_session(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "workspace"
    project = root / "Team folders" / PROJECT
    project.mkdir(parents=True)
    removed = root / "Removed project"
    removed.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(root)
    data = tmp_path / "data"
    harness = shell(("sh", "-c", "pwd -P > workdir.txt && printf 'Folder is ready\\n'; exec cat"))
    with own_tmux(data), served(data, free_port(), harness) as server:
        opened = Opened(browser.new_context(), server.address)
        page = opened.page
        try:
            page.locator("#new-session").click()
            dialog = unfold_advanced(page.get_by_role("dialog", name="New session"))
            choose_agent(dialog, "shell")
            dialog.get_by_label("Place").select_option("local")
            dialog.get_by_role("button", name="Browse folders").click()
            panel = dialog.get_by_role("region", name="Choose a folder")
            expect(panel.get_by_role("heading")).to_have_text("Folders on This computer")
            panel.get_by_role("button", name="Home", exact=True).click()
            expect(panel.get_by_text(str(home), exact=True)).to_be_visible()
            panel.get_by_role("button", name="Workspace", exact=True).click()
            missing = panel.get_by_role("button", name="Removed project")
            expect(missing).to_be_visible()
            removed.rmdir()
            missing.click()
            expect(panel.get_by_role("alert")).to_contain_text("no longer exists")
            panel.get_by_role("button", name="Team folders").click()
            expect(panel.get_by_text(str(project.parent), exact=True)).to_be_visible()
            panel.get_by_role("button", name="Parent folder").click()
            expect(panel.get_by_text(str(root), exact=True)).to_be_visible()
            panel.get_by_role("button", name="Team folders").click()
            panel.get_by_role("button", name=PROJECT).click()
            panel.get_by_role("button", name="Use this folder").click()
            expect(dialog.get_by_label("Folder", exact=True)).to_have_value(str(project))
            dialog.get_by_label("Name").fill("Chosen project")
            dialog.get_by_role("button", name="Start session", exact=True).click()
            expect(page.locator("#title")).to_have_text("Chosen project")
            view_button(page, "Chat and terminal").click()
            expect(page.locator("#terminal .xterm-rows")).to_contain_text("Folder is ready")
            (session,) = server.call("kernel.sessions.list")["sessions"]
            assert session["folder"] == str(project)
            assert (project / "workdir.txt").read_text().strip() == str(project)
            server.call("kernel.sessions.end", {"id": session["id"]})
        finally:
            opened.close()


@pytest.mark.parametrize("obstacle", ["missing", "file", "permissions"])
def test_start_after_the_browsed_ssh_folder_disappears(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, obstacle: str
) -> None:
    if obstacle == "permissions" and os.geteuid() == 0:
        pytest.skip("root can create folders without write permissions")
    remote = tmp_path / "remote"
    remote.mkdir()
    with computer(remote, monkeypatch):
        workspace = remote / "Workspace outside home"
        chosen = workspace / "Projekt do usunięcia"
        chosen.mkdir(parents=True)

        async def configure(kernel: Kernel) -> None:
            hosts = [{"id": "test", "name": "SSH test", "host": ALIAS, "folder": str(workspace)}]
            await kernel.settings.write(SETTING, value=json.dumps(hosts))
            await kernel.plugins.disable("ssh-place")
            await kernel.plugins.enable("ssh-place")

        harness = shell(("sh", "-c", "pwd -P > workdir.txt; exec cat"))
        with served(tmp_path / "data", free_port(), harness, prepare=configure) as server:
            opened = Opened(browser.new_context(), server.address)
            try:
                opened.page.locator("#new-session").click()
                dialog = opened.page.get_by_role("dialog", name="New session")
                choose_agent(dialog, "shell")
                unfold_advanced(dialog)
                dialog.get_by_label("Place").select_option("ssh-test")
                dialog.get_by_label("Work in").select_option("folder")
                dialog.get_by_label("Name").fill("Recover from a missing folder")
                browse = dialog.get_by_role("button", name="Browse folders")
                picker = dialog.get_by_role("region", name="Choose a folder")
                folder = dialog.get_by_label("Folder", exact=True)
                use = picker.get_by_role("button", name="Use this folder")
                start = dialog.get_by_role("button", name="Start session", exact=True)

                browse.click()
                picker.get_by_role("button", name=chosen.name).click()
                use.click()
                expect(folder).to_have_value(str(chosen))
                chosen.rmdir()
                if obstacle == "file":
                    chosen.write_text("unchanged")
                elif obstacle == "permissions":
                    workspace.chmod(0o500)
                start.click()

                check_browsed_start(server, opened, dialog, chosen, obstacle)
            finally:
                workspace.chmod(0o700)
                opened.close()


def check_browsed_start(
    server: Served, opened: Opened, dialog: Locator, chosen: Path, obstacle: str
) -> None:
    folder = dialog.get_by_label("Folder", exact=True)
    if obstacle == "missing":
        expect(opened.page.locator("#title")).to_have_text("Recover from a missing folder")
        (session,) = server.call("kernel.sessions.list")["sessions"]
        assert (session["place"], session["folder"]) == ("ssh-test", str(chosen))
        (terminal,) = server.call("kernel.terminals.list")["terminals"]
        assert terminal["name"] == session["terminal"]
        cwd = chosen / "workdir.txt"
        opened.page.expose_function(
            "readAgentFolder", lambda: cwd.read_text().strip() if cwd.is_file() else ""
        )
        opened.page.wait_for_function(
            "folder => window.readAgentFolder().then(actual => actual === folder)",
            arg=str(chosen.resolve()),
        )
        server.call("kernel.sessions.end", {"id": session["id"]})
        return

    reason = "not a directory" if obstacle == "file" else "Permission denied"
    expect(dialog.get_by_role("alert")).to_contain_text(reason)
    expect(dialog.get_by_role("alert")).to_contain_text("SSH test")
    expect(folder).to_be_editable()
    expect(folder).to_have_value(str(chosen))
    expect(dialog.get_by_role("button", name="Dismiss retry")).to_be_hidden()
    assert server.call("kernel.sessions.list")["sessions"] == []
    assert server.call("kernel.terminals.list")["terminals"] == []
    if obstacle == "file":
        assert chosen.read_text() == "unchanged"
    else:
        assert not chosen.exists()


class Listings:
    """Hold one reply as the browser changes place, and give the other place its own tree."""

    def __init__(self) -> None:
        self.pending: list[tuple[WebSocketRoute, str | bytes]] = []
        self.hold_local = False
        self.other_request: tuple[WebSocketRoute, int] | None = None

    def route(self, socket: WebSocketRoute) -> None:
        kernel = socket.connect_to_server()
        waiting: set[int] = set()

        def request(message: str | bytes) -> None:
            call = json.loads(message)
            if call["method"] != BROWSE:
                kernel.send(message)
            elif call["params"]["place"] == "fake":
                if self.pending:
                    self.other(socket, call["id"])
                else:
                    self.other_request = socket, call["id"]
            else:
                if self.hold_local:
                    waiting.add(call["id"])
                kernel.send(message)

        def reply(message: str | bytes) -> None:
            if json.loads(message).get("id") in waiting:
                self.pending.append((socket, message))
                if self.other_request is not None:
                    self.other(*self.other_request)
                    self.other_request = None
            else:
                socket.send(message)

        socket.on_message(request)
        kernel.on_message(reply)

    def other(self, socket: WebSocketRoute, id: int) -> None:
        result: dict[str, Any] = {
            "computer": "Fake place",
            "folder": "/other",
            "parent": "/",
            "locations": [{"name": "Home", "path": "/other"}],
            "children": [{"name": "Other project", "path": "/other/project"}],
        }
        socket.send(json.dumps({"jsonrpc": "2.0", "id": id, "result": result}))


def test_changing_place_discards_a_browsed_choice_and_late_results_but_cancel_keeps_form(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    listings = Listings()
    with served(tmp_path / "data", free_port(), FakeHarness()) as server:
        context = browser.new_context()
        context.route_web_socket("**/api/v1/ws", listings.route)
        context.add_init_script("""window.seenFrames = new Set();
          window.WebSocket = class extends window.WebSocket {
            constructor(...args) {
              super(...args);
              this.addEventListener('message', ({ data }) =>
                window.seenFrames.add(JSON.parse(data).id));
            }
          };""")
        opened = Opened(context, server.address)
        try:
            page = opened.page
            page.locator("#new-session").click()
            dialog = page.get_by_role("dialog", name="New session")
            unfold_advanced(dialog)
            place, folder = dialog.get_by_label("Place"), dialog.get_by_label("Folder", exact=True)
            browse = dialog.get_by_role("button", name="Browse folders")
            panel = dialog.get_by_role("region", name="Choose a folder")
            place.select_option("local")
            browse.click()
            panel.get_by_role("button", name="Use this folder").click()
            expect(folder).to_have_value(str(workspace))
            listings.hold_local = True
            browse.click()
            place.select_option("fake")
            expect(folder).to_have_value("")
            folder.fill("/manual path")
            dialog.get_by_label("Name").fill("Keep this name")
            browse.click()
            expect(panel.get_by_role("button", name="Other project")).to_be_visible()
            assert len(listings.pending) == 1
            socket, message = listings.pending[0]
            socket.send(message)
            page.wait_for_function(
                "(id) => window.seenFrames.has(id)", arg=json.loads(message)["id"]
            )
            expect(panel.get_by_role("heading")).to_have_text("Folders on Fake place")
            expect(panel.get_by_role("button", name="Other project")).to_be_visible()
            panel.get_by_role("button", name="Cancel browsing").click()
            expect(folder).to_have_value("/manual path")
            expect(dialog.get_by_label("Name")).to_have_value("Keep this name")
            expect(place).to_have_value("fake")
        finally:
            opened.close()
