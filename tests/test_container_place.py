"""The built-in container place through the browser."""

import json
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.container_fixture import fake_terminal, guest_commit, new_repo, resources, run_podman
from tests.container_git import run
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served, unfold_advanced

podman = pytest.fixture(run_podman, name="podman")


def test_container_form_and_visible_conflict(
    tmp_path: Path, podman: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = new_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    with served(tmp_path / "data", free_port(), fake_terminal()) as server:
        context = browser.new_context(
            viewport={"width": 1080, "height": 800},
            permissions=["clipboard-read", "clipboard-write"],
        )
        opened = Opened(context, server.address)
        try:
            page = opened.page
            dialog = page.locator("#create-dialog")
            page.locator("#new-session").click()
            choose_agent(dialog, "fake")
            unfold_advanced(dialog)
            dialog.get_by_label("Place").select_option("container")
            dialog.get_by_role("button", name="Browse folders").click()
            picker = dialog.get_by_role("region", name="Choose a folder")
            expect(picker.get_by_role("heading")).to_have_text("Folders on This computer")
            picker.get_by_role("button", name=repo.name, exact=True).click()
            picker.get_by_role("button", name="Use this folder").click()
            expect(dialog.get_by_label("Folder", exact=True)).to_have_value(str(repo))
            unfold_advanced(dialog)
            expect(dialog.get_by_label("Work in")).to_have_value("worktree")
            expect(dialog.locator('option[value="folder"]')).to_be_disabled()
            expect(dialog.get_by_role("checkbox", name="Run in PRoot")).to_be_hidden()
            dialog.get_by_label("Name").fill("Container session")
            dialog.get_by_role("button", name="Start session", exact=True).click()
            expect(page.locator("#title")).to_have_text("Container session")
            message = page.get_by_role("textbox", name="Message")
            message.fill("hello")
            message.press("Enter")
            expect(page.get_by_text("Echo hello", exact=True)).to_be_visible()
            (session,) = server.call("kernel.sessions.list")["sessions"]
            assert session["place"] == "container"
            assert session["worktree"]["repository"] == str(repo)
            folder = Path(session["folder"])
            (folder / "data.txt").write_text("host version")
            run(folder, "add", "data.txt")
            run(folder, "commit", "-qm", "host")

            async def diverge() -> str:
                assert server.kernel is not None
                worker = server.kernel.sessions.live[session["id"]].place
                assert worker is not None
                return await guest_commit(worker, folder, "container version")

            error = server.run(diverge)
            assert "diverged" in error
            check_copied_conflict_refs(page, repo, tmp_path)
            server.call("kernel.sessions.end", {"id": session["id"]})
            assert not resources(podman, "container")

            check_local_form(opened, server, repo)
        finally:
            opened.close()


def check_copied_conflict_refs(page: Page, repo: Path, evidence: Path) -> None:
    view_button(page, "Chat and terminal").click()
    expect(page.locator("#workspace")).to_have_attribute("data-view", "both")
    notice = page.locator(".chat-notice", has_text="The session and host commits diverged.")
    expect(notice).to_be_visible()
    notice.screenshot(path=evidence / "git-conflict.png")
    copied = {}
    for location, content in (("Host", "host version"), ("Session", "container version")):
        selected = notice.evaluate(SELECT_REF, location)
        assert selected["fits"], selected
        page.keyboard.press("ControlOrMeta+C")
        ref = page.evaluate("navigator.clipboard.readText()")
        assert ref == selected["ref"]
        sha = run(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
        assert sha == selected["sha"]
        assert run(repo, "show", f"{ref}:data.txt") == content
        copied[location] = {"ref": ref, "sha": sha, "content": content}
    (evidence / "copied-refs.json").write_text(json.dumps(copied, indent=2) + "\n")


SELECT_REF = r"""
(node, location) => {
  const lines = node.textContent.matchAll(
    /^(Host|Session): (refs[/][^ ]+) [(]([0-9a-f]{40,64})[)]$/gm
  );
  const match = [...lines].find((line) => line[1] === location);
  const [whole, , ref, sha] = match;
  const start = match.index + whole.indexOf(ref);
  const text = (node.querySelector('.chat-sep-text') ?? node).firstChild;
  const range = document.createRange();
  range.setStart(text, start);
  range.setEnd(text, start + ref.length);
  const chat = node.closest('.chat-list').getBoundingClientRect();
  const rects = [...range.getClientRects()];
  const fits = rects.length > 0 && rects.every(
    (rect) => rect.left >= chat.left && rect.right <= chat.right
  );
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
  return { ref, sha, fits };
}
"""


def check_local_form(opened: Opened, server: Served, repo: Path) -> None:
    page = opened.page
    dialog = page.locator("#create-dialog")
    page.locator("#new-session").click()
    choose_agent(dialog, "fake")
    unfold_advanced(dialog)
    dialog.get_by_label("Place").select_option("local")
    dialog.get_by_label("Folder", exact=True).fill(str(repo))
    unfold_advanced(dialog)
    expect(dialog.get_by_label("Work in")).to_have_value("worktree")
    expect(dialog.locator('option[value="folder"]')).to_be_enabled()
    expect(dialog.get_by_role("checkbox", name="Run in PRoot")).to_be_visible()
    dialog.get_by_label("Name").fill("Local worktree")
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(page.locator("#title")).to_have_text("Local worktree")
    local = server.call("kernel.sessions.list")["sessions"][-1]
    assert local["place"] == "local"
    assert local["worktree"]
    server.call("kernel.sessions.end", {"id": local["id"]})
