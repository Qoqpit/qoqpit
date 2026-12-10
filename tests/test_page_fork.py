"""Fork the conversation in the page, in a browser against a kernel with a fake harness that
copies conversations and a computer whose Git runs for real in the test's folder: Fork… in
the head's menu, its short form, the new session right after its original with its own
chat, the copied conversation above a quiet line, and a failed fork that says why at its
field; and its logic without a kernel. Its screenshots go to the folder `QOQPIT_SHOTS`
names."""

import os
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.places import CommandResult
from qoqpit.testing.fake_copying import CopyingFakeHarness
from qoqpit.testing.fake_harness import Finishes, Says, Step
from qoqpit.testing.places import FakePlace
from tests.chats import usage
from tests.head import head_menu
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served, show_sidebar
from tests.page_modules import modules, run
from tests.test_page_session_changes import Scheme

ASKED = "Prepare the release notes for the sidebar update."
SAID = "The sidebar can be resized; drag its edge to make it wider."
AGAIN = "Try a version that opens with the shortcuts instead."
NARROW = 600
"""The page's narrow width, below which the sidebar is folded away (sidebar-frame.js)."""


SHORTCUTS = "Here it opens with the shortcuts: Ctrl + Alt + S hides it."


def answer(text: str) -> list[Step]:
    said = SHORTCUTS if text == AGAIN else SAID
    return [Says(said, usage(f"r-{text}")), Finishes()]


class Computer(FakePlace):
    """This computer, whose Git and `test` run for real, and whose worktrees go into `root`."""

    def __init__(self, root: Path) -> None:
        super().__init__("local", "This computer")
        self.root = root

    async def worktree_root(self) -> str:
        self.root.mkdir(exist_ok=True)
        return str(self.root)

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if command[0] not in ("git", "test"):
            return await super().run(command, time_limit, folder)
        with anyio.fail_after(time_limit):
            result = await anyio.run_process(command, cwd=folder, check=False)
        return CommandResult(result.returncode, result.stdout, result.stderr, timed_out=False)


