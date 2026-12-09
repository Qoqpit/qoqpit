"""Editing a text file in the Files panel in a browser: Edit only for a text file, the editor
in the file's place with line numbers, the save key, Esc and Cancel asking first, the file's
mark and line endings kept, a file changed on disk not overwritten silently, a refused save
saying why, an edit kept across a change of view, file and session, the page asking before
it is left, and the editor taking the panel at a narrow width with a way back. The place
runs the kernel's program for files as a process, on a synthetic folder of the test's own,
and stages the new text in a folder of its own."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Dialog, Locator, Page, expect

from qoqpit.kernel import session_files
from qoqpit.testing.fake_harness import FakeHarness
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Served, served
from tests.test_page_files import (
    CODE,
    README,
    SECOND,
    Scheme,
    choose,
    create,
    file_head,
    open_panel,
    opened_on,
    row,
    sample,
)
from tests.test_session_file_writes import StagingPlace


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return sample(tmp_path)


@pytest.fixture
def kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    monkeypatch.setattr(session_files, "TEXT_LIMIT", 4096)
    (tmp_path / "launches").mkdir()
    place = StagingPlace(tmp_path / "launches")
    with served(tmp_path / "data", free_port(), FakeHarness(), place=place) as serving:
        yield serving


def editor(page: Page) -> Locator:
    return page.locator("#files .file-editor")


def text(page: Page) -> Locator:
    return page.locator("#files textarea.file-edit-text")


def edit(page: Page) -> None:
    page.locator("#files").get_by_role("button", name="Edit", exact=True).click()
    expect(text(page)).to_be_focused()


def widen(page: Page) -> None:
    """The panel made wide enough to show the tree beside the file, as on a large screen."""
    page.locator("#files .files-edge").focus()
    for _ in range(8):
        page.keyboard.press("ArrowLeft")
    box = page.locator("#files").bounding_box()
    assert box is not None
    assert box["width"] > 600


def type_at_end(page: Page, words: str) -> None:
    text(page).press("Control+End")
    page.keyboard.type(words)


def written_by_the_agent(path: Path, content: str) -> None:
    """The agent writes the file, a little later than the person read it."""
    before = path.stat().st_mtime_ns
    path.write_text(content)
    os.utime(path, ns=(before + 2_000_000_000, before + 2_000_000_000))


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_only_a_text_file_has_edit_and_its_editor_saves_with_the_save_key(
    browser: Browser, kernel: Served, work: Path, scheme: Scheme
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    for name in ("logo.png", "icon.svg", "doc.pdf", "data.bin", "big.txt"):
        row(page, name).click()
        expect(file_head(page)).to_contain_text(name)
        expect(files.get_by_role("button", name="Copy path")).to_be_visible()
        expect(files.get_by_role("button", name="Edit", exact=True)).to_have_count(0)

    widen(page)
    row(page, "README.md").click()
    expect(files.locator(".file-markdown h1")).to_have_text("Plan")
    expect(file_head(page).get_by_role("radio", name="Raw")).to_be_visible()
    edit(page)
    expect(files.locator(".files-tree")).to_be_visible()
    expect(files.get_by_role("button", name="Back to the files")).to_be_hidden()
    expect(text(page)).to_have_value(README)
    mono = page.evaluate("getComputedStyle(document.body).getPropertyValue('--font-mono')")
    expect(text(page)).to_have_css("font-family", mono.strip())
    expect(files.locator(".file-edit-lines")).to_have_text("\n".join(str(n) for n in range(1, 10)))
    expect(files.locator(".file-edit-state")).to_have_text("Editing · Markdown source")
    expect(files.locator(".file-edit-keys")).to_have_text("Ctrl S save · Esc cancel")
    type_at_end(page, "\n## Test\n")
    expect(files.locator(".file-edit-state")).to_have_text("Unsaved changes · Markdown source")
    expect(files.locator(".file-edit-lines")).to_contain_text("11")
    page.keyboard.press("Control+s")
    expect(editor(page)).to_have_count(0)
    expect(files.locator(".file-markdown h2")).to_have_text("Test")
    assert (work / "README.md").read_text() == README + "\n## Test\n"
    expect(files.locator(".file-changed")).to_have_count(0)
    page.wait_for_timeout(3500)  # a look at the folder after the save marks nothing
    expect(files.locator(".file-changed")).to_have_count(0)
    assert [each for each in opened.console if "Content Security Policy" in each] == []
    opened.close()


def test_esc_and_cancel_ask_first_and_the_files_mark_and_line_endings_are_kept(
    browser: Browser, kernel: Served, work: Path
) -> None:
    (work / "windows.txt").write_bytes("\ufeffone\r\ntwo\r\n".encode())
    create(kernel, work)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    row(page, "src").click()
    row(page, "app.py").click()
    edit(page)
    files.get_by_role("button", name="Cancel").click()
    expect(editor(page)).to_have_count(0)
    expect(files.locator(".file-text code")).to_have_text(CODE)

    edit(page)
    type_at_end(page, "# more\n")
    page.keyboard.press("Escape")
    discard = page.get_by_role("dialog", name="Discard your changes?")
    expect(discard).to_contain_text("What you changed in app.py is not saved.")
    discard.get_by_role("button", name="Keep editing").click()
    expect(discard).to_be_hidden()
    expect(text(page)).to_be_focused()
    expect(text(page)).to_have_value(CODE + "# more\n")
    files.get_by_role("button", name="Cancel").click()
    discard.get_by_role("button", name="Discard").click()
    expect(editor(page)).to_have_count(0)
    expect(files.locator(".file-text code")).to_have_text(CODE)
    assert (work / "src" / "app.py").read_text() == CODE

    row(page, "windows.txt").click()
    edit(page)
    expect(text(page)).to_have_value("one\ntwo\n")
    type_at_end(page, "three\n")
    files.get_by_role("button", name="Save").click()
    expect(editor(page)).to_have_count(0)
    assert (work / "windows.txt").read_bytes() == "\ufeffone\r\ntwo\r\nthree\r\n".encode()
    opened.close()


def test_a_file_changed_on_disk_is_not_overwritten_silently(
    browser: Browser, kernel: Served, work: Path
) -> None:
    app = work / "src" / "app.py"
    create(kernel, work)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    row(page, "src").click()
    row(page, "app.py").click()
    edit(page)
    type_at_end(page, "# mine\n")
    written_by_the_agent(app, CODE + "# the agent's\n")
    expect(files.locator(".file-edit-changed")).to_be_visible(timeout=8 * SECOND)

    files.get_by_role("button", name="Save").click()
    conflict = page.get_by_role("dialog", name="app.py changed on disk")
    expect(conflict).to_contain_text("after you started editing")
    expect(conflict.get_by_role("radio", name="Keep mine")).to_be_checked()
    conflict.get_by_role("button", name="Cancel").click()
    expect(conflict).to_be_hidden()
    expect(text(page)).to_have_value(CODE + "# mine\n")
    assert app.read_text() == CODE + "# the agent's\n"

    page.keyboard.press("Control+s")
    expect(conflict).to_be_visible()
    conflict.get_by_role("button", name="Go on").click()
    expect(editor(page)).to_have_count(0)
    assert app.read_text() == CODE + "# mine\n"
    expect(files.locator(".file-text code")).to_have_text(CODE + "# mine\n")

    edit(page)
    type_at_end(page, "# dropped\n")
    written_by_the_agent(app, "agent = True\n")
    page.keyboard.press("Control+s")
    conflict.get_by_role("radio", name="Read the other").check()
    conflict.get_by_role("button", name="Go on").click()
    expect(editor(page)).to_have_count(0)
    expect(files.locator(".file-text code")).to_have_text("agent = True\n")
    assert app.read_text() == "agent = True\n"
    opened.close()


def test_a_save_the_computer_refuses_says_why(browser: Browser, kernel: Served, work: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("the superuser writes a file its mode refuses")
    (work / "src" / "nested" / "deep.txt").chmod(0o444)
    create(kernel, work)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    row(page, "src").click()
    row(page, "nested").click()
    row(page, "deep.txt").click()
    edit(page)
    type_at_end(page, "three\n")
    files.get_by_role("button", name="Save").click()
    expect(files.locator(".file-edit-error")).to_have_text(
        "The file was not saved: the computer does not let this file be written."
    )
    expect(text(page)).to_have_value("deep\nline two\nthree\n")
    opened.close()


def test_an_unsaved_edit_outlasts_a_change_of_view_file_and_session_and_leaving_asks(
    browser: Browser, kernel: Served, work: Path
) -> None:
    create(kernel, work)
    create(kernel, work, "Other")
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    widen(page)
    files = page.locator("#files")
    row(page, "src").click()
    row(page, "app.py").click()
    edit(page)
    type_at_end(page, "# kept\n")
    hint = files.locator(".file-edit-hint")
    expect(hint).to_be_hidden()

    view_button(page, "Chat and note").click()
    expect(text(page)).to_have_value(CODE + "# kept\n")
    view_button(page, "Chat").click()
    expect(text(page)).to_have_value(CODE + "# kept\n")

    row(page, "README.md").click()
    expect(files.locator(".file-markdown h1")).to_have_text("Plan")
    row(page, "app.py").click()
    expect(text(page)).to_have_value(CODE + "# kept\n")
    expect(hint).to_have_text("Your unsaved changes are back.")

    choose(page, "Other")
    open_panel(page)
    expect(editor(page)).to_have_count(0)
    choose(page)
    expect(text(page)).to_have_value(CODE + "# kept\n", timeout=5 * SECOND)
    expect(files.locator(".file-edit-state")).to_have_text("Unsaved changes")
    assert (work / "src" / "app.py").read_text() == CODE

    asked: list[str] = []

    def answer(dialog: Dialog) -> None:
        asked.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", answer)
    page.close(run_before_unload=True)
    for _ in range(50):
        if asked:
            break
        page.wait_for_timeout(100)
    assert asked == ["beforeunload"]
    expect(text(page)).to_have_value(CODE + "# kept\n")
    opened.close()


def test_at_a_narrow_width_the_editor_takes_the_panel_and_back_keeps_the_edit(
    browser: Browser, kernel: Served, work: Path
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, "light", width=700)
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")
    row(page, "README.md").click()
    expect(files.locator(".files-tree")).to_be_visible()
    edit(page)
    expect(files.locator(".files-tree")).to_be_hidden()
    expect(files.locator(".file-edit-keys")).to_be_hidden()
    type_at_end(page, "more\n")
    expect(files.locator(".file-edit-state")).to_have_text("Unsaved", use_inner_text=True)
    files.get_by_role("button", name="Back to the files").click()
    expect(editor(page)).to_have_count(0)
    expect(files.locator(".files-tree")).to_be_visible()
    again = files.get_by_role("button", name="Edit", exact=True)
    expect(again).to_have_class("tb file-edit-open unsaved")
    expect(again).to_be_focused()
    again.click()
    expect(text(page)).to_have_value(README + "more\n")
    opened.close()
