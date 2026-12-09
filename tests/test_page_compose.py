"""The message field in a browser against a kernel with the fake harness: one card that takes
an accent edge while its text is focused, the model chip in its bottom row opening the menu
that changes the model and the effort (a change made at once, one that waits while the agent
works and is withdrawn), Send grey while the box is empty and Stop while the agent works, the
answer length's note given to the agent after the person's words and kept out of the chat,
live, after a reload and in older parts, where a mark says which length was asked for, the
line of where the session works, round and square buttons at 390 pixels, a height that stays
put, dictation's meter and time, and the auto-compact size changed from the context ring's
panel."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, FloatRect, Locator, Page, expect

from qoqpit.kernel.harness_context import Context
from qoqpit.testing.fake_harness import CHANGING, COMPACTS, FakeHarness, Finishes, Says, Step, Takes
from tests.chat_script import long_steps
from tests.chats import usage
from tests.kernel import free_port
from tests.page import Opened, Served, regular_answers, served
from tests.test_page_context_ring import measured, ring_panel
from tests.test_page_session_changes import PARAMS, Scheme, opened_on, started
from tests.test_page_sleep import until

STAND_INS = Path(__file__).with_name("voice_stand_ins.js")
SHORT = (
    "[Answer length: Short (800 characters). Qoqpit added this note; the person did not type it."
    " It limits only the text of your final reply to the message above: at most 800 characters,"
    " counting spaces. Do the work itself in full (investigate, edit, run commands, write files)"
    " as the task needs; code and file contents you write are never shortened to fit. Write the"
    " reply in the language of the conversation, in plain words: short sentences, everyday words,"
    " no preamble, filler or hedging. Do not point to line numbers, step or record IDs or"
    " file:line as if the reader remembered them; say what the thing is. Spell out an acronym the"
    " first time, or leave it out. Name a file only when needed, and say what it is for. Keep the"
    " conclusion, the key facts and any decision the person still has to make; cut repetition,"
    " background and caveats that do not change the answer. If it truly cannot fit, keep the"
    " essential part and end with a short clause on what was left out. Give just the reply, with"
    " no remark about this limit.]"
)


@pytest.fixture
def harness() -> FakeHarness:
    return FakeHarness(capabilities=CHANGING)


@pytest.fixture
def kernel(tmp_path: Path, harness: FakeHarness) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), harness) as serving:
        regular_answers(serving)
        yield serving


def busy(kernel: Served, harness: FakeHarness, id: str) -> None:
    async def work() -> None:
        harness.session(id).play(Takes("Go on"))

    kernel.run(work)


def model_menu(page: Page) -> Locator:
    page.locator(".chip-model").click()
    menu = page.locator(".menu.model-menu")
    expect(menu).to_be_visible()
    expect(menu.locator(".menu-row")).to_have_count(2)
    return menu


def box(element: Locator) -> FloatRect:
    found = element.bounding_box()
    assert found is not None
    return found


def colour(page: Page, token: str) -> str:
    """The computed colour of a token, as the browser writes a border's colour."""
    return str(
        page.evaluate(
            """(token) => {
                const probe = document.createElement('i');
                probe.style.color = `var(${token})`;
                document.body.append(probe);
                const value = getComputedStyle(probe).color;
                probe.remove();
                return value;
            }""",
            token,
        )
    )


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_field_is_one_card_with_the_model_chip_and_send_in_its_bottom_row(
    browser: Browser, kernel: Served, harness: FakeHarness, scheme: Scheme
) -> None:
    started(kernel, harness, "Fix the login")
    opened = opened_on(browser, kernel, "Fix the login", scheme)
    page = opened.page
    card = page.locator(".chat-compose")
    chip, send = card.locator(".chip-model"), card.locator("button.send")
    expect(chip).to_have_text("fake-small · Low")
    expect(chip).to_be_enabled()
    expect(card.locator(".compose-length")).to_have_attribute("data-length", "regular")
    expect(card.locator("button.stop")).to_be_hidden()
    outer, text, model, button = (
        box(element) for element in (card, card.locator(".chat-text"), chip, send)
    )
    assert text["y"] + text["height"] <= model["y"]
    assert model["x"] + model["width"] <= button["x"]
    assert button["x"] + button["width"] <= outer["x"] + outer["width"]
    assert button["y"] + button["height"] <= outer["y"] + outer["height"]

    grey = send.evaluate("(node) => getComputedStyle(node).backgroundColor")
    assert grey != colour(page, "--accent")
    page.locator(".chat-text").fill("Also the tests")
    expect(send).to_have_css("background-color", colour(page, "--accent"))
    expect(card).to_have_css("border-top-color", colour(page, "--accent"))
    page.locator(".chat-list").focus()
    expect(card).to_have_css("border-top-color", colour(page, "--line-strong"))

    context = page.locator(".compose-context")
    expect(context.locator(".compose-folder")).to_have_text("/w")
    expect(context.locator(".compose-place")).not_to_have_text("")
    expect(context.locator(".compose-branch")).to_be_hidden()
    opened.close()