def repository(parent: Path) -> Path:
    repo = parent / "acme-shop"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "docs/release-notes"], check=True)
    (repo / "CHANGELOG.md").write_text("# Changes\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "Start"], check=True)
    return repo


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return repository(tmp_path)


@pytest.fixture
def kernel(tmp_path: Path, repo: Path) -> Iterator[Served]:
    harness = CopyingFakeHarness(answer=answer)
    place = Computer(tmp_path / "worktrees")
    with served(tmp_path / "data", free_port(), harness, place=place) as serving:
        regular_answers(serving)
        yield serving
    assert repo.exists()


def start(kernel: Served, repo: Path, name: str, text: str | None = ASKED) -> str:
    params = {"harness": "fake", "place": "local", "folder": str(repo), "name": name}
    id: str = kernel.call("kernel.sessions.create", params)["id"]
    if text is not None:
        kernel.call("kernel.sessions.send", {"id": id, "text": text})
    return id


def opened(
    browser: Browser, kernel: Served, name: str, width: int = 1360, scheme: Scheme = "light"
) -> Opened:
    context = browser.new_context(
        viewport={"width": width, "height": 820}, color_scheme=scheme, locale="en-US"
    )
    shown = Opened(context, kernel.address)
    if width <= NARROW:
        show_sidebar(shown.page)
    shown.row(name).locator(".row-main").click()
    expect(shown.page.locator("#title")).to_have_text(name)
    expect(shown.page.locator("#chat .msg.agent")).to_have_count(1)
    return shown


def open_fork(page: Page) -> Locator:
    head_menu(page).get_by_role("menuitem", name="Fork…").click()
    dialog = page.locator("#fork-dialog")
    expect(dialog).to_be_visible()
    return dialog


def rows(page: Page) -> list[str]:
    return [name.strip() for name in page.locator(".row .row-name").all_inner_texts()]


def test_fork_makes_a_new_session_in_a_worktree_right_after_its_original(
    browser: Browser, kernel: Served, repo: Path
) -> None:
    id = start(kernel, repo, "Release notes")
    start(kernel, repo, "Build checks", None)
    shown = opened(browser, kernel, "Release notes")
    page = shown.page

    dialog = open_fork(page)
    expect(dialog.locator("h2")).to_have_text("Fork the conversation")
    expect(dialog.locator("#fork-lead")).to_contain_text(
        "A new session goes on from here with the same agent and model: Fake"
    )
    expect(dialog.locator("#fork-shared")).to_have_text(f"{repo}, shared with the original")
    expect(dialog.get_by_label("Name", exact=True)).to_have_value("Release notes (copy)")
    worktree = dialog.locator('input[name="workspace"][value="worktree"]')
    expect(worktree).to_be_enabled()
    expect(dialog.locator(".fork-folder")).to_be_hidden()
    worktree.check()
    folder = dialog.get_by_label("Folder", exact=True)
    expect(folder).to_have_value(f"{repo}-release-notes")
    expect(dialog.locator("#fork-branch")).to_have_text(
        "A new branch release-notes-copy starts from docs/release-notes."
    )
    dialog.get_by_role("button", name="Fork", exact=True).click()

    expect(dialog).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Release notes (copy)")
    expect(page.locator(".row .row-name")).to_have_count(3)
    assert rows(page) == ["Release notes", "Release notes (copy)", "Build checks"]
    line = page.locator("#chat .chat-notice", has_text="Conversation copied from Release notes")
    expect(line).to_have_count(1)
    expect(page.locator("#chat .msg.person").first).to_contain_text(ASKED)
    copied_above = line.evaluate(
        "(line) => !!(line.compareDocumentPosition(document.querySelector('#chat .msg.agent'))"
        " & Node.DOCUMENT_POSITION_PRECEDING)"
    )
    assert copied_above
    expect(page.locator("#chat .compose-context")).to_have_count(0)
    head_menu(page).get_by_role("menuitem", name="Properties").click()
    branch = page.get_by_role("dialog", name="Properties").locator('[data-key="branch"]')
    expect(branch.locator(".property-value")).to_have_text("release-notes-copy")
    page.keyboard.press("Escape")
    [fork] = [s for s in kernel.call("kernel.sessions.list")["sessions"] if s.get("fork")]
    assert (fork["fork"]["session"], fork["folder"]) == (id, f"{repo}-release-notes")
    shown.close()


def test_a_failed_fork_says_why_at_its_field_and_makes_nothing(
    browser: Browser, kernel: Served, repo: Path
) -> None:
    start(kernel, repo, "Release notes")
    (repo.parent / "acme-shop-release").mkdir()
    shown = opened(browser, kernel, "Release notes")
    page = shown.page

    dialog = open_fork(page)
    dialog.locator('input[name="workspace"][value="worktree"]').check()
    folder = dialog.get_by_label("Folder", exact=True)
    folder.fill(str(repo.parent / "acme-shop-release"))
    dialog.get_by_role("button", name="Fork", exact=True).click()

    refusal = dialog.locator(".fork-refusal")
    expect(refusal).to_be_visible()
    expect(refusal.locator(".fork-refusal-title")).to_have_text("Could not create the worktree.")
    expect(refusal.locator(".fork-refusal-text")).to_have_text(
        f"The folder {repo.parent / 'acme-shop-release'} already exists. Choose another folder."
        " Nothing was created."
    )
    expect(folder).to_have_attribute("aria-invalid", "true")
    expect(dialog.locator("#fork-folder-error")).to_have_text("This folder already exists.")
    expect(dialog.locator("#fork-branch")).to_be_hidden()
    assert len(kernel.call("kernel.sessions.list")["sessions"]) == 1
    folder.fill(str(repo.parent / "acme-shop-other"))
    expect(folder).not_to_have_attribute("aria-invalid", "true")
    shown.close()


def test_a_fork_in_the_same_folder_shares_it(browser: Browser, kernel: Served, repo: Path) -> None:
    start(kernel, repo, "Release notes")
    shown = opened(browser, kernel, "Release notes")
    page = shown.page

    dialog = open_fork(page)
    dialog.get_by_label("Name", exact=True).fill("Shortcuts first")
    dialog.get_by_role("button", name="Fork", exact=True).click()

    expect(page.locator("#title")).to_have_text("Shortcuts first")
    box = page.locator("#chat .chat-text")
    box.fill(AGAIN)
    box.press("Enter")
    expect(page.locator("#chat .msg.agent").last).to_contain_text("opens with the shortcuts")
    [fork] = [s for s in kernel.call("kernel.sessions.list")["sessions"] if s.get("fork")]
    assert fork["folder"] == str(repo)
    assert "worktree" not in fork
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1360, 560])
def test_it_looks_right_in_both_themes_at_a_wide_and_a_narrow_width(
    browser: Browser, kernel: Served, repo: Path, scheme: Scheme, width: int
) -> None:
    """The menu, the form, the new session in the list and its chat, and a failure."""
    start(kernel, repo, "Release notes")
    start(kernel, repo, "Build checks", None)
    (repo.parent / "acme-shop-release").mkdir()
    shown = opened(browser, kernel, "Release notes", width=width, scheme=scheme)
    page = shown.page
    shots = Path(os.environ.get("QOQPIT_SHOTS") or repo.parent / "shots")
    shots.mkdir(parents=True, exist_ok=True)
    size = "wide" if width > 900 else "narrow"

    def shot(state: str) -> None:
        page.screenshot(path=shots / f"{state}-{scheme}-{size}.png")

    head_menu(page)
    shot("menu")
    page.keyboard.press("Escape")
    dialog = open_fork(page)
    dialog.locator('input[name="workspace"][value="worktree"]').check()
    dialog.get_by_label("Folder", exact=True).fill(str(repo.parent / "acme-shop-release"))
    page.mouse.move(0, 0)
    shot("form")
    dialog.get_by_role("button", name="Fork", exact=True).click()
    expect(dialog.locator(".fork-refusal")).to_be_visible()
    shot("failed")
    dialog.get_by_label("Folder", exact=True).fill(str(repo.parent / "acme-shop-release-notes"))
    dialog.get_by_role("button", name="Fork", exact=True).click()
    expect(page.locator("#title")).to_have_text("Release notes (copy)")
    box = page.locator("#chat .chat-text")
    box.fill(AGAIN)
    box.press("Enter")
    expect(page.locator("#chat .msg.agent").last).to_contain_text("opens with the shortcuts")
    if size == "narrow":
        show_sidebar(page)
        shot("listed")
        shown.row("Release notes (copy)").locator(".row-main").click()
    shot("copied")
    shown.close()


