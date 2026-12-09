"""The keyboard shortcuts' table and logic, run as the page's modules in a browser: keys told
by their place on a Polish Mac layout and elsewhere, none taken from the agents' terminals,
the Mac's dead keys or the browser, where each key acts, and how the keys are named."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

MAC_POLISH = [
    ("Digit2", "2", "mod", "place"),
    ("KeyV", "√", "alt", "next"),
    ("KeyH", "˙", "alt", "chat"),
    ("KeyG", "©", "alt", "terminal"),
    ("KeyJ", "∆", "alt", "both"),
    ("KeyM", "µ", "alt", "note"),
    ("KeyK", "˚", "alt", "box"),
    ("Backslash", "«", "alt", "alone"),
    ("Digit0", "º", "alt", "full"),
    ("Digit3", "£", "alt", "tab"),
    ("Equal", "≠", "alt", "create"),
    ("Comma", "≤", "alt", "settings"),
    ("Slash", "÷", "alt", "shortcuts"),
    ("KeyR", "®", "alt", "talk"),
    ("IntlBackslash", "§", "alt", "talk"),
    ("KeyW", "∑", "alt", "read"),
    ("IntlBackslash", "§", "", "dictate"),
]
"""A key's place, what Option with it types on a Polish Mac layout, and its shortcut."""

TERMINALS = set("PODTYBF")
DEAD = {"KeyI", "KeyE", "KeyU", "KeyN", "Backquote"}
POLISH = set("ACELNOSXZ")
RESERVED = {"Tab", "F4", "F5", "ArrowLeft", "ArrowRight", "Home"}


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def keys(page: Page, body: str) -> Any:
    return page.evaluate(
        f"""async () => {{
            const keys = await import('/shortcut-keys.js');
            const press = (code, key, mods = '') => keys.shortcutOf({{
                type: 'keydown', code, key, isComposing: false, repeat: false,
                metaKey: mods.includes('meta'), ctrlKey: mods.includes('ctrl'),
                altKey: mods.includes('alt'), shiftKey: mods.includes('shift'),
            }});
            {body}
        }}"""
    )


def test_every_key_is_told_by_its_place_on_a_polish_mac_layout(page: Page) -> None:
    result = keys(
        page,
        f"""
        keys.useKeyboard(true, null);
        const found = {json.dumps(MAC_POLISH)}.map(([code, key, mods]) =>
            press(code, key, mods === 'mod' ? 'meta' : mods)?.id ?? null);
        return {{
            found,
            control: press('Digit2', '2', 'ctrl'),
            place: press('Digit9', '9', 'meta'),
            polish: ['KeyL', 'KeyS', 'KeyA', 'KeyZ'].map((code) => press(code, 'ł', 'alt')),
            terminal: ['KeyP', 'KeyO', 'KeyT', 'KeyB', 'KeyF', 'KeyD', 'KeyY']
                .map((code) => press(code, 'π', 'alt')),
            typed: press('Digit2', '2'),
            composing: keys.shortcutOf({{
                type: 'keydown', code: 'KeyH', key: '˙', altKey: true, isComposing: true,
            }}),
        }};
        """,
    )

    assert result["found"] == [shortcut for *_, shortcut in MAC_POLISH]
    assert result["control"] is None
    assert result["place"] == {"id": "place", "place": 9, "plain": False}
    assert result["polish"] == [None] * 4
    focus = {"id": "focus", "place": None, "plain": False, "terminal": False}
    assert result["terminal"] == [None, None, None, None, focus, None, None]
    assert result["typed"] is None
    assert result["composing"] is None


def test_elsewhere_the_places_go_with_control_and_the_section_key_only_by_what_it_types(
    page: Page,
) -> None:
    result = keys(
        page,
        """
        keys.useKeyboard(false, null);
        return {
            control: press('Digit3', '3', 'ctrl'),
            meta: press('Digit3', '3', 'meta'),
            alt: press('KeyH', 'h', 'alt'),
            altGraph: press('KeyH', 'h', 'ctrl alt'),
            lessThan: press('IntlBackslash', '<'),
            section: press('Backquote', '§'),
        };
        """,
    )

    assert result == {
        "control": {"id": "place", "place": 3, "plain": False},
        "meta": None,
        "alt": {"id": "chat", "place": None, "plain": False},
        "altGraph": None,
        "lessThan": None,
        "section": {"id": "dictate", "place": None, "plain": True},
    }


