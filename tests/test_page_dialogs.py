"""Dialogs, menus and the toast in a browser against a kernel with the fake harness: the
New session form's agent cards, Kind of agent and folder error, every dialog's lead line and close
button, a confirmation that names its thing, selects with the page's own arrow and field
edges that read, a menu row's icon, value and check, and the ink toast with Undo."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.testing.fake_harness import FakeHarness
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served
from tests.page_modules import modules, run

# The contrast of an element's edge against the dialog it is drawn on.
EDGE = """(field) => {
    const rgb = (text) => text.match(/[\\d.]+/g).map(Number);
    const light = (colour) => {
        const [r, g, b] = colour.slice(0, 3).map((value) => {
            const s = value / 255;
            return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const ground = rgb(getComputedStyle(field.closest('dialog')).backgroundColor);
    const [a, b] = [light(rgb(getComputedStyle(field).borderTopColor)), light(ground)];
    return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 10) / 10;
}"""


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


@pytest.fixture(params=["light", "dark"])
def opened(request: pytest.FixtureRequest, browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme=request.param), kernel.address)
    yield opened
    opened.close()


def new_session(page: Page) -> Locator:
    page.click("#new-session")
    dialog = page.get_by_role("dialog", name="New session")
    expect(dialog.locator(".agent-cards")).not_to_have_attribute("aria-busy", "true")
    return dialog


def test_new_session_offers_the_agents_as_cards_and_starts_in_the_chosen_kind(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    dialog = new_session(page)
    expect(dialog).to_have_accessible_description(
        "Starts an agent in a folder on the computer you choose."
    )
    agents = dialog.get_by_role("group", name="Agent").get_by_role("radio")
    expect(agents.last).to_have_accessible_name(re.compile(r"^Plain terminal\s?A shell, no agent$"))
    choose_agent(dialog, "fake")
    fake = dialog.locator(".agent-card", has=page.locator('[value="fake"]'))
    expect(fake.locator(".agent-glyph")).to_have_text("F")
    for plugin in ("claude-code", "codex", "copilot"):
        card = dialog.locator(".agent-card", has=page.locator(f'[value="{plugin}"]'))
        glyph = card.locator(".agent-glyph")
        expect(glyph).to_have_class(re.compile("drawn"))
        expect(glyph).to_have_text("")
        logo = re.compile(f'url\\(".*/plugins/{plugin}/mark\\.svg"\\)')
        expect(glyph).to_have_css("mask-image", logo)
    edge = fake.evaluate(
        """(card) => {
            const style = getComputedStyle(card);
            return [style.borderTopColor === style.color, style.boxShadow.includes('inset')];
        }"""
    )
    assert edge == [True, True]

    role = dialog.get_by_role("button", name="Kind of agent")
    expect(role).to_have_text("NoneThe agent with no kind's instructions")
    role.click()
    menu = dialog.get_by_role("menu", name="Kind of agent")
    expect(menu.get_by_role("menuitemradio")).to_have_accessible_name(
        re.compile(r"^None\s?The agent with no kind's instructions$")
    )
    helper = menu.get_by_role("menuitem", name="Helpful assistant")
    expect(helper.locator(".muted")).to_have_text(
        "Helps one person with what they ask and reports back plainly."
    )
    helper.click()
    expect(menu).to_be_hidden()
    expect(role).to_contain_text("Helpful assistant")
    expect(role).to_be_focused()
    dialog.get_by_role("textbox", name="Folder").fill("/work")
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(dialog).to_be_hidden()
    (created,) = kernel.call("kernel.sessions.list")["sessions"]
    assert (created["harness"], created["kind"]) == ("fake", "helpful-assistant")


def test_a_form_sent_without_a_folder_says_so_under_the_field(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    dialog = new_session(page)
    choose_agent(dialog, "fake")
    folder = dialog.get_by_role("textbox", name="Folder")
    dialog.get_by_role("button", name="Start session", exact=True).click()
    expect(folder).to_be_focused()
    expect(folder).to_have_attribute("aria-invalid", "true")
    expect(folder).to_have_accessible_description(
        "Enter a folder. Enter a path on the selected computer."
        " “This computer” is where Qoqpit runs."
    )
    expect(dialog.locator("#folder-error")).to_have_text("Enter a folder.")
    folder.blur()
    colours = folder.evaluate(
        """(field) => [getComputedStyle(field).borderTopColor,
            getComputedStyle(document.querySelector('#folder-error')).color]"""
    )
    assert colours[0] == colours[1]
    assert kernel.call("kernel.sessions.list")["sessions"] == []
    folder.fill("/w")
    expect(folder).not_to_have_attribute("aria-invalid", "true")
    expect(dialog.locator("#folder-error")).to_be_hidden()


def test_every_dialog_has_a_lead_line_and_a_close_button_and_a_confirmation_names_its_thing(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    kernel.call(
        "kernel.sessions.create",
        {"harness": "fake", "place": "fake", "folder": "/w", "name": "Build checks"},
    )
    for dialog in page.locator("dialog.dialog").all():
        expect(dialog.locator("form > .lead")).to_have_count(1)
        expect(dialog.get_by_role("button", name="Close", include_hidden=True)).to_have_count(1)
    dialog = new_session(page)
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()

    opened.row("Build checks").click(button="right")
    page.get_by_role("menuitem", name="End…").click()
    confirm = page.get_by_role("dialog", name="End “Build checks”?")
    expect(confirm).to_have_accessible_description(
        "Its agent is stopped. The session stays in the list, ended, until it is removed."
    )
    expect(confirm.get_by_role("button", name="End session")).to_have_class("danger")
    confirm.get_by_role("button", name="Close").click()
    expect(confirm).to_be_hidden()
    assert kernel.call("kernel.sessions.list")["sessions"][0]["state"] != "ended"


def test_no_select_uses_the_system_arrow_and_every_field_edge_reads(opened: Opened) -> None:
    page = opened.page
    dialog = new_session(page)
    choose_agent(dialog, "fake")
    dialog.locator("details.advanced summary").click()
    selects = dialog.locator("select:visible")
    expect(selects).not_to_have_count(0)
    looks = selects.evaluate_all(
        """(all) => all.map((select) => [getComputedStyle(select).appearance,
            getComputedStyle(select).backgroundImage.includes('linear-gradient')])"""
    )
    assert set(map(tuple, looks)) == {("none", True)}
    fields = [*selects.all(), dialog.get_by_role("textbox", name="Folder")]
    fields.append(dialog.get_by_role("button", name="Kind of agent"))
    fields.append(dialog.get_by_role("textbox", name="First message"))
    edges = [field.evaluate(EDGE) for field in fields]
    assert min(edges) >= 3, edges


def test_a_menu_row_shows_its_icon_its_value_and_a_check(opened: Opened, kernel: Served) -> None:
    page = opened.page
    created = kernel.call(
        "kernel.sessions.create",
        {"harness": "fake", "place": "fake", "folder": "/w", "name": "Reviewer"},
    )
    kernel.call("kernel.sessionGroups.create", {"name": "Work", "sessions": [created["id"]]})
    opened.row("Reviewer").click(button="right")
    move = page.get_by_role("menuitem", name="Move to a group")
    expect(move.locator(".menu-value")).to_have_text("Work")
    end = page.get_by_role("menuitem", name="End…")
    expect(end.locator("svg")).to_have_count(1)
    assert end.evaluate("(row) => row.getBoundingClientRect().height") >= 32
    move.click()
    expect(page.get_by_role("menuitemradio", name="Work").locator(".menu-check")).to_be_visible()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_toast_is_an_ink_pill_at_the_bottom_centre_with_undo(
    browser: Browser, kernel: Served, scheme: Literal["light", "dark"]
) -> None:
    opened = Opened(browser.new_context(color_scheme=scheme), kernel.address)
    page = opened.page
    page.evaluate(
        """async () => {
            const { showToast } = await import('./toast.js');
            showToast('Session ended', { icon: 'check', undo: () => { window.undone = true; } });
        }"""
    )
    toast = page.get_by_role("status").filter(has_text="Session ended")
    expect(toast).to_be_visible()
    look = toast.evaluate(
        """(toast) => {
            const style = getComputedStyle(toast);
            const ink = document.createElement('span');
            ink.style.color = 'var(--text)';
            document.body.append(ink);
            const text = getComputedStyle(ink).color;
            ink.remove();
            const box = toast.getBoundingClientRect();
            return { ground: style.backgroundColor, text, centre: box.left + box.width / 2,
                width: innerWidth, bottom: innerHeight - box.bottom };
        }"""
    )
    assert look["ground"] == look["text"]
    assert abs(look["centre"] - look["width"] / 2) <= 1
    assert look["bottom"] <= 32
    toast.get_by_role("button", name="Undo").click()
    expect(toast).to_be_hidden()
    assert page.evaluate("window.undone") is True
    opened.close()


def test_the_choices_of_agents_and_kinds_are_worked_out_from_what_the_kernel_gave(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        result = run(
            page,
            """
            const { harnessChoices } = await import('/session-preparation.js');
            const { kindChoices, kindHarness } = await import('/new-session-form.js');
            const harnesses = [
                { id: 'h', name: 'Some Tool', mark: '/m.svg' }, { id: 'b', name: 'Bare' },
            ];
            const kinds = [
                { id: 'k', name: 'Kind', description: 'Does a thing', state: 'ready' },
                { id: 'u', name: 'Used', use: 'When it is needed', state: 'ready' },
                { id: 'f', name: 'Failed', state: 'failed' },
            ];
            return {
                loading: harnessChoices(undefined),
                none: harnessChoices([]).map(({ value, disabled }) => [value, !!disabled]),
                some: harnessChoices(harnesses).map(({ value, mark }) => [value, mark ?? null]),
                roles: kindChoices(kinds, 'u').map(({ label, description, current }) =>
                    [label, description, current]),
                harnesses: [{ harness: 'h' }, { harness: 'gone' }, {}].map((kind) =>
                    kindHarness(kind, ['h', 'b'])),
            };
            """,
        )

    assert result["loading"] == [{"value": "", "label": "Loading agents…", "disabled": True}]
    assert result["none"] == [["", True], [":plain-terminal", False]]
    assert result["some"] == [["h", "/m.svg"], ["b", None], [":plain-terminal", None]]
    assert result["roles"] == [
        ["None", "The agent with no kind's instructions", False],
        ["Kind", "Does a thing", False],
        ["Used", "When it is needed", True],
    ]
    assert result["harnesses"] == ["h", None, None]
