"""The Set-up page of the settings in a browser, against a kernel with the fake harness and
place, a stand-in plugin's lines and stand-ins for the browser's speech: every part's line
in words with its state, why, what to do and its button, grouped; read again on opening
and on Check again; a broken line in the warning sign by Settings, which opens the page,
and a missing one not there; the voice line from this browser and the setting; and its
looks in the light and the dark theme, in a wide and a narrow window."""

import os
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harness_setup import HarnessSetup
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.kernel.setup_lines import SETUP, SetupButton, SetupLine
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.page import Opened, Served, served
from tests.page_modules import modules
from tests.test_page_session_changes import Scheme

STAND_INS = Path(__file__).with_name("voice_stand_ins.js")
NO_LISTENING = "delete window.SpeechRecognition; delete window.webkitSpeechRecognition;"
NO_VOICES = """window.__voices = speechSynthesis.getVoices();
speechSynthesis.getVoices = () => [];"""
VOICES_ARRIVE = """() => {
    speechSynthesis.getVoices = () => window.__voices;
    speechSynthesis.dispatchEvent(new Event('voiceschanged'));
}"""
BROKEN = HarnessSetup(installed=True, problem="/usr/local/bin/fake cannot be run.")
LOST = PlaceState(reachable=False, reason="the network is down")


class Queue:
    """A stand-in plugin's set-up lines: one ready, one missing, one broken."""

    id = "queue"

    async def lines(self) -> Sequence[SetupLine]:
        return [
            SetupLine(id="queue.ready", title="Queue", state="ready", reason="Set up."),
            SetupLine(
                id="queue.token",
                title="Queue token",
                state="missing",
                reason="No token is set, so the queue reads nothing.",
                todo="Set the token in Queue's settings.",
                button=SetupButton(label="Open its settings", page="no-such-page"),
            ),
            SetupLine(
                id="queue.store",
                title="Queue store",
                state="broken",
                reason="The store refuses writes: the disk is full.",
                todo="Free some room on the disk.",
            ),
        ]


@pytest.fixture
def lab() -> FakePlace:
    """A place a session worked in, which cannot be reached now."""
    place = FakePlace("lab", "Lab machine")
    place.reachable = LOST
    return place


