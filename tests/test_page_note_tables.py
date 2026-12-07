"""Changes to a saved table in the Notes view of a session."""

import pytest
from playwright.sync_api import expect

from tests.page import Opened, Served
from tests.test_page_notes import SECOND, choose, kernel, local, opened, session, shown, view

__all__ = ["kernel", "local", "opened"]
"""The fixtures shared with the other Notes page tests."""

MARKS = ".q-changed, .q-added, .q-removed, ins.q-ins, del.q-del"
NESTED_SUMMARY = "<table><tbody><tr><td>Suma</td></tr></tbody></table>"


def test_a_reopened_table_marks_changed_values_in_their_own_cells(
    opened: Opened, kernel: Served
) -> None:
    page = opened.page
    table = (
        "<table><thead><tr><th scope='col'>Run</th><th scope='col'>Passed</th>"
        "<th scope='col'>Failed</th></tr></thead><tbody>"
        "<tr><th scope='row'>First</th><td>{}</td><td>{}</td></tr>"
        "<tr><th scope='row'>Second</th> <td><strong>{}</strong></td> <td>6</td></tr>"
        "<tr><th scope='row'>Third</th><td>7</td><td>8</td></tr></tbody></table>"
    )
    initial = kernel.call(
        "kernel.notes.create",
        {
            "title": "Synthetic results",
            "content": table.format(1, 23, 4),
            "session": session(kernel, "Planner"),
        },
    )
    choose(page, "Planner")
    tab = page.get_by_role("navigation", name="Notes").get_by_role(
        "button", name="Synthetic results"
    )
    tab.click()
    frame = shown(page)
    expect(frame.locator("tbody td")).to_have_text(["1", "23", "4", "6", "7", "8"])
    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()

    updated = kernel.call(
        "kernel.notes.write",
        {"id": initial["id"], "base": initial["version"], "content": table.format(12, 3, 5)},
    )
    assert updated["version"] == 2
    expect(tab.locator(".note-new")).to_be_visible(timeout=SECOND)
    tab.click()
    expect(frame.get_by_role("columnheader")).to_have_text(["Run", "Passed", "Failed"])
    expect(frame.get_by_role("rowheader")).to_have_text(["First", "Second", "Third"])
    first, second, third = [frame.locator("tbody tr").nth(i) for i in range(3)]
    expect(first.locator("td > ins.q-ins")).to_have_text(["12", "3"])
    expect(first.locator("td > del.q-del")).to_have_text(["1", "23"])
    expect(second.locator("td > strong > ins.q-ins")).to_have_text("5")
    expect(second.get_by_role("cell").nth(1)).to_have_text("6")
    expect(frame.locator("thead").locator(MARKS)).to_have_count(0)
    expect(third.locator(MARKS)).to_have_count(0)
    expect(third.get_by_role("cell")).to_have_text(["7", "8"])

    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()
    tab.click()
    expect(frame.locator("tbody td")).to_have_text(["12", "3", "5", "6", "7", "8"])
    expect(frame.locator(MARKS)).to_have_count(0)
    expect(tab.locator(".note-new")).to_have_count(0)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(("<p>1</p>", "23"), ("<p>12</p>", "3"), id="paragraph-around-value"),
        pytest.param(
            ("1", "23", "<p>Suma</p>"),
            ("12", "3", "<p>Suma</p>"),
            id="paragraph-in-unchanged-cell",
        ),
        pytest.param(
            ("1", "23", NESTED_SUMMARY),
            ("12", "3", NESTED_SUMMARY),
            id="nested-table-in-unchanged-cell",
        ),
    ],
)
def test_a_block_in_one_cell_does_not_hide_changes_in_adjacent_cells(
    opened: Opened, kernel: Served, before: tuple[str, ...], after: tuple[str, ...]
) -> None:
    page = opened.page
    headings = ["Passed", "Failed", "Summary"][: len(before)]
    control = ["7", "8", "9"][: len(before)]

    def row(tag: str, values: tuple[str, ...] | list[str]) -> str:
        return "<tr>" + "".join(f"<{tag}>{value}</{tag}>" for value in values) + "</tr>"

    def table(values: tuple[str, ...]) -> str:
        return (
            f"<table><thead>{row('th', headings)}</thead>"
            f"<tbody>{row('td', values)}{row('td', control)}</tbody></table>"
        )

    first = kernel.call(
        "kernel.notes.create",
        {
            "title": "Synthetic results",
            "content": table(before),
            "session": session(kernel, "Planner"),
        },
    )
    choose(page, "Planner")
    tab = page.get_by_role("navigation", name="Notes").get_by_role(
        "button", name="Synthetic results"
    )
    tab.click()
    frame = shown(page)
    current = frame.locator("tbody tr").first
    cells = current.locator(":scope > td")
    expected_tail = ["Suma"] if len(before) == 3 else []
    expect(cells).to_have_text(["1", "23", *expected_tail])
    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()

    updated = kernel.call(
        "kernel.notes.write",
        {"id": first["id"], "base": first["version"], "content": table(after)},
    )
    assert updated["version"] == 2
    expect(tab.locator(".note-new")).to_be_visible(timeout=SECOND)
    tab.click()
    expect(frame.get_by_role("columnheader")).to_have_text(headings)
    for index, (old, value) in enumerate((("1", "12"), ("23", "3"))):
        cell = cells.nth(index)
        expect(cell.locator("ins.q-ins")).to_have_text(value)
        expect(cell.locator("del.q-del")).to_have_text(old)
    expect(current.locator("p, table")).to_have_count(1)
    expect(current.locator(":scope > td:nth-child(3)").locator(MARKS)).to_have_count(0)
    expect(frame.locator("tbody tr").last.locator(MARKS)).to_have_count(0)

    view(page, "Chat")
    expect(page.locator("#note")).to_be_hidden()
    tab.click()
    expect(cells).to_have_text(["12", "3", *expected_tail])
    expect(frame.locator(MARKS)).to_have_count(0)
