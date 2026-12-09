"""The Files panel in a browser: the tree of a session's folder, unfolded one level at a
time, with what the repository ignores dimmed and links not followed; each kind of file;
a changed file marked and read again; a file the agent adds appearing; the width dragged and
everything kept across a reload; a path in the agent's answer opening its file; and the
panel taking the whole room at a narrow width. The place runs the kernel's program for files
as a process, on a synthetic folder of the test's own; beside the terminal, the agent is a
shell in the local place, on the test's own tmux. Its head, Open a file… and the panel in a
window of its own are in test_page_files_head.py."""

import re
import shutil
import struct
import subprocess
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel import session_files
from qoqpit.testing.fake_harness import FakeHarness, Says, Takes
from tests import chat_script
from tests.head import view_button
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.places import own_tmux
from tests.test_page_terminal import shell
from tests.test_session_files import ProcessPlace

SECOND = 1000
Scheme = Literal["light", "dark"]
CODE = "import os\n\n\ndef main():\n    return os.getcwd()  # where\n"
README = "# Plan\n\n- first *step*\n- second\n\n```\nlater\n```\n"
SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
    '<rect width="8" height="8" fill="#0b41cd"/></svg>\n'
)
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
KEYWORD = {"light": "rgb(207, 34, 46)", "dark": "rgb(255, 123, 114)"}
LINK = "A link that points outside the session's folder, or to nothing; it is not opened"