def test_no_key_belongs_to_the_terminals_a_mac_dead_key_or_the_browser(page: Page) -> None:
    table = keys(page, "return keys.SHORTCUTS.flatMap((group) => group.entries);")

    acting = [spec for entry in table if entry["id"] for spec in entry["keys"]]
    letters = {
        spec["code"].removeprefix("Key") for spec in acting if spec["code"].startswith("Key")
    }
    in_terminal = {
        spec["code"].removeprefix("Key")
        for spec in acting
        if spec["code"].startswith("Key") and spec.get("terminal", True)
    }
    assert {spec["mods"] for spec in acting} <= {"mod", "alt", ""}
    assert all(spec["code"].startswith("Digit") for spec in acting if spec["mods"] == "mod")
    assert all(spec["code"] == "Section" for spec in acting if spec["mods"] == "")
    assert not letters & POLISH
    assert not in_terminal & TERMINALS
    assert letters & TERMINALS == {"F"}
    assert not {spec["code"] for spec in acting} & (DEAD | RESERVED)
    ids = [entry["id"] for entry in table if entry["id"]]
    assert len(ids) == len(set(ids)) == 18


def test_a_key_acts_on_the_page_and_in_the_message_field_and_not_while_typing_elsewhere(
    page: Page,
) -> None:
    result = keys(
        page,
        """
        keys.useKeyboard(false, null);
        const places = ['page', 'box', 'terminal', 'field', 'settings', 'window'];
        const shortcuts = {
            view: press('KeyH', 'h', 'alt'), place: press('Digit1', '1', 'ctrl'),
            dictate: press('Backquote', '§'), settings: press('Comma', ',', 'alt'),
            shortcuts: press('Slash', '/', 'alt'), focus: press('KeyF', 'f', 'alt'),
        };
        return Object.fromEntries(Object.entries(shortcuts).map(([name, shortcut]) =>
            [name, places.filter((where) => keys.actsIn(shortcut, where))]));
        """,
    )

    assert result == {
        "view": ["page", "box", "terminal"],
        "place": ["page", "box", "terminal"],
        "dictate": ["page", "box"],
        "settings": ["page", "box", "terminal", "settings"],
        "shortcuts": ["page", "box", "terminal", "settings"],
        "focus": ["page", "box"],
    }


def test_keys_are_named_as_the_keyboard_in_use_shows_them(page: Page) -> None:
    result = keys(
        page,
        """
        const named = () => ({
            place: keys.keysText('place'), talk: keys.keysText('talk'),
            shortcuts: keys.keysText('shortcuts'), chat: keys.withKeys('Chat', 'chat'),
            aria: [keys.ariaKeys('chat'), keys.ariaKeys('place', 4), keys.ariaKeys('dictate')],
            none: keys.withKeys('Details', 'details'),
        });
        keys.useKeyboard(true, null);
        const mac = named();
        keys.useKeyboard(false, null);
        const other = named();
        keys.useKeyboard(false, new Map([['Slash', '-'], ['KeyH', 'h'], ['KeyR', 'r']]));
        const german = named();
        return { mac, other, german };
        """,
    )

    assert result["mac"] == {
        "place": "⌘1…9",
        "talk": "⌥R or ⌥§",
        "shortcuts": "⌥/",
        "chat": "Chat (⌥H)",
        "aria": ["Alt+H", "Meta+4", "§"],
        "none": "Details",
    }
    assert result["other"]["place"] == "Ctrl+1…9"
    assert result["other"]["chat"] == "Chat (Alt+H)"
    assert result["other"]["aria"] == ["Alt+H", "Control+4", "§"]
    assert result["german"]["shortcuts"] == "Alt+-"


def test_the_next_view_goes_round_and_the_last_answer_is_the_agents_newest(page: Page) -> None:
    result = keys(
        page,
        """
        const events = [
            { id: 'a', kind: 'message', sender: { kind: 'agent' } },
            { id: 'b', kind: 'tool', sender: { kind: 'agent' } },
            { id: 'c', kind: 'message', sender: { kind: 'agent' }, waiting: false },
            { id: 'd', kind: 'message', sender: { kind: 'person' } },
            { id: 'e', kind: 'message', sender: { kind: 'agent' }, waiting: true },
        ];
        const ids = ['chat', 'terminal', 'both', 'note'];
        return {
            next: [['chat', ids], ['note', ids], ['chat', ['chat']]]
                .map(([current, among]) => keys.nextView(among, current)),
            last: keys.lastAnswer(events)?.id, none: keys.lastAnswer([events[3]]),
        };
        """,
    )

    assert result == {"next": ["terminal", "chat", "chat"], "last": "c", "none": None}