@pytest.fixture
def kernel(tmp_path: Path, lab: FakePlace, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.delenv(name, raising=False)

    async def prepare(kernel: Kernel) -> None:
        kernel.contributions.add(SETUP, "queue", Queue())
        kernel.contributions.add(PLACES, "lab-place", lab)
        kernel.place_changed("lab", LOST)

    with served(tmp_path / "data", free_port(), FakeHarness(), prepare) as it:
        yield it


def opened(
    browser: Browser, kernel: Served, *scripts: str, width: int = 1200, scheme: Scheme = "light"
) -> Opened:
    context = browser.new_context(
        viewport={"width": width, "height": 860}, color_scheme=scheme, locale="en-US"
    )
    context.add_init_script("\n".join((STAND_INS.read_text(), *scripts)))
    return Opened(context, kernel.address)


def setup_page(page: Page) -> None:
    if not page.locator("#open-settings").is_visible():
        page.get_by_role("button", name="Show the sidebar").click()
    page.click("#open-settings")
    page.click(".set-item[data-page=setup]")
    expect(page.locator("#settings-page-title")).to_have_text("Set-up")
    expect(page.locator(".setup-line").first).to_be_visible()


def line(page: Page, id: str) -> Any:
    return page.locator(f'.setup-line[data-id="{id}"]')


def test_each_part_s_line_says_its_state_why_and_what_to_do_with_its_button(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    setup_page(page)

    expect(page.locator(".setup-group-title")).to_have_text(
        ["Harnesses", "Places", "Data", "Voice", "Plugins"]
    )
    fake = line(page, "harness.fake")
    expect(fake).to_have_attribute("data-state", "ready")
    expect(fake.locator(".setup-state")).to_have_text("Ready")
    expect(fake.locator(".setup-reason")).to_have_text(
        "Installed, version 1.0.0; a login is set up. "
        "Whether it is still valid is not checked here; a session shows it."
    )
    expect(fake.locator("button")).to_have_count(0)
    lab = line(page, "place.lab")
    expect(lab.locator(".setup-state")).to_have_text("Broken")
    expect(lab.locator(".setup-reason")).to_have_text("Cannot be reached: the network is down.")
    expect(lab.locator(".setup-todo")).to_have_text(
        "Check its machine and its connection, then check again."
    )
    expect(line(page, "place.fake").locator(".setup-state")).to_have_text("Ready")
    voice = line(page, "voice")
    expect(voice.locator(".setup-reason")).to_have_text("This browser listens and reads aloud.")
    token = line(page, "queue.token")
    expect(token.locator(".setup-state")).to_have_text("Missing")
    expect(token.locator(".setup-todo")).to_have_text("Set the token in Queue's settings.")
    expect(token.locator("button")).to_have_count(0)
    expect(line(page, "queue.store").locator(".setup-state")).to_have_text("Broken")
    summary = page.locator(".setup-summary .set-label")
    expect(summary).to_have_text(re.compile(r"^2 broken · \d+ missing$"))

    copy = line(page, "copy")
    expect(copy.locator(".setup-state")).to_have_text("Missing")
    copy.get_by_role("button", name="Open Backups: Copy of the data outside this computer").click()
    expect(page.locator("#settings-page-title")).to_have_text("Backups")
    shown.close()


def test_it_reads_again_on_opening_and_on_check_again(browser: Browser, kernel: Served) -> None:
    shown = opened(browser, kernel)
    page = shown.page
    setup_page(page)
    fake = line(page, "harness.fake")
    expect(fake).to_have_attribute("data-state", "ready")

    kernel.harness.setup = BROKEN
    page.get_by_role("button", name="Check again").click()
    expect(fake).to_have_attribute("data-state", "broken")
    expect(fake.locator(".setup-reason")).to_have_text("/usr/local/bin/fake cannot be run.")

    kernel.harness.setup = HarnessSetup(installed=True, login=False, sign_in="Sign in.")
    page.click("#settings-close")
    setup_page(page)
    expect(fake).to_have_attribute("data-state", "missing")
    expect(fake.locator(".setup-todo")).to_have_text("Sign in.")
    shown.close()


def test_a_broken_line_shows_in_the_warning_sign_and_a_missing_one_does_not(
    browser: Browser, kernel: Served, lab: FakePlace
) -> None:
    kernel.run(lambda: reached(kernel, lab))
    kernel.harness.setup = BROKEN
    shown = opened(browser, kernel)
    page = shown.page
    sign = page.locator("#problems")

    expect(sign).to_have_attribute(
        "title",
        "2 problems, click to open Settings:\n"
        "Fake: /usr/local/bin/fake cannot be run.\n"
        "Queue store: The store refuses writes: the disk is full.",
    )
    sign.click()
    expect(page.locator("#settings-page-title")).to_have_text("Set-up")
    expect(line(page, "harness.fake")).to_have_attribute("data-state", "broken")

    page.click("#settings-close")
    kernel.harness.setup = HarnessSetup(installed=False)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(sign).to_have_attribute(
        "title",
        "1 problem, click to open Settings:\n"
        "Queue store: The store refuses writes: the disk is full.",
    )
    shown.close()


async def reached(kernel: Served, lab: FakePlace) -> None:
    assert kernel.kernel is not None
    lab.reachable = PlaceState(reachable=True)
    kernel.kernel.place_changed("lab", lab.reachable)


def test_the_voice_line_follows_this_browser_and_the_setting(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel, NO_LISTENING)
    page = shown.page
    setup_page(page)
    voice = line(page, "voice")
    expect(voice).to_have_attribute("data-state", "missing")
    expect(voice.locator(".setup-reason")).to_have_text(
        "This browser reads aloud but has no built-in listening."
    )
    expect(voice.locator(".setup-todo")).to_have_text(
        "Use a browser with built-in speech, such as Chrome, Edge or Safari."
    )

    kernel.call("kernel.settings.set", {"key": "kernel.voice", "value": False})
    page.get_by_role("button", name="Check again").click()
    expect(voice.locator(".setup-reason")).to_have_text("The voice is off.")
    voice.get_by_role("button", name="Open Voice: Voice on this device").click()
    expect(page.locator("#settings-page-title")).to_have_text("Voice")
    shown.close()


def test_speech_without_a_voice_is_not_ready_until_the_browser_s_voices_arrive(
    browser: Browser, kernel: Served
) -> None:
    shown = opened(browser, kernel, NO_VOICES)
    page = shown.page
    setup_page(page)
    voice = line(page, "voice")
    expect(voice).to_have_attribute("data-state", "missing")
    expect(voice.locator(".setup-reason")).to_have_text(
        "This browser listens, but it offers no voice to read aloud with."
    )
    expect(voice.locator(".setup-todo")).to_contain_text("Add a speech voice")

    page.evaluate(VOICES_ARRIVE)
    expect(voice).to_have_attribute("data-state", "ready")
    expect(voice.locator(".setup-reason")).to_have_text("This browser listens and reads aloud.")
    assert shown.console == []
    shown.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1200, 560])