def png() -> bytes:
    """A real picture of 2 by 2 pixels."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + b"\x0b\x41\xcd" * 2 for _ in range(2))
    header = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def sample(folder: Path) -> Path:
    """A repository with a file of each kind, an ignored file and folder, and links that
    point outside and nowhere."""
    work = folder / "work"
    (work / "src" / "nested").mkdir(parents=True)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", work], check=True)
    (folder / "secret.txt").write_text("not for the page\n")
    (work / ".gitignore").write_text("build/\n*.log\n")
    (work / "src" / "app.py").write_text(CODE)
    (work / "src" / "nested" / "deep.txt").write_text("deep\nline two\n")
    (work / "README.md").write_text(README)
    (work / "logo.png").write_bytes(png())
    (work / "icon.svg").write_text(SVG)
    (work / "doc.pdf").write_bytes(PDF)
    (work / "data.bin").write_bytes(b"\x00\x01\x02" * 10)
    (work / "big.txt").write_text("x" * 5000)
    (work / "debug.log").write_text("noise\n")
    (work / "build").mkdir()
    (work / "build" / "out.js").write_text("1;\n")
    (work / "outside").symlink_to(folder / "secret.txt")
    (work / "broken").symlink_to(work / "nowhere")
    return work


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return sample(tmp_path)


@pytest.fixture
def kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    monkeypatch.setattr(session_files, "TEXT_LIMIT", 4096)
    with served(tmp_path / "data", free_port(), FakeHarness(), place=ProcessPlace()) as serving:
        yield serving


def create(kernel: Served, work: Path, name: str = "Files") -> str:
    params = {"harness": "fake", "place": "fake", "folder": str(work), "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    return id


def opened_on(browser: Browser, kernel: Served, scheme: Scheme, width: int = 1300) -> Opened:
    context = browser.new_context(viewport={"width": width, "height": 760}, color_scheme=scheme)
    return Opened(context, kernel.address)


def choose(page: Page, name: str = "Files") -> None:
    page.locator(".row", has_text=name).locator(".row-main").click()
    expect(page.locator("#title")).to_have_text(name)


def rows(page: Page) -> Locator:
    return page.locator("#files .files-row")


def row(page: Page, name: str) -> Locator:
    return page.locator("#files .files-row", has=page.locator(".files-name", has_text=name))


def open_panel(page: Page) -> None:
    page.get_by_role("button", name="Files", exact=True).click()
    expect(page.locator("#files")).to_be_visible()
    expect(rows(page).first).to_be_visible(timeout=5 * SECOND)


def file_head(page: Page) -> Locator:
    return page.locator("#files .file-head")


def startswith(prefix: str) -> re.Pattern[str]:
    return re.compile(f"^{re.escape(prefix)}")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_tree_unfolds_a_level_at_a_time_dims_the_ignored_and_opens_no_link(
    browser: Browser, kernel: Served, work: Path, scheme: Scheme
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    choose(page)
    button = page.get_by_role("button", name="Files", exact=True)
    expect(button).to_have_attribute("aria-pressed", "false")
    open_panel(page)
    expect(button).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("button", name="Back to the session")).to_be_hidden()
    names = page.locator("#files .files-row .files-name")
    expect(names).to_have_text(
        [
            "build",
            "src",
            ".gitignore",
            "big.txt",
            "broken",
            "data.bin",
            "debug.log",
            "doc.pdf",
            "icon.svg",
            "logo.png",
            "outside",
            "README.md",
        ]
    )
    expect(page.locator("#files .files-row.ignored .files-name")).to_have_text(
        ["build", "debug.log"]
    )
    for name in ("outside", "broken"):
        expect(row(page, name)).to_have_attribute("aria-disabled", "true")
        expect(row(page, name)).to_have_attribute("title", f"{name}\n{LINK}")
    row(page, "outside").click(force=True)
    expect(page.locator("#files .files-idle")).to_have_count(1)

    expect(row(page, "src")).to_have_attribute("aria-expanded", "false")
    row(page, "src").click()
    expect(row(page, "src")).to_have_attribute("aria-expanded", "true")
    expect(row(page, "nested")).to_have_attribute("aria-level", "2")
    expect(row(page, "app.py")).to_be_visible()
    expect(row(page, "deep.txt")).to_have_count(0)
    row(page, "nested").focus()
    page.keyboard.press("ArrowRight")
    expect(row(page, "deep.txt")).to_have_attribute("aria-level", "3")
    row(page, "src").click()
    expect(row(page, "app.py")).to_have_count(0)
    assert opened.console == []
    opened.close()


def test_a_folder_listed_in_part_says_so(
    browser: Browser, kernel: Served, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_files, "ENTRY_LIMIT", 3)
    create(kernel, work)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    expect(rows(page)).to_have_count(3)
    expect(page.locator("#files .files-note.truncated")).to_have_text("Not every entry is listed")
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_each_kind_of_file_is_shown_in_its_own_way(
    browser: Browser, kernel: Served, work: Path, scheme: Scheme
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, scheme)
    page = opened.page
    choose(page)
    open_panel(page)
    files = page.locator("#files")

    row(page, "src").click()
    row(page, "app.py").click()
    expect(file_head(page)).to_contain_text(f"app.pysrcPython file · {len(CODE)} bytes")
    expect(files.locator(".file-lines")).to_have_text("1\n2\n3\n4\n5")
    code = files.locator(".file-text code")
    expect(code).to_have_attribute("data-language", "python")
    expect(code).to_have_text(CODE)
    keyword = code.locator(".hljs-keyword").first
    expect(keyword).to_have_text("import")
    expect(keyword).to_have_css("color", KEYWORD[scheme])
    expect(code.locator(".hljs-comment")).to_have_text("# where")
    expect(row(page, "app.py")).to_have_attribute("aria-selected", "true")

    row(page, "README.md").click()
    expect(files.locator(".file-markdown h1")).to_have_text("Plan")
    expect(files.locator(".file-markdown li em")).to_have_text("step")
    files.get_by_role("radio", name="Raw").click()
    expect(files.locator(".file-text code")).to_have_attribute("data-language", "markdown")
    expect(files.locator(".file-lines")).to_contain_text("8")
    files.get_by_role("radio", name="Formatted").click()
    expect(files.locator(".file-markdown h1")).to_have_text("Plan")

    row(page, "logo.png").click()
    picture = files.locator(".file-picture img")
    expect(picture).to_have_attribute("src", startswith("data:image/png;base64,"))
    expect(picture).to_have_js_property("naturalWidth", 2)
    expect(file_head(page)).to_contain_text("PNG image")
    row(page, "icon.svg").click()
    expect(picture).to_have_attribute("src", startswith("data:image/svg+xml;base64,"))
    expect(picture).to_have_js_property("naturalWidth", 8)

    row(page, "doc.pdf").click()
    expect(files.locator("iframe.file-pdf")).to_have_attribute("src", startswith("blob:"))
    expect(file_head(page)).to_contain_text("PDF document")

    row(page, "data.bin").click()
    notice = files.locator(".file-notice")
    expect(notice).to_have_text("Not shown: this is not a text fileBinary file · 30 bytes")
    row(page, "big.txt").click()
    expect(notice).to_have_text("Not shown: this file is too largeText file · 4.9 KB")
    expect(files.locator(".file-code")).to_have_count(0)
    expect(files.locator("textarea, [contenteditable]")).to_have_count(0)
    assert [each for each in opened.console if "Content Security Policy" in each] == []
    opened.close()


def test_a_changed_file_is_marked_and_read_again_and_an_added_one_appears(
    browser: Browser, kernel: Served, work: Path
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    row(page, "src").click()
    row(page, "app.py").click()
    files = page.locator("#files")
    expect(files.locator(".file-text code")).to_have_text(CODE)
    expect(files.locator(".file-changed")).to_have_count(0)

    (work / "src" / "app.py").write_text(CODE + "print(main())\n")
    (work / "src" / "added.py").write_text("x = 1\n")
    expect(row(page, "added.py")).to_be_visible(timeout=8 * SECOND)
    expect(files.locator(".file-changed")).to_contain_text("Changed", timeout=8 * SECOND)
    expect(files.locator(".file-text code")).to_have_text(CODE)
    files.get_by_role("button", name="Reload").click()
    expect(files.locator(".file-text code")).to_have_text(CODE + "print(main())\n")
    expect(files.locator(".file-changed")).to_have_count(0)
    expect(files.locator(".file-lines")).to_have_text("1\n2\n3\n4\n5\n6")
    opened.close()


def test_the_width_the_open_file_and_the_unfolded_folders_are_kept_per_session(
    browser: Browser, kernel: Served, work: Path
) -> None:
    create(kernel, work)
    create(kernel, work, "Other")
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    open_panel(page)
    row(page, "src").click()
    row(page, "nested").click()
    row(page, "deep.txt").click()
    files = page.locator("#files")
    expect(files.locator(".file-text code")).to_have_text("deep\nline two\n")

    before = files.bounding_box()
    edge = files.locator(".files-edge").bounding_box()
    assert before is not None
    assert edge is not None
    page.mouse.move(edge["x"] + edge["width"] / 2, edge["y"] + 200)
    page.mouse.down()
    page.mouse.move(edge["x"] - 120, edge["y"] + 200, steps=6)
    page.mouse.up()
    after = files.bounding_box()
    assert after is not None
    assert abs(after["width"] - before["width"] - 120) <= 4

    choose(page, "Other")
    expect(files).to_be_hidden()
    expect(page.get_by_role("button", name="Files", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    choose(page)
    expect(files).to_be_visible()
    page.reload()
    expect(page.locator("#title")).to_have_text("Files")
    expect(files.locator(".file-text code")).to_have_text("deep\nline two\n", timeout=5 * SECOND)
    expect(row(page, "nested")).to_have_attribute("aria-expanded", "true")
    expect(row(page, "deep.txt")).to_have_attribute("aria-selected", "true")
    kept = files.bounding_box()
    assert kept is not None
    assert abs(kept["width"] - after["width"]) <= 1
    opened.close()


def test_a_path_in_the_agents_answer_opens_its_file_in_the_panel(
    browser: Browser, kernel: Served, work: Path
) -> None:
    id = create(kernel, work)
    answer = (
        f"See `src/nested/deep.txt:2` and `{work}/README.md`, not `npm test` or "
        "`/etc/passwd`.\n\n```\nsrc/app.py\n```\n"
    )

    async def play() -> None:
        session = kernel.harness.session(id)
        session.play(Takes("Where is it?"), Says(answer, chat_script.usage("r1")))

    kernel.run(play)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    links = page.locator("#chat .msg.agent code.file-link")
    expect(links).to_have_text(["src/nested/deep.txt:2", f"{work}/README.md"])
    expect(page.locator("#files")).to_be_hidden()

    links.first.click()
    files = page.locator("#files")
    expect(files.locator(".file-text code")).to_have_text("deep\nline two\n", timeout=5 * SECOND)
    expect(row(page, "deep.txt")).to_have_attribute("aria-selected", "true")
    links.nth(1).focus()
    page.keyboard.press("Enter")
    expect(files.locator(".file-markdown h1")).to_have_text("Plan")
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_at_a_narrow_width_the_panel_takes_the_whole_room_and_goes_back(
    browser: Browser, kernel: Served, work: Path, scheme: Scheme
) -> None:
    create(kernel, work)
    opened = opened_on(browser, kernel, scheme, width=820)
    page = opened.page
    choose(page)
    open_panel(page)
    files, workspace = page.locator("#files"), page.locator("#workspace")
    expect(page.locator("#chat")).to_be_hidden()
    room, panel = workspace.bounding_box(), files.bounding_box()
    assert room is not None
    assert panel is not None
    assert abs(room["width"] - panel["width"]) <= 1
    expect(files.get_by_role("button", name="Close the files panel")).to_be_hidden()
    files.get_by_role("button", name="Back to the session").click()
    expect(files).to_be_hidden()
    expect(page.locator("#chat")).to_be_visible()
    opened.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_panel_opens_beside_the_terminal_and_beside_both(
    browser: Browser, tmp_path: Path, work: Path, monkeypatch: pytest.MonkeyPatch, scheme: Scheme
) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHELL", "/bin/sh")
    data = tmp_path / "shell-data"
    with own_tmux(data), served(data, free_port(), shell()) as kernel:
        params = {"harness": "shell", "place": "local", "folder": str(work), "name": "Shell"}
        kernel.call("kernel.sessions.create", params)
        opened = opened_on(browser, kernel, scheme)
        page = opened.page
        choose(page, "Shell")
        view_button(page, "Terminal").click()
        terminal = page.locator("#terminal")
        expect(terminal.locator(".xterm-rows")).to_contain_text("$", timeout=5 * SECOND)
        open_panel(page)
        expect(page.locator("#chat")).to_be_hidden()
        beside(page, terminal)
        row(page, "src").click()
        row(page, "app.py").click()
        expect(page.locator("#files .file-text code")).to_have_attribute("data-language", "python")

        view_button(page, "Chat and terminal").click()
        expect(page.locator("#chat")).to_be_visible()
        beside(page, terminal)
        chat = page.locator("#chat").bounding_box()
        assert chat is not None
        assert chat["width"] >= 150
        opened.close()


def test_the_panel_leaves_room_beside_a_note_and_the_chat_and_takes_it_when_narrow(
    browser: Browser, kernel: Served, work: Path
) -> None:
    id = create(kernel, work)
    params = {"title": "Plan", "content": "<h1>Plan</h1><p>First.</p>", "session": id}
    kernel.call("kernel.notes.create", params)
    opened = opened_on(browser, kernel, "light")
    page = opened.page
    choose(page)
    page.get_by_role("navigation", name="Notes").get_by_role("button", name="Plan").click()
    expect(page.frame_locator("#note iframe").locator("h1")).to_have_text("Plan")
    open_panel(page)
    note = page.locator("#note")
    beside(page, note)
    edge = page.locator("#files .files-edge").bounding_box()
    assert edge is not None
    page.mouse.move(edge["x"] + 3, edge["y"] + 100)
    page.mouse.down()
    page.mouse.move(100, edge["y"] + 100, steps=5)
    page.mouse.up()
    beside(page, note)
    chat = page.locator("#chat").bounding_box()
    assert chat is not None
    assert chat["width"] >= 300

    page.set_viewport_size({"width": 820, "height": 760})
    expect(note).to_be_hidden()
    room, panel = page.locator("#workspace").bounding_box(), page.locator("#files").bounding_box()
    assert room is not None
    assert panel is not None
    assert abs(room["width"] - panel["width"]) <= 1
    opened.close()


def beside(page: Page, view: Locator) -> None:
    """The panel is shown to the right of the terminal or the note, both with room."""
    expect(view).to_be_visible()
    expect(page.locator("#files")).to_be_visible()
    room, panel = view.bounding_box(), page.locator("#files").bounding_box()
    assert room is not None
    assert panel is not None
    assert room["width"] >= 300
    assert panel["width"] >= 260
    assert abs(room["x"] + room["width"] - panel["x"]) <= 2
