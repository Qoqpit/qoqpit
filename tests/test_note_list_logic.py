"""The logic of the list of every note, run as modules in a browser: the groups with their
notes newest change first, the search over titles and holders' names, the time a row says,
and where a dragged note or group lands."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

SETUP = """
const model = await import('/note-list-model.js');
const note = (id, minute, holders = [], title = `Note ${id}`) => ({
  id, title, holders, writer: holders[0] ?? null, version: 1,
  created: '2026-12-08T09:00:00Z', updated: `2026-12-08T09:${String(minute).padStart(2, '0')}:00Z`,
});
const all = new Map([
  note('a', 1, ['s1'], 'Login plan'), note('b', 2, ['s2'], 'Review'), note('c', 3), note('d', 4),
].map((each) => [each.id, each]));
const names = { s1: 'Planner', s2: 'Reviewer' };
const nameOf = (id) => names[id] ?? null;
const shape = (units) => units.map((unit) => (unit.note ? unit.note.id
  : [unit.group.name, unit.open ?? unit.group.open, unit.notes.map((each) => each.id)]));
"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    return page.evaluate(f"async () => {{ {SETUP} {body} }}")


def test_groups_hold_their_notes_newest_change_first_and_the_rest_follow(page: Page) -> None:
    result = run(
        page,
        """
        const groups = [
          { id: 'g1', name: 'Work', open: true, notes: ['a', 'gone', 'b'] },
          { id: 'g2', name: 'Later', open: false, notes: ['b', 'c'] },
        ];
        return shape(model.arrange(all, groups));
        """,
    )
    assert result == [["Work", True, ["b", "a"]], ["Later", False, ["c"]], "d"]


def test_the_search_matches_titles_and_holders_and_opens_the_groups_it_finds_in(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const units = model.arrange(all, [
          { id: 'g1', name: 'Work', open: false, notes: ['a', 'c'] },
          { id: 'g2', name: 'Empty', open: true, notes: [] },
        ]);
        const shown = (text) => shape(model.shownUnits(units, model.searched(text), nameOf));
        return [shown(''), shown('  LOGIN '), shown('reviewer'), shown('nothing')];
        """,
    )
    assert result == [
        [["Work", False, ["c", "a"]], ["Empty", True, []], "d", "b"],
        [["Work", True, ["a"]]],
        ["b"],
        [],
    ]


def test_a_row_says_how_long_ago_and_who_wrote_the_note(page: Page) -> None:
    result = run(
        page,
        """
        const at = Date.parse('2026-12-08T12:00:00Z');
        const ago = (iso) => model.ago(iso, at);
        return {
          times: [ago('2026-12-08T11:59:31Z'), ago('2026-12-08T11:15:00Z'),
            ago('2026-12-08T02:00:00Z'), ago('2026-12-05T12:00:00Z')],
          old: ago('2026-11-01T12:00:00Z') === new Date('2026-11-01T12:00:00Z')
            .toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
          lines: [model.changedLine({ ...all.get('a'), updated: '2026-12-08T11:58:00Z' },
            nameOf, at).text, model.writerName(all.get('c'), nameOf),
            model.writerName({ ...all.get('c'), writer: 'gone' }, nameOf)],
        };
        """,
    )
    assert result == {
        "times": ["now", "45m", "10h", "3d"],
        "old": True,
        "lines": ["2m · Planner", "another client", "a removed session"],
    }


def test_a_dragged_note_joins_a_group_makes_one_or_leaves_its_own(page: Page) -> None:
    result = run(
        page,
        """
        const groups = [{ id: 'g1', name: 'Work', open: true, notes: ['a'] }];
        return [
          model.noteDrop('c', groups, { group: 'g1' }),
          model.noteDrop('a', groups, { group: 'g1' }),
          model.noteDrop('c', groups, { note: 'd' }),
          model.noteDrop('c', groups, { note: 'c' }),
          model.noteDrop('a', groups, {}),
          model.noteDrop('c', groups, {}),
        ];
        """,
    )
    assert result == [
        {"kind": "join", "group": "g1"},
        None,
        {"kind": "make", "notes": ["d", "c"]},
        None,
        {"kind": "leave"},
        None,
    ]


def test_a_dragged_or_stepped_group_lands_before_the_group_it_is_moved_to(page: Page) -> None:
    result = run(
        page,
        """
        const order = ['g1', 'g2', 'g3'];
        return {
          dragged: [
            model.groupDrop('g3', order, 'g1', false),
            model.groupDrop('g1', order, 'g2', true),
            model.groupDrop('g1', order, null, true),
            model.groupDrop('g1', order, 'g2', false),
            model.groupDrop('g2', order, 'g2', true),
            model.groupDrop('g3', order, null, true),
          ],
          stepped: [
            model.stepped('g2', order, -1), model.stepped('g2', order, 1),
            model.stepped('g1', order, -1), model.stepped('g3', order, 1),
          ],
        };
        """,
    )
    assert result == {
        "dragged": [{"before": "g1"}, {"before": "g3"}, {"before": None}, None, None, None],
        "stepped": [{"before": "g1"}, {"before": None}, None, None],
    }
