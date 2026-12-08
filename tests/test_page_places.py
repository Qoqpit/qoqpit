"""The places in the page, in a browser against a kernel with stand-in places: the Places
section of the sidebar with each place's kind, state and sessions, a place's page with New
session there, Stop and Delete asked first naming the sessions they end, New place drawn
from the providers' forms with a refusal and its figures, a place followed while it settles,
and Settings → Places."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.place_lifecycle import (
    LIFECYCLE_PROVIDERS,
    LifecycleError,
    MachineDescription,
    ManagedPlace,
)
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.place_lifecycle import FakeLifecycleProvider, FakeManagedPlace
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.page import Opened, Served, choose_agent, served
from tests.page_modules import modules, run


@dataclass
class Stage:
    """The stand-ins the kernel was prepared with."""

    providers: list[FakeLifecycleProvider] = field(default_factory=list)

    @property
    def provider(self) -> FakeLifecycleProvider:
        return self.providers[0]

    async def prepare(self, kernel: Kernel) -> None:
        def register(place: ManagedPlace) -> None:
            kernel.contributions.add(PLACES, "test", place)

        provider = FakeLifecycleProvider(register, kernel.phase_changed)
        self.providers.append(provider)
        kernel.contributions.add(LIFECYCLE_PROVIDERS, "test", provider)
        build = await provider.create(MachineDescription(name="Build machine"))
        await build.settle("running")
        borrowed = FakeManagedPlace("borrowed", "Borrowed", kernel.phase_changed, made=False)
        register(borrowed)
        await borrowed.settle("running")
        params = {"harness": "fake", "place": build.id, "folder": "/w", "name": "Release notes"}
        await kernel.call("kernel.sessions.create", params)


@pytest.fixture
def stage() -> Stage:
    return Stage()


@pytest.fixture
def lost() -> FakePlace:
    place = FakePlace()
    place.reachable = PlaceState(reachable=False, reason="the cable is out")
    return place


@pytest.fixture
def kernel(tmp_path: Path, stage: Stage, lost: FakePlace) -> Iterator[Served]:
    with served(tmp_path / "data", free_port(), FakeHarness(), stage.prepare, lost) as serving:
        yield serving


@pytest.fixture
def opened(browser: Browser, kernel: Served) -> Iterator[Opened]:
    opened = Opened(browser.new_context(color_scheme="light"), kernel.address)
    yield opened
    opened.close()


def row(page: Page, name: str) -> Locator:
    return page.locator("#place-rows .place-row", has=page.get_by_text(name, exact=True))


def test_the_section_lists_every_place_and_a_place_opens_its_page(opened: Opened) -> None:
    page = opened.page
    build = row(page, "Build machine")
    expect(build).to_contain_text("Fake")
    expect(build.locator(".place-state")).to_have_text("Running · 1")
    expect(row(page, "This computer")).to_contain_text("Kernel")
    expect(row(page, "This computer").locator(".place-state")).to_have_text("Running · 0")
    expect(row(page, "Fake place").locator(".place-state")).to_have_text("Unreachable · 0")
    lost = page.locator(".place-item", has=page.get_by_text("Fake place", exact=True))
    expect(lost.locator(".place-reason")).to_have_text("the cable is out")
    expect(page.locator("#place-rows .place-row")).to_have_count(5)

    build.click()
    expect(build).to_have_attribute("aria-current", "page")
    expect(page.locator("#title")).to_have_text("Build machine")
    view = page.locator(".place-page")
    expect(view.locator(".place-facts")).to_contain_text("Running")
    expect(view.locator(".place-facts")).to_contain_text("Fake · In memory")
    expect(view.locator(".place-facts")).to_contain_text("1 session")
    expect(view.locator(".place-facts")).to_contain_text("Made by Qoqpit")
    expect(view.locator(".place-session")).to_contain_text("Release notes")
    expect(view.get_by_role("button", name="Stop")).to_be_visible()
    expect(view.get_by_role("button", name="Delete")).to_be_visible()

    view.get_by_role("button", name="New session").click()
    dialog = page.locator("#create-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("select[name=place]")).to_have_value("fake-1")
    dialog.get_by_role("button", name="Cancel").click()

    view.locator(".place-session", has_text="Release notes").click()
    expect(page.locator("#title")).to_have_text("Release notes")
    expect(page.locator(".place-page")).to_have_count(0)
    expect(build).not_to_have_attribute("aria-current", "page")


def test_a_place_rows_menu_offers_its_page_new_session_and_its_actions(opened: Opened) -> None:
    page = opened.page
    row(page, "Build machine").click(button="right")
    items = page.get_by_role("menuitem")
    expect(items).to_have_text(["Show", "New session here", "Stop", "Delete"])
    page.get_by_role("menuitem", name="New session here").click()
    dialog = page.locator("#create-dialog")
    expect(dialog.locator("select[name=place]")).to_have_value("fake-1")
    choose_agent(dialog, "fake")
    expect(dialog.locator("input[name=harness]:checked")).to_have_value("fake")
    dialog.get_by_role("button", name="Cancel").click()

    row(page, "This computer").click(button="right")
    expect(items).to_have_text(["Show", "New session here"])
    page.keyboard.press("Escape")
    page.locator("#places-title").click(button="right")
    page.get_by_role("menuitem", name="New place").click()
    expect(page.locator("#new-place-dialog")).to_be_visible()
    page.locator("#new-place-dialog > .close").click()
    expect(page.locator("#new-place-dialog")).to_be_hidden()


def test_the_kernels_computer_and_a_borrowed_machine_offer_no_delete(opened: Opened) -> None:
    page = opened.page
    row(page, "This computer").click()
    actions = page.locator(".place-page .place-actions button")
    expect(actions).to_have_text(["New session"])
    row(page, "Borrowed").click()
    expect(page.locator("#title")).to_have_text("Borrowed")
    expect(actions).to_have_text(["New session", "Stop"])


def test_stop_asks_first_and_the_page_follows_the_machine_as_it_settles(
    opened: Opened, kernel: Served, stage: Stage
) -> None:
    page = opened.page
    row(page, "Build machine").click()
    view = page.locator(".place-page")
    view.get_by_role("button", name="Stop").click()
    dialog = page.locator("#place-dialog")
    expect(dialog.locator("#place-dialog-title")).to_have_text("Stop “Build machine”?")
    expect(dialog.locator(".place-ending li")).to_have_count(1)
    expect(dialog.locator(".place-ending li")).to_contain_text("Release notes")
    dialog.get_by_role("button", name="Cancel").click()
    expect(row(page, "Build machine").locator(".place-state")).to_have_text("Running · 1")

    view.get_by_role("button", name="Stop").click()
    dialog.get_by_role("button", name="Stop machine").click()
    expect(dialog).to_be_hidden()
    expect(row(page, "Build machine").locator(".place-state")).to_have_text("Stopping… · 1")
    expect(row(page, "Build machine").locator(".spinner")).to_have_count(1)
    expect(view.locator(".place-banner")).to_contain_text(
        "Waiting for Fake to stop this machine. This page updates by itself; you can stay here"
        " or go on working."
    )
    machine = stage.provider.places[0]
    kernel.run(lambda: machine.settle("stopped"))
    expect(row(page, "Build machine").locator(".place-state")).to_have_text("Stopped · 1")
    expect(view.locator(".place-facts")).to_contain_text("Stopped at ")
    expect(view.locator(".place-banner")).to_have_count(0)
    expect(view.locator(".place-actions button")).to_have_text(["Start", "Delete"])
    view.get_by_role("button", name="Start").click()
    expect(row(page, "Build machine").locator(".place-state")).to_contain_text("Starting…")
    kernel.run(lambda: machine.settle("running"))
    expect(row(page, "Build machine").locator(".place-state")).to_contain_text("Running")


def test_delete_asks_first_and_ends_the_sessions_it_names(opened: Opened, stage: Stage) -> None:
    page = opened.page
    row(page, "Build machine").click()
    page.locator(".place-page").get_by_role("button", name="Delete").click()
    dialog = page.locator("#place-dialog")
    expect(dialog.locator("#place-dialog-title")).to_have_text("Delete “Build machine”?")
    expect(dialog.locator("#place-dialog-text")).to_have_text(
        "The machine goes with its disk. These sessions end:"
    )
    expect(dialog.locator(".place-ending li")).to_contain_text(["Release notes"])
    dialog.get_by_role("button", name="Delete machine").click()
    expect(dialog).to_be_hidden()
    expect(row(page, "Build machine").locator(".place-state")).to_have_text("Deleting… · 0")
    assert stage.provider.places[0].machine.phase == "deleting"


def test_new_place_offers_the_providers_forms_and_shows_a_refusal(
    opened: Opened, kernel: Served, stage: Stage
) -> None:
    page = opened.page
    stage.provider.refusal = LifecycleError(
        "Fake has 3 of 3 running machines. Stop one, then try again.",
        kind="running",
        count=3,
        limit=3,
    )
    page.locator("#new-place").click()
    dialog = page.locator("#new-place-dialog")
    expect(dialog.locator(".place-kind-name")).to_contain_text(["Container", "Fake", "SSH"])
    dialog.locator(".place-kind-card", has_text="SSH").click()
    expect(dialog.locator(".place-fields .field")).to_have_count(3)
    expect(dialog.get_by_label("Address")).to_have_accessible_description(
        "An alias from your SSH configuration, or user@host with :port if not 22."
    )
    dialog.locator(".place-kind-card", has_text="Fake").click()
    expect(dialog.get_by_label("Size")).to_have_value("small")
    dialog.get_by_label("Name").fill("Disposable")
    dialog.get_by_role("button", name="Create place").click()
    refusal = dialog.locator(".place-refusal")
    expect(refusal).to_contain_text("Fake refused to create the place.")
    expect(refusal).to_contain_text("Fake has 3 of 3 running machines. Stop one, then try again.")
    expect(dialog.get_by_label("Name")).to_have_value("Disposable")

    stage.provider.refusal = None
    dialog.get_by_role("button", name="Create place").click()
    expect(dialog).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Disposable")
    expect(row(page, "Disposable").locator(".place-state")).to_have_text("Starting… · 0")
    expect(page.locator(".place-page .place-banner")).to_contain_text("Waiting for Fake to start")
    made = stage.provider.places[-1]
    kernel.run(lambda: made.settle("running"))
    expect(row(page, "Disposable").locator(".place-state")).to_have_text("Running · 0")
    expect(page.locator(".place-page .place-banner")).to_have_count(0)


def test_settings_lists_the_places_as_rows_with_add_a_place(opened: Opened) -> None:
    page = opened.page
    page.locator("#open-settings").click()
    page.locator(".set-item[data-page=places]").click()
    rows = page.locator(".place-setting")
    expect(rows).to_have_count(5)
    built = rows.filter(has_text="Build machine")
    expect(built.locator(".place-pill")).to_have_text("Fake")
    expect(built.get_by_role("button", name="Delete machine")).to_be_visible()
    expect(page.locator(".place-setting[data-id=local] button")).to_have_text(["Show"])
    # The Place state plugin measures the kernel's computer; its figures come within a poll.
    figures = page.locator(".place-setting[data-id=local] .place-figures")
    expect(figures).to_contain_text(re.compile(r"Disk [\d.]+ of [\d.]+ GB"), timeout=15_000)
    expect(figures).to_contain_text("Memory")
    expect(rows.filter(has_text="Fake place")).to_contain_text("Unreachable: the cable is out")
    page.get_by_role("button", name="Add a place").click()
    expect(page.locator("#new-place-dialog")).to_be_visible()
    page.locator("#new-place-dialog").get_by_role("button", name="Cancel").click()
    built.get_by_role("button", name="Show").click()
    expect(page.locator("#settings")).to_be_hidden()
    expect(page.locator("#title")).to_have_text("Build machine")


MODEL_CHECKS = """
const m = await import('/places-model.js');
const removal = { action: 'Delete machine', effect: 'Gone.' };
const about = { kind: 'K', icon: 'cloud', delete: removal };
const running = { id: 'a', name: 'A', reachable: true, machine: { phase: 'running' }, about };
const sessions = [
  { id: 's1', place: 'a', state: 'working', name: 'One' },
  { id: 's2', place: 'a', state: 'waiting', name: 'Two' },
  { id: 's3', place: 'a', state: 'ended', name: 'Three' },
  { id: 's4', place: 'b', state: 'idle', name: 'Four' },
];
const lost = { id: 'b', name: 'B', reachable: false, reason: 'no route' };
const own = { id: 'c', name: 'C', reachable: true, about: { kind: 'Kernel', own: true } };
const stopped = { ...running, machine: { phase: 'stopped' } };
const kept = { ...own, machine: { phase: 'running', protected: true } };
const fields = [{ key: 'name' }, { key: 'size' }, { key: 'note' }];
const disk = { used: 38e9, free: 2e9, total: 40e9 };
const memory = { total: 16e9, available: 9.8e9 };
const ona = 'Ona has 3 of 3 running environments.';
return {
  running: m.placeState(running, sessions),
  lost: m.placeState(lost, sessions),
  own: m.placeState(own, []).label,
  starting: m.placeState({ ...running, machine: { phase: 'starting' } }).settling,
  actions: m.placeActions(running).map((each) => each.action),
  stopped: m.placeActions(stopped).map((each) => each.action),
  ownActions: m.placeActions(kept),
  asked: m.confirmation(running, 'delete', sessions),
  refused: m.refusal({ data: { reason: 'Limit.', count: 3, limit: 3, kind: 'running' } }),
  said: m.refusal({ data: { reason: ona, count: 3, limit: 3 } }).counts,
  values: m.formValues({ id: 'p', form: { fields } }, { name: ' X ', size: 'large', note: ' ' }),
  shown: m.resources({ state: 'measured', disk, diskWarning: 'Nearly full', memory }),
  asleep: m.resources({ state: 'asleep', reason: 'its machine is stopped' }),
  icon: [m.placeIcon(running), m.placeIcon(lost)],
};
"""


def test_the_places_words_come_from_the_place_and_its_sessions(browser: Browser) -> None:
    with modules(browser) as page:
        found = run(page, MODEL_CHECKS)

    assert found["running"] == {
        "label": "Running",
        "dot": "waiting",
        "settling": False,
        "phase": "running",
        "reason": None,
    }
    assert found["lost"]["label"] == "Unreachable"
    assert (found["lost"]["dot"], found["lost"]["reason"]) == ("failed", "no route")
    assert found["own"] == "Running"
    assert found["starting"] is True
    assert found["actions"] == ["stop", "delete"]
    assert found["stopped"] == ["start", "delete"]
    assert found["ownActions"] == []
    assert [session["name"] for session in found["asked"]["sessions"]] == ["One", "Two"]
    assert found["asked"]["text"] == "Gone. These sessions end:"
    assert found["refused"] == {"reason": "Limit.", "counts": "3 of 3 running in use"}
    assert found["said"] is None
    assert found["values"] == {"provider": "p", "name": "X", "options": {"size": "large"}}
    assert [(row["label"], row["value"], row["warning"]) for row in found["shown"]["rows"]] == [
        ("Disk", "38 of 40 GB", "Nearly full"),
        ("Memory", "6.2 of 16 GB", None),
    ]
    assert found["asleep"] == {"rows": [], "unmeasured": "its machine is stopped"}
    assert found["icon"] == ["globe", "computer"]
