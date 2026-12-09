"""The logic of the list over the message field, in a browser without a kernel: the word at
the cursor that starts with a sign, the commands and skills that fit it (after `$` the skills
taken after it alone), the sessions that fit a `#`, what a chosen row puts into the text and
the tag at a command's end."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def evaluate(page: Page, body: str) -> Any:
    return page.evaluate(
        f"""async () => {{
            const list = await import('/command-list.js');
            {body}
        }}"""
    )


def test_only_a_word_that_starts_with_a_sign_at_the_cursor_counts(page: Page) -> None:
    words = evaluate(
        page,
        """const at = (value, start = value.length, end = start) => list.wordAt(value, start, end);
        return {
            start: at('/re'),
            after: at('Ask #Bu'),
            dollar: at('use $rel'),
            inside: at('/review now', 3),
            path: at('see src/app'),
            spaced: at('/review '),
            selected: at('/review', 1, 4),
            before: at('/re', 0),
            alone: at('/'),
        };""",
    )

    assert words["start"] == {"sign": "/", "query": "re", "start": 0, "end": 3}
    assert words["after"] == {"sign": "#", "query": "Bu", "start": 4, "end": 7}
    assert words["dollar"] == {"sign": "$", "query": "rel", "start": 4, "end": 8}
    assert words["inside"] == {"sign": "/", "query": "re", "start": 0, "end": 7}
    assert words["alone"] == {"sign": "/", "query": "", "start": 0, "end": 1}
    for name in ("path", "spaced", "selected", "before"):
        assert words[name] is None, name


def test_commands_fit_by_name_commands_before_skills_and_a_dollar_takes_its_skills(
    page: Page,
) -> None:
    found = evaluate(
        page,
        """const commands = [
            { name: 'review', kind: 'command', sign: '/', builtIn: true },
            { name: 'resume', kind: 'command', sign: '/', builtIn: true },
            { name: 'compact', kind: 'command', sign: '/', builtIn: true },
            { name: 'acme:release-notes', kind: 'skill', sign: '/', plugin: 'acme' },
            { name: 'refactor', kind: 'skill', sign: '$' },
            { name: 'prepare', kind: 'command', sign: '/' },
        ];
        const names = (sign, query) =>
            list.commandMatches(commands, query, sign).map((c) => c.name);
        return {
            re: names('/', 're'),
            all: names('/', ''),
            dollar: names('$', 're'),
            none: names('/', 'zzz'),
        };""",
    )

    assert found["re"] == ["resume", "review", "prepare", "refactor", "acme:release-notes"]
    assert found["all"] == [
        "compact",
        "prepare",
        "resume",
        "review",
        "acme:release-notes",
        "refactor",
    ]
    assert found["dollar"] == ["refactor"]
    assert found["none"] == []


def test_sessions_fit_by_name_or_a_word_of_it_and_go_in_as_messages_name_them(
    page: Page,
) -> None:
    found = evaluate(
        page,
        """const sessions = [
            { id: 's1', name: 'Release notes', state: 'idle' },
            { id: 's2', name: 'Build checks', state: 'waiting' },
            { id: 's3', name: 'Bundle size check', state: 'idle' },
            { id: 's4', name: 'Rebuild', state: 'ended' },
            { id: 's5', name: 'Build checks', state: 'idle' },
            { id: 's6', name: 'Say "hi"', state: 'idle' },
        ];
        const peers = list.peersOf(sessions, 's1');
        return {
            peers: peers.map((s) => s.id),
            bu: list.mentionMatches(peers, 'bu').map((s) => s.id),
            check: list.mentionMatches(peers, 'check').map((s) => s.id),
            unique: list.mentionText(sessions[2], peers),
            same: list.mentionText(sessions[1], peers),
            quoted: list.mentionText(sessions[5], peers),
            filled: list.filled('Ask #Bu please', list.wordAt('Ask #Bu please', 7, 7), '"Build" '),
            command: list.filled(
                '/re', list.wordAt('/re', 3, 3), list.commandText({ sign: '$', name: 'refactor' })
            ),
        };""",
    )

    assert found["peers"] == ["s2", "s3", "s5", "s6"]
    assert found["bu"] == ["s2", "s3", "s5"]
    assert found["check"] == ["s2", "s3", "s5"]
    assert found["unique"] == '"Bundle size check" '
    assert found["same"] == "s2 "
    assert found["quoted"] == "s6 "
    assert found["filled"] == {"value": 'Ask "Build" please', "caret": 12}
    assert found["command"] == {"value": "$refactor ", "caret": 10}


def test_a_command_s_tag_says_a_terminal_menu_else_where_it_comes_from(page: Page) -> None:
    tags = evaluate(
        page,
        """return [
            { name: 'model', kind: 'command', builtIn: true, menu: true },
            { name: 'compact', kind: 'command', builtIn: true, menu: false },
            { name: 'acme:deploy', kind: 'skill', builtIn: false, plugin: 'acme' },
            { name: 'refactor', kind: 'skill', builtIn: false, plugin: null },
        ].map(list.tagOf);""",
    )

    assert tags == ["Terminal menu", "built-in", "acme", "skill"]
