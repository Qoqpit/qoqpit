"""What helps reading a chat, as modules in a browser: the date beside a message's hour, the
places kept per session, the languages of a step's code and the parts a long block of code
is coloured in."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.test_chat_logic import modules_page, run


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def test_a_message_from_another_day_shows_its_date_with_the_hour(page: Page) -> None:
    result = run(
        page,
        """
        const { clock } = await import('/chat-elements.js');
        const now = new Date(2026, 11, 9, 12);
        const times = [
          new Date(2026, 11, 9, 9, 5), new Date(2026, 11, 7, 17, 24), new Date(2025, 11, 31, 23),
        ];
        return {
          shown: times.map((time) => clock(time.toISOString(), now)),
          hours: times.map((t) => t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })),
          days: times.map((t) => t.toLocaleDateString([], { day: 'numeric', month: 'short' })),
        };
        """,
    )

    hours, days = result["hours"], result["days"]
    assert result["shown"][:2] == [hours[0], f"{days[1]} · {hours[1]}"]
    assert result["shown"][2].endswith(f" · {hours[2]}")
    assert "2025" in result["shown"][2]
    assert "2026" not in result["shown"][1]


def test_places_are_kept_for_the_sessions_used_lately_and_a_chat_at_its_end_keeps_none(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const { ChatPlaces } = await import('/chat-place.js');
        const kept = new Map();
        const storage = {
          getItem: (key) => kept.get(key) ?? null,
          setItem: (key, value) => kept.set(key, value),
        };
        const places = new ChatPlaces(storage);
        for (let i = 0; i < 61; i += 1) places.keep(`s${i}`, { block: `m${i}`, into: 0.25 });
        const waiting = places.get('s0');
        places.write();
        const first = Object.keys(JSON.parse(kept.get('qoqpit.chatPlaces')));
        places.keep('s5', null);
        places.keep('s1', { block: 'm9', into: 0 });
        places.write();
        const second = Object.keys(JSON.parse(kept.get('qoqpit.chatPlaces')));
        const s1 = new ChatPlaces(storage).get('s1');
        const broken = { a: { block: 3 }, b: { block: 'x', into: 'y' } };
        kept.set('qoqpit.chatPlaces', JSON.stringify(broken));
        const again = new ChatPlaces(storage);
        return {
          waiting, count: first.length, oldest: first[0], newest: first.at(-1),
          s5: second.includes('s5'), last: second.at(-1), s1,
          broken: [again.get('a'), again.get('b'), again.get('none')],
        };
        """,
    )

    assert result == {
        "waiting": {"block": "m0", "into": 0.25},
        "count": 60,
        "oldest": "s1",
        "newest": "s60",
        "s5": False,
        "last": "s1",
        "s1": {"block": "m9", "into": 0},
        "broken": [None, None, None],
    }


def test_a_steps_code_is_named_by_its_input_and_the_file_it_read(page: Page) -> None:
    result = run(
        page,
        """
        const { stepLanguages } = await import('/chat-steps.js');
        const patch = '*** Begin Patch\\n*** Update File: a.py\\n-old\\n+new\\n*** End Patch';
        const steps = [
          { tool: 'Read', text: '{"file_path": "src/login.py"}' },
          { tool: 'view', text: '{"path": "notes/README.md"}' },
          { tool: 'Bash', text: '{"command": "ls"}' },
          { tool: 'Read', text: '{"file_path": "LICENSE"}' },
          { tool: 'apply_patch', text: patch },
          { tool: 'apply_patch', text: JSON.stringify({ input: patch }) },
          { tool: 'Edit', text: 'not json' },
        ];
        return steps.map((step) => stepLanguages({ id: 't', kind: 'tool', ...step }));
        """,
    )

    assert result == [
        {"input": "json", "result": "python"},
        {"input": "json", "result": "markdown"},
        {"input": "json", "result": None},
        {"input": "json", "result": None},
        {"input": "diff", "result": None},
        {"input": "json", "result": None},
        {"input": None, "result": None},
    ]


def test_a_long_blocks_colours_come_in_parts_of_whole_lines_that_keep_its_text(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const { parts } = await import('/code-colour-worker.js');
        const { coloured, linesIn } = await import('/code-colours.js');
        const html = '<span class="hljs-string">"a\\nb\\nc"</span> x\\n'
          + '<span class="hljs-comment"># d\\ne</span>';
        const split = parts(html, 2);
        const text = (part) => coloured(part).textContent;
        return {
          split, texts: split.map(text), plain: linesIn(text(html), 2),
          ended: [parts('<span class="a">x\\n</span>', 1), linesIn('x\\n', 1), linesIn('', 3)],
        };
        """,
    )

    assert result["split"] == [
        '<span class="hljs-string">"a\nb</span>\n',
        '<span class="hljs-string">c"</span> x\n<span class="hljs-comment"># d</span>\n',
        '<span class="hljs-comment">e</span>',
    ]
    assert result["texts"] == result["plain"] == ['"a\nb\n', 'c" x\n# d\n', "e"]
    assert result["ended"] == [['<span class="a">x</span>\n'], ["x\n"], [""]]
