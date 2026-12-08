"""The logic of the person's order of the sessions and their groups, run as modules in a
browser: the kernel's list with the sessions the page knows, a new group's draft, a folded
group's most urgent state, and the kernel call a drop or a step makes."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

SETUP = """
const model = await import('/session-groups-model.js');
const session = (id, state = 'idle') => ({
  id, name: id, state, created: `2026-12-08T09:0${id.length}:00Z`,
});
const sessions = ['a', 'b', 'c', 'd', 'e'].map((id) => session(id));
const group = (id, members, open = true) => ({
  group: { id, name: id.toUpperCase(), open, sessions: members },
});
const units = [
  { session: 'd' }, group('g1', ['c', 'gone', 'a']), { session: 'c' }, group('g2', [], false),
];
const arranged = model.arrange(units, sessions);
const shape = (list) => list.map((unit) => (unit.group
  ? [unit.group.id, unit.sessions.map((each) => each.id)] : unit.session.id));
"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    return page.evaluate(f"async () => {{ {SETUP} {body} }}")


def test_the_kernels_order_holds_each_known_session_once_and_new_ones_after_the_rest(
    page: Page,
) -> None:
    result = run(
        page,
        """
        return {
          arranged: shape(arranged),
          flat: model.flat(arranged).map((each) => each.id),
          shown: model.shown(arranged).map((each) => each.id),
          inGroup: [model.groupOf(arranged, 'a')?.id, model.groupOf(arranged, 'b')],
        };
        """,
    )
    assert result == {
        "arranged": ["d", ["g1", ["c", "a"]], ["g2", []], "b", "e"],
        "flat": ["d", "c", "a", "b", "e"],
        "shown": ["d", "c", "a", "b", "e"],
        "inGroup": ["g1", None],
    }


def test_a_new_groups_draft_takes_the_place_of_the_unit_it_is_made_before(page: Page) -> None:
    result = run(
        page,
        """
        return [
          shape(model.withDraft(arranged, { sessions: ['b', 'd'], before: 'b' })),
          shape(model.withDraft(arranged, { sessions: [], before: null })),
          shape(model.withDraft(arranged, { sessions: ['a'], before: 'g1' })),
        ];
        """,
    )
    assert result == [
        [["g1", ["c", "a"]], ["g2", []], ["", ["d", "b"]], "e"],
        [["", []], "d", ["g1", ["c", "a"]], ["g2", []], "b", "e"],
        ["d", ["", ["a"]], ["g1", ["c"]], ["g2", []], "b", "e"],
    ]


def test_a_folded_group_shows_the_most_urgent_state_of_its_sessions(page: Page) -> None:
    result = run(
        page,
        """
        const of = (...states) => model.urgentState(
          states.map((state, at) => session(`s${at}`, state)));
        return [of('idle', 'working', 'ended'), of('working', 'waiting'),
          of('ended', 'interrupted'), of('ended'), of()];
        """,
    )
    assert result == ["working", "waiting", "interrupted", "ended", None]


def test_a_drop_says_the_kernel_call_or_nothing_where_nothing_would_change(page: Page) -> None:
    result = run(
        page,
        """
        const drop = (dragged, target) => model.landing(dragged, arranged, target);
        return [
          drop({ session: 'b' }, { kind: 'above', ref: 'd' }),
          drop({ session: 'b' }, { kind: 'below', ref: 'g2' }),
          drop({ session: 'b' }, { kind: 'end' }),
          drop({ session: 'e' }, { kind: 'end' }),
          drop({ session: 'b' }, { kind: 'join', group: 'g1', ref: 'c', below: true }),
          drop({ session: 'c' }, { kind: 'join', group: 'g1', ref: 'a', below: false }),
          drop({ session: 'a' }, { kind: 'join', group: 'g1' }),
          drop({ session: 'a' }, { kind: 'join', group: 'g2' }),
          drop({ session: 'a' }, { kind: 'above', ref: 'b' }),
          drop({ session: 'b' }, { kind: 'make', ref: 'd' }),
          drop({ session: 'b' }, { kind: 'make', ref: 'b' }),
          drop({ group: 'g2' }, { kind: 'above', ref: 'g1' }),
          drop({ group: 'g1' }, { kind: 'below', ref: 'd' }),
          drop({ group: 'g1' }, { kind: 'end' }),
        ];
        """,
    )
    place = "kernel.sessionGroups.place"
    move = "kernel.sessionGroups.move"
    assert result == [
        {"method": place, "params": {"session": "b", "before": "d"}},
        None,
        {"method": place, "params": {"session": "b", "before": None}},
        None,
        {"method": place, "params": {"session": "b", "group": "g1", "before": "a"}},
        None,
        None,
        {"method": place, "params": {"session": "a", "group": "g2", "before": None}},
        {"method": place, "params": {"session": "a", "before": "b"}},
        {"make": {"sessions": ["d", "b"], "before": "d"}},
        None,
        {"method": move, "params": {"id": "g2", "before": "g1"}},
        None,
        {"method": move, "params": {"id": "g1", "before": None}},
    ]


def test_a_step_moves_one_place_within_the_group_or_the_list_and_stops_at_an_end(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const by = (dragged, step) => model.step(dragged, arranged, step)?.params ?? null;
        return [
          by({ session: 'a' }, -1), by({ session: 'c' }, -1), by({ session: 'c' }, 1),
          by({ session: 'b' }, -1), by({ session: 'e' }, 1), by({ session: 'd' }, 1),
          by({ group: 'g1' }, -1), by({ group: 'g2' }, 1), by({ group: 'g1' }, 1),
        ];
        """,
    )
    assert result == [
        {"session": "a", "group": "g1", "before": "c"},
        None,
        {"session": "c", "group": "g1", "before": None},
        {"session": "b", "before": "g2"},
        None,
        {"session": "d", "before": "g2"},
        {"id": "g1", "before": "d"},
        {"id": "g2", "before": "e"},
        {"id": "g1", "before": "b"},
    ]
