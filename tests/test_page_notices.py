"""This device's notifications when a session waits, in a browser against a kernel with the
fake harness, with stand-ins for the browser's notifications (`notice_stand_ins.js`) and
once with the browser's own service worker: off until turned on in Settings, which is when
the permission is asked; a wait told once, with only the session's name and the kind of
wait, and taken back when it ends; none while a page shows the session; and a tap that opens
the session."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, ViewportSize, expect

from qoqpit.testing.fake_harness import Asks, AsksPermission, FakeHarness, Finishes, Returns, Takes
from tests.chat_script import usage
from tests.kernel import free_port
from tests.page import Opened, Served, served

STAND_INS = Path(__file__).parent / "notice_stand_ins.js"
NEW = {"harness": "fake", "place": "fake", "folder": "/work"}
PHONE: ViewportSize = {"width": 390, "height": 844}
QUESTION = {"title": "Release notes", "body": "A question is waiting for you."}


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness()) as serving:
        yield serving


def create(kernel: Served, name: str) -> str:
    return str(kernel.call("kernel.sessions.create", {**NEW, "name": name})["id"])


def play(kernel: Served, id: str, *steps: Any) -> None:
    async def work() -> None:
        kernel.harness.session(id).play(*steps)

    kernel.run(work)


def ask(kernel: Served, id: str) -> None:
    play(kernel, id, Takes("Write the notes"), Asks("Include the export?", usage("r1")), Finishes())


def opened(browser: Browser, kernel: Served, viewport: ViewportSize | None = None) -> Opened:
    context = browser.new_context(viewport=viewport or {"width": 1200, "height": 760})
    context.add_init_script(path=STAND_INS)
    return Opened(context, kernel.address)


def until(page: Page, read: Callable[[], Any], expected: Any, seconds: float = 5) -> None:
    """Wait until `read()` gives `expected`, letting the page run meanwhile."""
    for _ in range(int(seconds * 10)):
        if read() == expected:
            return
        page.wait_for_timeout(100)
    assert read() == expected


def notices(page: Page) -> list[dict[str, Any]]:
    shown: list[dict[str, Any]] = page.evaluate("window.__notices.open()")
    return shown


def settings_page(page: Page) -> None:
    if not page.locator("#open-settings").is_visible():
        page.get_by_role("button", name="Show the sidebar").click()
    page.locator("#open-settings").click()
    page.locator(".set-item[data-page=notifications]").click()
    expect(page.locator("#settings-page-title")).to_have_text("Notifications")


def turn_on(page: Page) -> None:
    settings_page(page)
    page.get_by_role("switch", name="Notify this device").check()
    expect(page.get_by_role("switch", name="Notify this device")).to_be_checked()
    page.keyboard.press("Escape")


def test_nothing_is_asked_or_shown_until_turned_on_and_the_reasons_are_chosen_there(
    browser: Browser, kernel: Served
) -> None:
    release = create(kernel, "Release notes")
    shown = opened(browser, kernel)
    page = shown.page
    page.evaluate("window.__notices.hide()")
    ask(kernel, release)
    expect(shown.row("Release notes").locator(".pill")).to_have_text("Answer")
    assert page.evaluate("window.__notices.state.asked") == 0
    assert notices(page) == []
    assert page.evaluate("navigator.serviceWorker.registered") == []

    page.evaluate("window.__notices.hide(false)")
    settings_page(page)
    switch = page.get_by_role("switch", name="Notify this device")
    expect(switch).not_to_be_checked()
    expect(page.locator(".set-about")).to_contain_text("Each device keeps its own choice")
    reasons = page.locator(".notice-reasons .set-row")
    expect(reasons).to_have_text(
        [
            "A session asks a question",
            "A session asks for permission",
            "A long turn finishesTurns longer than 5 minutes.",
        ]
    )
    expect(reasons.locator("input")).to_have_count(3)
    assert [box.is_checked() for box in reasons.locator("input").all()] == [True, True, False]
    switch.check()
    expect(switch).to_be_checked()
    assert page.evaluate("window.__notices.state.asked") == 1
    assert page.evaluate("navigator.serviceWorker.registered") == ["notice-worker.js"]
    reasons.nth(2).click()
    expect(reasons.nth(2).locator("input")).to_be_checked()
    page.reload()
    page.evaluate("window.__notices.state.permission = 'granted'")
    settings_page(page)
    expect(switch).to_be_checked()
    expect(page.locator(".notice-reasons input").nth(2)).to_be_checked()
    shown.close()


def test_a_refused_permission_leaves_it_off_and_says_why(browser: Browser, kernel: Served) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    page.evaluate("window.__notices.state.answer = 'denied'")
    settings_page(page)
    switch = page.get_by_role("switch", name="Notify this device")
    switch.click()
    expect(switch).not_to_be_checked()
    expect(page.locator(".notice-switch [role=status]")).to_contain_text("blocked for this page")
    shown.close()


def test_a_wait_is_told_once_with_the_name_and_the_kind_and_taken_back_when_it_ends(
    browser: Browser, kernel: Served
) -> None:
    release = create(kernel, "Release notes")
    docs = create(kernel, "Docs refresh")
    shown = opened(browser, kernel)
    page = shown.page
    turn_on(page)
    page.evaluate("window.__notices.hide()")
    other = Opened(shown.context, kernel.address)
    other.page.evaluate("window.__notices.hide()")

    def both() -> list[dict[str, Any]]:
        return notices(page) + notices(other.page)

    ask(kernel, release)
    until(page, both, [{**QUESTION, "tag": f"qoqpit-wait:{release}", "session": release}])
    play(kernel, docs, Takes("Refresh the docs"))
    play(kernel, docs, AsksPermission("bash", '{"command": "make docs"}', "c1", usage("d1")))
    permission = {
        "title": "Docs refresh",
        "body": "A permission is waiting for you.",
        "tag": f"qoqpit-wait:{docs}",
        "session": docs,
    }
    question = {**QUESTION, "tag": f"qoqpit-wait:{release}", "session": release}
    until(page, lambda: sorted(both(), key=str), sorted([question, permission], key=str))
    worker = "window.__notices.state.shown.every((each) => each.byWorker)"
    assert page.evaluate(worker)
    assert other.page.evaluate(worker)

    play(kernel, docs, Returns("c1", "built"))
    until(page, lambda: [each["title"] for each in both()], ["Release notes"])
    play(kernel, release, Takes("Yes, include it"))
    until(page, both, [])
    told = page.evaluate("window.__notices.state.shown.length")
    assert told + other.page.evaluate("window.__notices.state.shown.length") == 2
    shown.close()


def test_no_notification_while_a_page_shows_the_session_and_one_shown_is_taken_back(
    browser: Browser, kernel: Served
) -> None:
    release = create(kernel, "Release notes")
    shown = opened(browser, kernel)
    page = shown.page
    turn_on(page)
    shown.row("Release notes").locator(".row-main").click()
    other = Opened(shown.context, kernel.address)
    other.page.evaluate("window.__notices.hide()")

    ask(kernel, release)
    expect(other.row("Release notes").locator(".pill")).to_have_text("Answer")
    other.page.wait_for_timeout(300)
    assert notices(page) == []
    assert notices(other.page) == []

    play(kernel, release, Takes("Yes"), Asks("And the footer?", usage("r2")), Finishes())
    expect(page.locator("#chat")).to_contain_text("And the footer?")
    expect(shown.row("Release notes").locator(".pill")).to_have_text("Answer")
    page.evaluate("window.__notices.hide()")
    play(kernel, release, Takes("No"), Asks("Then the date?", usage("r3")), Finishes())
    until(page, lambda: len(notices(other.page)) + len(notices(page)), 1)
    page.evaluate("window.__notices.hide(false)")
    until(page, lambda: notices(other.page) + notices(page), [])
    shown.close()


def test_a_tap_opens_the_session_alone_on_a_telephone(browser: Browser, kernel: Served) -> None:
    create(kernel, "Fix login redirect")
    release = create(kernel, "Release notes")
    shown = opened(browser, kernel, PHONE)
    page = shown.page
    turn_on(page)
    expect(page.locator("#sessions")).to_be_visible()
    page.evaluate("window.__notices.hide()")
    ask(kernel, release)
    until(page, lambda: len(notices(page)), 1)
    page.evaluate("window.__notices.hide(false)")
    page.evaluate("window.__notices.tap()")
    expect(page.locator("#title")).to_have_text("Release notes")
    expect(page.locator(".sidebar")).to_be_hidden()
    expect(page.locator("#chat")).to_contain_text("Include the export?")
    until(page, lambda: notices(page), [])
    shown.close()


# A headless browser refuses notifications even when a test allows them, so only their
# permission and the showing itself stand in here; the worker is the browser's own.
GRANTED = """
Object.defineProperty(Notification, 'permission', { get: () => 'granted' });
Object.defineProperty(document, 'visibilityState', { get: () => 'hidden' });
window.__shown = [];
ServiceWorkerRegistration.prototype.showNotification = async function (title, options) {
  const shown = { title, ...options, by: this.active.scriptURL, open: true };
  shown.close = () => { shown.open = false; };
  window.__shown.push(shown);
};
ServiceWorkerRegistration.prototype.getNotifications = async function ({ tag } = {}) {
  return window.__shown.filter((each) => each.open && (tag === undefined || each.tag === tag));
};
"""


def test_the_page_shows_and_takes_back_a_notification_through_its_own_service_worker(
    browser: Browser, kernel: Served
) -> None:
    release = create(kernel, "Release notes")
    context = browser.new_context(viewport={"width": 1200, "height": 760})
    context.add_init_script(GRANTED)
    shown = Opened(context, kernel.address)
    page = shown.page
    turn_on(page)
    worker = f"{kernel.address.rstrip('/')}/notice-worker.js"
    active = page.evaluate("navigator.serviceWorker.ready.then((ready) => ready.active.scriptURL)")
    assert active == worker
    ask(kernel, release)
    read = """() => window.__shown.filter((each) => each.open)
        .map((each) => [each.title, each.body, each.data.session, each.by])"""
    until(page, lambda: page.evaluate(read), [[*QUESTION.values(), release, worker]])
    play(kernel, release, Takes("Yes"))
    until(page, lambda: page.evaluate(read), [])
    shown.close()