LOGIC = """
const fork = await import('/fork.js');
const model = await import('/chat-model.js');
const groups = await import('/session-groups-model.js');
const session = {
  id: 's1', name: 'Release notes', harness: 'fake', model: 'gpt-6.2', state: 'idle',
};
const at = '2026-12-09T10:51:00Z';
const events = [
  { id: 'a', kind: 'message', at: '2026-12-09T10:41:00Z', sender: { kind: 'person' } },
  { id: 'b', kind: 'message', at: '2026-12-09T10:52:00Z', sender: { kind: 'person' } },
];
const copied = { session: 's1', name: 'Release notes', at };
const form = Object.create(fork.ForkForm.prototype);
form.harnesses = () => ['fake'];
const refused = (data) => fork.refusalShown({ message: 'Refused', data });
const ids = (shown) => shown.map((event) => event.id);
return {
  names: [
    fork.copyName('Release notes'),
    fork.branchName('Release notes (copy)'),
    fork.branchName('?!'),
  ],
  kept: [
    fork.keptLine(session, { harness: 'Codex', kind: 'Helpful assistant' }),
    fork.keptLine({ ...session, model: null }, { harness: 'Codex', kind: null }),
  ],
  branch: [
    fork.branchLine('Release notes (copy)', 'docs/release-notes'),
    fork.branchLine('Plan', null),
  ],
  refused: [
    refused({
      reason: 'The folder /src/x already exists',
      step: 'worktree',
      field: 'folder',
      hint: 'This folder already exists.',
    }),
    refused({
      reason: 'the fork was not told it is a copy: gone. The worktree remains at /w',
      step: 'notice',
      left: 'yes',
    }),
  ],
  items: [
    form.items(session).map((item) => item.label),
    form.items({ ...session, harness: 'other' }),
    form.items({ ...session, state: 'ended' }),
  ],
  lines: [
    ids(model.withCopyLine(events, copied, false)),
    ids(model.withCopyLine(events.slice(1), copied, true)),
    ids(model.withCopyLine(events, undefined, false)),
  ],
  text: model.withCopyLine(events, copied, false)[1].text,
  order: [
    [{ session: 's1' }, { session: 's2' }],
    [{ group: { id: 'g', name: 'G', sessions: ['s2', 's1'] } }, { session: 's3' }],
    [{ session: 's2' }],
  ].map((units) => groups.arrange(units, [
    { id: 's1' }, { id: 's2' }, { id: 's3' }, { id: 'f1', fork: { session: 's1' } },
  ]).map((unit) => (unit.group ? unit.sessions.map((each) => each.id) : unit.session.id))),
};
"""


def test_its_logic_names_the_copy_and_says_why_it_failed(browser: Browser) -> None:
    with modules(browser) as page:
        found: dict[str, Any] = run(page, LOGIC)

    assert found["names"] == ["Release notes (copy)", "release-notes-copy", "copy"]
    assert found["kept"] == [
        (
            "A new session goes on from here with the same agent, model and kind: "
            "Codex, gpt-6.2, Helpful assistant."
        ),
        "A new session goes on from here with the same agent and model: Codex, its default model.",
    ]
    assert found["branch"] == [
        "A new branch release-notes-copy starts from docs/release-notes.",
        "A new branch plan starts from the current commit of the folder.",
    ]
    assert found["refused"] == [
        {
            "title": "Could not create the worktree.",
            "text": "The folder /src/x already exists. Choose another folder. Nothing was created.",
            "field": "folder",
            "hint": "This folder already exists.",
        },
        {
            "title": "Could not fork the conversation.",
            "text": "The fork was not told it is a copy: gone. The worktree remains at /w.",
            "field": None,
            "hint": None,
        },
    ]
    assert found["items"] == [["Fork…"], [], []]
    assert found["lines"] == [["a", "copied:s1", "b"], ["b"], ["a", "b"]]
    assert found["text"].startswith("Conversation copied from Release notes · ")
    assert found["order"] == [
        ["s1", "f1", "s2", "s3"],
        [["s2", "s1", "f1"], "s3"],
        ["s2", "s1", "s3", "f1"],
    ]