def test_it_looks_right_in_both_themes_in_a_wide_and_a_narrow_window(
    browser: Browser, kernel: Served, scheme: Scheme, width: int, tmp_path: Path
) -> None:
    """Its screenshots go to the folder `QOQPIT_SHOTS` names, for a person to look at."""
    kernel.harness.setup = BROKEN
    shown = opened(browser, kernel, width=width, scheme=scheme)
    page = shown.page
    setup_page(page)
    expect(page.locator(".setup-summary .set-label")).not_to_have_text("Checking…")
    body = page.locator(".set-main")
    fits: bool = body.evaluate("(node) => node.scrollWidth <= node.clientWidth")
    danger = page.evaluate(
        "getComputedStyle(document.documentElement).getPropertyValue('--danger').trim()"
    )
    mark = line(page, "harness.fake").locator(".setup-mark")
    colour = mark.evaluate("(node) => getComputedStyle(node).color")
    probe = page.evaluate(
        """(value) => { const node = document.createElement('span'); node.style.color = value;
        document.body.append(node); const seen = getComputedStyle(node).color; node.remove();
        return seen; }""",
        danger,
    )
    shots = Path(os.environ.get("QOQPIT_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    page.locator("#settings").screenshot(path=shots / f"setup-{scheme}-{width}.png")
    body.evaluate("(node) => node.scrollTo(0, node.scrollHeight)")
    page.locator("#settings").screenshot(path=shots / f"setup-{scheme}-{width}-end.png")

    assert fits
    assert colour == probe
    assert shown.console == []
    shown.close()


def test_the_page_s_logic_words_the_voice_groups_the_lines_and_sums_them_up(
    browser: Browser,
) -> None:
    with modules(browser) as page:
        found: list[Any] = page.evaluate(
            """async () => {
                const setup = await import('/setup-page.js');
                const { canSpeak } = await import('/voice-model.js');
                const { voiceLine, grouped, summary, voiceProblems } = setup;
                const speaker = (available, voices) => ({ available, voices: () => voices });
                const on = { on: true, listens: true, reads: true, secure: true };
                const lines = [
                    voiceLine(on),
                    voiceLine({ ...on, on: false }),
                    voiceLine({ ...on, secure: false }),
                    voiceLine({ ...on, listens: false, reads: false }),
                    voiceLine({ ...on, reads: false }),
                    voiceLine({ ...on, speech: true, reads: false }),
                    voiceLine({ ...on, listens: false, speech: true, reads: false }),
                ];
                const parts = [
                    { id: 'p', group: 'plugin', state: 'ready' },
                    { id: 'c', group: 'copy', state: 'missing' },
                    { id: 'h', group: 'harness', state: 'broken' },
                    { id: 'x', group: 'place', state: 'unknown' },
                ];
                return [
                    lines.map((line) => [line.state, line.reason, line.button?.page ?? null]),
                    grouped([...parts, lines[0]])
                        .map((group) => [group.title, group.lines.map((each) => each.id)]),
                    summary(parts),
                    summary([parts[0]]),
                    voiceProblems(lines[2]),
                    voiceProblems(lines[1]),
                    [speaker(true, []), speaker(true, [{}]), speaker(false, [])].map(canSpeak),
                ];
            }"""
        )

    assert found[0] == [
        ["ready", "This browser listens and reads aloud.", None],
        ["missing", "The voice is off.", "voice"],
        [
            "broken",
            "The page is not served over HTTPS, so the browser does not let it listen.",
            None,
        ],
        ["missing", "This browser has no built-in speech.", None],
        ["missing", "This browser listens but cannot read aloud.", None],
        ["missing", "This browser listens, but it offers no voice to read aloud with.", None],
        [
            "missing",
            "This browser has no built-in listening and offers no voice to read aloud with.",
            None,
        ],
    ]
    assert found[1] == [
        ["Harnesses", ["h"]],
        ["Places", ["x"]],
        ["Data", ["c"]],
        ["Voice", ["voice"]],
        ["Plugins", ["p"]],
    ]
    assert found[2] == {"head": "1 broken · 1 missing", "detail": "1 of 4 ready", "state": "broken"}
    assert found[3] == {
        "head": "Nothing broken or missing",
        "detail": "1 of 1 ready",
        "state": "ready",
    }
    assert found[4] == [
        {
            "source": "setup",
            "id": "voice",
            "title": "Voice on this device",
            "reason": "The page is not served over HTTPS, so the browser does not let it listen.",
            "page": "setup",
        }
    ]
    assert found[5] == []
    assert found[6] == [False, True, False]