def test_the_model_menu_changes_the_model_and_the_effort_of_the_session(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Fix the login")
    opened = opened_on(browser, kernel, "Fix the login")
    page = opened.page
    expect(page.locator(".chip-model")).to_have_text("fake-small · Low")
    menu = model_menu(page)
    expect(menu.locator(".menu-heading")).to_have_text(["Model", "Effort"])
    rows = menu.locator(".menu-row")
    expect(rows.locator(".menu-label")).to_have_text(["Fake small", "Fake large"])
    expect(rows.locator(".muted")).to_have_count(0)
    expect(rows.first).to_have_attribute("aria-checked", "true")
    efforts = menu.get_by_role("radiogroup", name="Effort").get_by_role("radio")
    expect(efforts).to_have_text(["Low", "High"])
    expect(efforts.first).to_have_attribute("aria-checked", "true")
    expect(menu.locator(".menu-text").last).to_have_text(
        "Applies to this session from the next message."
    )
    chip_box, menu_box = box(page.locator(".chip-model")), box(menu)
    assert menu_box["y"] + menu_box["height"] <= chip_box["y"]

    rows.nth(1).click()
    expect(menu.locator(".menu-text", has_text="Model set to")).to_have_text(
        "Model set to Fake large for this session."
    )
    expect(efforts).to_have_text(["Low", "Medium", "High"])
    efforts.nth(1).click()
    expect(page.locator(".chip-model")).to_have_text("fake-large · Medium")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(page.locator(".chip-model")).to_be_focused()
    given = [(change.kind, change.value) for change in harness.session(id).changed]
    assert given == [("model", "fake-large"), ("effort", "medium")]
    opened.close()


def test_a_change_waits_while_the_agent_works_stop_shows_and_the_change_is_withdrawn(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Busy")
    busy(kernel, harness, id)
    opened = opened_on(browser, kernel, "Busy")
    page = opened.page
    expect(page.locator(".chat-compose button.stop")).to_be_visible()
    menu = model_menu(page)
    menu.get_by_role("radio", name="High").click()
    waiting = menu.locator(".change-waiting")
    expect(waiting).to_contain_text("Effort → High")
    expect(waiting).to_contain_text("Waits until the agent is idle.")
    expect(menu.get_by_role("radiogroup", name="Effort")).to_have_class("segmented waiting")
    waiting.get_by_role("button", name="Withdraw").click()
    expect(waiting).to_have_count(0)
    assert harness.session(id).changed == []
    page.keyboard.press("Escape")

    page.locator(".chat-compose button.stop").click()
    expect(page.locator(".chat-notice")).to_have_text("The turn was stopped.")
    until(lambda: harness.session(id).stops, 1)
    opened.close()


def test_a_harness_that_changes_nothing_shows_the_model_without_a_menu(
    browser: Browser, tmp_path: Path
) -> None:
    plain = FakeHarness()
    with served(tmp_path / "plain", free_port(), plain) as kernel:
        started(kernel, plain, "Plain")
        opened = opened_on(browser, kernel, "Plain")
        chip = opened.page.locator(".chip-model")
        expect(chip).to_have_text("fake-small · Low")
        expect(chip).to_be_disabled()
        expect(chip).to_have_attribute("title", "fake-small")
        opened.close()


def test_the_answer_length_goes_to_the_agent_after_the_words_and_stays_with_the_session(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Short answers")
    other = started(kernel, harness, "Long answers")
    opened = opened_on(browser, kernel, "Short answers")
    page = opened.page
    page.locator(".compose-length").click()
    menu = page.locator(".menu.length-menu")
    expect(menu.locator(".menu-heading")).to_have_text("Answer length")
    expect(menu.locator(".menu-row .menu-label")).to_have_text(
        [
            "Use defaultRegular, from Settings",
            "RegularAs long as the agent finds useful",
            "MediumUp to 1,500 characters",
            "ShortUp to 800 characters",
            "Very shortUp to 500 characters",
        ]
    )
    expect(menu.locator(".menu-text")).to_have_text(
        "For this session, in every window. Voice conversations have their own length."
    )
    menu.get_by_role("menuitem", name=re.compile(r"^Short")).click()
    expect(page.locator(".compose-length")).to_have_attribute("data-length", "short")
    page.fill(".chat-text", "Why does it fail?")
    page.press(".chat-text", "Enter")
    expect(page.locator(".msg.person .msg-body").last).to_have_text("Why does it fail?")

    opened.row("Long answers").locator(".row-main").click()
    expect(page.locator(".compose-length")).to_have_attribute("data-length", "regular")
    page.fill(".chat-text", "And here?")
    page.press(".chat-text", "Enter")
    expect(page.locator(".msg.person .msg-body").last).to_have_text("And here?")
    until(lambda: harness.session(id).received[-1:], [f"Why does it fail?\n\n{SHORT}"])
    until(lambda: harness.session(other).received[-1:], ["And here?"])
    page.reload()
    opened.row("Short answers").locator(".row-main").click()
    expect(page.locator(".compose-length")).to_have_attribute("data-length", "short")
    opened.close()


def test_the_short_note_reaches_the_agent_and_the_chat_shows_only_the_persons_words(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Short answers")
    opened = opened_on(browser, kernel, "Short answers")
    page = opened.page
    page.locator(".compose-length").click()
    page.locator(".menu.length-menu").get_by_role("menuitem", name=re.compile(r"^Short")).click()
    page.fill(".chat-text", "Why does it fail?")
    page.press(".chat-text", "Enter")
    given = f"Why does it fail?\n\n{SHORT}"
    until(lambda: harness.session(id).received, [given])
    play(kernel, harness, id, Takes(given), Says("A missing key.", usage("r2")), Finishes())
    words = page.locator(".msg.person .msg-body")
    marks = page.locator(".msg.person .msg-foot .msg-length")
    expect(page.locator(".msg.agent .msg-body").last).to_have_text("A missing key.")
    expect(words).to_have_text(["Hi", "Why does it fail?"])
    expect(marks).to_have_text(["Short"])

    page.reload()
    opened.row("Short answers").locator(".row-main").click()
    expect(words).to_have_text(["Hi", "Why does it fail?"])
    expect(marks).to_have_text(["Short"])

    play(kernel, harness, id, *long_steps(40))
    latest = {"id": id, "limit": 1}
    last = "Answer 39: the part is **fine**."
    until(
        lambda: [e["text"] for e in kernel.call("kernel.sessions.chat", latest)["events"]], [last]
    )
    page.reload()
    opened.row("Short answers").locator(".row-main").click()
    expect(words.last).to_have_text("Question 39")
    expect(page.locator(".chat-earlier")).to_be_visible()
    expect(words.filter(has_text="Why does it fail?")).to_have_count(0)
    page.locator(".chat-list").evaluate("(list) => { list.scrollTop = 0; }")
    expect(words.nth(1)).to_have_text("Why does it fail?")
    expect(page.locator(".chat-items")).not_to_contain_text("Answer length")
    opened.close()


def play(kernel: Served, harness: FakeHarness, id: str, *steps: Step) -> None:
    async def work() -> None:
        harness.session(id).play(*steps)

    kernel.run(work)


def opened_at(browser: Browser, kernel: Served, name: str, width: int) -> Opened:
    """The page at `width` with the session `name` chosen, from the drawer on a telephone."""
    if width > 600:
        return opened_on(browser, kernel, name, width=width)
    context = browser.new_context(viewport={"width": width, "height": 844})
    opened = Opened(context, kernel.address)
    opened.page.get_by_role("button", name="Show the sidebar").first.click()
    opened.row(name).locator(".row-main").click()
    expect(opened.page.locator("#title")).to_have_text(name)
    expect(opened.page.locator(".chat-compose")).to_be_visible()
    return opened


def foot_height(page: Page) -> float:
    foot = page.locator(".chat-foot")
    return float(foot.evaluate("(node) => node.getBoundingClientRect().height"))


@pytest.mark.parametrize("width", [1440, 390])
def test_the_field_keeps_its_height_while_the_agent_works_and_the_menu_reads(
    browser: Browser, kernel: Served, harness: FakeHarness, width: int
) -> None:
    id = started(kernel, harness, "Steady")
    opened = opened_at(browser, kernel, "Steady", width)
    page = opened.page
    expect(page.locator(".chip-model")).to_have_text("fake-small · Low")
    resting = foot_height(page)
    busy(kernel, harness, id)
    expect(page.locator(".chat-compose button.stop")).to_be_visible()
    assert foot_height(page) == resting
    model_menu(page)
    assert foot_height(page) == resting
    opened.close()


def test_at_390_pixels_every_button_is_round_or_square_and_the_model_name_is_whole(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    id = started(kernel, harness, "Phone")
    busy(kernel, harness, id)
    opened = opened_at(browser, kernel, "Phone", 390)
    page = opened.page
    expect(page.locator(".chat-compose button.stop")).to_be_visible()
    sizes = page.locator(".compose-row button:not(.chip-model)").evaluate_all(
        """(buttons) => buttons.filter((b) => b.offsetParent !== null)
            .map((b) => [b.getAttribute('aria-label'), b.offsetWidth, b.offsetHeight])"""
    )
    assert len(sizes) >= 6
    for label, width, height in sizes:
        assert width == height >= 40, label
    name = page.locator(".chip-model .chip-name")
    expect(name).to_have_text("fake-small")
    assert name.evaluate("(node) => node.scrollWidth <= node.clientWidth")
    expect(page.locator(".chip-model .chip-effort")).to_be_hidden()
    opened.close()


def test_dictation_shows_its_meter_and_the_time_in_the_row(
    browser: Browser, kernel: Served, harness: FakeHarness
) -> None:
    started(kernel, harness, "Dictated")
    context = browser.new_context(locale="en-US")
    context.add_init_script(STAND_INS.read_text())
    opened = Opened(context, kernel.address)
    page = opened.page
    opened.row("Dictated").locator(".row-main").click()
    listening = page.locator(".chat-compose .dictation")
    expect(listening).to_be_hidden()
    page.locator(".voice-mic").click()
    expect(listening).to_be_visible()
    expect(listening.locator(".voice-level i")).to_have_count(10)
    expect(listening.locator(".dictation-time")).to_have_text("0:01", timeout=3000)
    expect(listening).to_contain_text("Listening…")
    page.locator(".voice-mic").click()
    expect(listening).to_be_hidden()
    opened.close()


def test_the_context_ring_panel_changes_the_limit_the_agent_compacts_at(
    browser: Browser, tmp_path: Path
) -> None:
    compacting = FakeHarness(capabilities=COMPACTS)
    with served(tmp_path / "compacts", free_port(), compacting) as kernel:
        id: str = kernel.call("kernel.sessions.create", PARAMS | {"name": "Ring"})["id"]
        measured(kernel, compacting, id, Context(41_400, 200_000, 167_000))
        opened = opened_on(browser, kernel, "Ring")
        page = ring_panel(opened.page)
        actions = page.locator("#context-panel .context-actions button")
        expect(actions).to_have_text(["Compact now", "Change the limit"])
        actions.nth(1).click()
        menu = page.get_by_role("menu", name="Compact by itself at")
        expect(menu.locator(".menu-row")).to_have_text(["Auto", "200k"])
        menu.get_by_role("menuitem", name="200k").click()
        expect(page.locator("#context-panel .context-outcome")).to_have_text(
            "Auto-compact set to 200k for this session."
        )
        assert [(c.kind, c.value) for c in compacting.session(id).changed] == [("compact", "200k")]
        opened.close()
