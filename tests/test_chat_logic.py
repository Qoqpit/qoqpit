"""The chat's logic and its view on a fake kernel, run as modules in a browser: chat events
turned into what is shown, drafts, keys, and Markdown cleaned of anything that runs."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route

from tests.page_modules import ORIGIN, answer

CHAT_SUPPORT = Path(__file__).with_name("chat_support.js")


def answer_chat(route: Route) -> None:
    if route.request.url == f"{ORIGIN}/chat-support.js":
        route.fulfill(path=CHAT_SUPPORT, content_type="text/javascript")
    else:
        answer(route)


@contextmanager
def modules_page(browser: Browser) -> Iterator[Page]:
    """A blank page that imports the page's modules and the chat's test support."""
    context = browser.new_context()
    context.route(f"{ORIGIN}/**", answer_chat)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{ORIGIN}/")
    yield page
    context.close()
    assert errors == []


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    """Run `body` as an async function with the chat's modules imported."""
    return page.evaluate(
        f"""async () => {{
            const model = await import('/chat-model.js');
            const {{ markdown }} = await import('/markdown.js');
            const {{ settle }} = await import('/support.js');
            const {{ EMPTY, event, session, fakeChat }} = await import('/chat-support.js');
            {body}
        }}"""
    )


def test_events_change_the_conversation_by_id_and_waiting_messages_show_once(page: Page) -> None:
    result = run(
        page,
        """
        const c = new model.Conversation();
        const early = c.change({ event: event('before-load') });
        c.load({ events: [event('a')], more: false, waiting: [event('w1', { waiting: true })] });
        const ids = () => [
          c.events.map((e) => e.id + (e.result ?? '')),
          c.waiting.map((w) => w.id),
        ];
        const steps = [early];
        steps.push(c.change({ event: event('t', { kind: 'tool', tool: 'Read' }) }), ids());
        const result = event('t', { kind: 'tool', tool: 'Read', result: '!' });
        steps.push(c.change({ event: result }), ids());
        steps.push(c.change({ event: event('w2', { waiting: true }) }), ids());
        const taken = event('m1', { sender: { kind: 'person' } });
        steps.push(c.change({ event: taken, replaces: 'w1' }), ids());
        steps.push(c.sent(event('w1', { waiting: true })), ids());
        steps.push(c.change({ event: event('w2', { waiting: true }), gone: true }), ids());
        steps.push(c.sent(event('w2', { waiting: true })), ids());
        return steps;
        """,
    )

    assert result == [
        False,
        True,
        [["a", "t"], ["w1"]],
        True,
        [["a", "t!"], ["w1"]],
        True,
        [["a", "t!"], ["w1", "w2"]],
        True,
        [["a", "t!", "m1"], ["w2"]],
        False,
        [["a", "t!", "m1"], ["w2"]],
        True,
        [["a", "t!", "m1"], []],
        False,
        [["a", "t!", "m1"], []],
    ]


def test_an_older_part_goes_in_front_and_keeps_changes_that_came_before_it(page: Page) -> None:
    result = run(
        page,
        """
        const c = new model.Conversation();
        const at = (minute) => `2026-12-04T10:0${minute}:00Z`;
        const [a, b, c3, d] = [1, 2, 3, 4].map((m) => event('abcd'[m - 1], { at: at(m) }));
        c.load({ events: [c3, d], more: true, waiting: [] });
        const corrected = event('a', { at: at(1), kind: 'tool', result: 'new' });
        const shown = c.change({ event: corrected });
        const added = c.older({ events: [{ ...a, kind: 'tool' }, b, c3], more: false });
        return { shown, added, events: c.events.map((e) => e.id + (e.result ?? '')), more: c.more };
        """,
    )

    assert result == {"shown": False, "added": 2, "events": ["anew", "b", "c", "d"], "more": False}


def test_runs_of_tool_calls_are_one_block_and_a_new_day_starts_with_its_separator(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const tool = (id, name, fields) => event(id, { kind: 'tool', tool: name, ...fields });
        const events = [
          event('m'),
          tool('t1', 'Read', { text: '{"file_path": "src/a.py", "limit": 3}', result: 'x' }),
          tool('t2', 'Read', { text: '{"file_path": "src/b.py"}', result: 'x' }),
          tool('t3', 'Bash', { text: '{"command": "pytest\\n -q"}', result: '1', error: true }),
          event('n', { kind: 'notice' }),
          tool('t4', 'Edit', { text: 'not json' }),
          tool('t5', 'Read', { at: '2026-12-05T10:00:00Z', text: '{"file_path": "c.py"}' }),
          event('o', { at: '2026-12-05T11:00:00Z' }),
        ];
        const now = new Date(2026, 11, 6, 12);
        const days = [new Date(2026, 11, 6, 9), new Date(2026, 11, 5, 23), new Date(2026, 10, 30),
          new Date(2025, 11, 31)];
        return {
          drawn: model.blocks(events).map((b) => [b.kind, b.key, b.events.length]),
          days: days.map((day) => model.dayLabel(day.toISOString(), now)),
        };
        """,
    )

    assert result["drawn"] == [
        ["message", "m", 1],
        ["tools", "t1", 3],
        ["notice", "n", 1],
        ["tools", "t4", 1],
        ["day", "day:t5", 1],
        ["tools", "t5", 1],
        ["message", "o", 1],
    ]
    assert result["days"] == [
        "Today",
        "Yesterday",
        "Monday, November 30",
        "Wednesday, December 31, 2025",
    ]


def test_each_tool_call_is_one_step_with_a_verb_its_target_and_an_edits_counts(
    page: Page,
) -> None:
    result = page.evaluate(
        """async () => {
            const steps = await import('/chat-steps.js');
            const step = (tool, input, fields = {}) => steps.stepLine({
              kind: 'tool', tool, text: typeof input === 'string' ? input : JSON.stringify(input),
              result: 'ok', error: false, ...fields,
            });
            const patch = ['*** Begin Patch', '*** Update File: src/app.ts', '@@', '-old', '+new',
              '+more', '*** End Patch'].join('\\n');
            return [
              step('Read', { file_path: 'src/auth/login.ts' }),
              step('Grep', { pattern: 'returnTo', path: 'src/' }),
              step('Edit', { file_path: 'src/a.ts', old_string: 'a\\nb\\nc', new_string: 'x' }),
              step('Write', { file_path: 'src/b.ts', content: 'one\\ntwo\\n' }),
              step('apply_patch', { input: patch }),
              step('Bash', { command: 'npm test -- auth' }, { result: '1 failed', error: true }),
              step('shell', { command: ['bash', '-lc', 'cargo build'] }, { result: null }),
              step('Edit', { file_path: 'src/c.ts' }),
              step('WebFetch', { url: 'https://example.com' }),
              step('TodoWrite', { todos: [] }),
            ].map(({ icon, verb, target, end, outcome }) => [icon, verb, target, end, outcome]);
        }"""
    )

    assert result == [
        ["file", "Read", "src/auth/login.ts", "", "done"],
        ["search", "Searched for", '"returnTo" in src/', "", "done"],
        ["rename", "Edited", "src/a.ts", "+1 \u22123", "done"],
        ["rename", "Edited", "src/b.ts", "+2", "done"],
        ["rename", "Edited", "src/app.ts", "+2 \u22121", "done"],
        ["terminal", "Ran", "npm test -- auth", "Failed", "failed"],
        ["terminal", "Running", "cargo build", "", "running"],
        ["rename", "Edited", "src/c.ts", "", "done"],
        ["globe", "Fetched", "https://example.com", "", "done"],
        ["bolt", "TodoWrite", "", "", "done"],
    ]


def test_the_state_line_says_what_the_session_does_and_what_can_be_done(page: Page) -> None:
    result = run(
        page,
        """
        const states = [
          session('s', { state: 'working' }),
          session('s', { state: 'idle' }),
          session('s', { state: 'waiting', waitingFor: 'question' }),
          session('s', { state: 'waiting', waitingFor: 'permission' }),
          session('s', { state: 'interrupted', reason: 'its terminal is gone' }),
          session('s', { state: 'ended' }),
          session('s', { state: 'waiting', waitingFor: 'login' }),
          session('s', { state: 'waiting', waitingFor: 'login', reason: 'Sign in on Laptop.' }),
        ];
        const capable = { stopWaitingForPermission: true };
        return [
          ...states.map((s) => Object.values(model.stateLine(s))),
          ...states.slice(2, 4).map((s) => Object.values(model.stateLine(s, capable))),
        ];
        """,
    )

    assert result == [
        ["working", "Working", None, True, True],
        ["idle", "Idle", None, False, True],
        ["waiting", "Waiting for an answer", "Answer it in the terminal.", False, True],
        [
            "waiting",
            "Waiting for permission",
            "Allow or refuse it in the terminal.",
            False,
            True,
        ],
        ["interrupted", "Interrupted", "its terminal is gone", False, True],
        ["ended", "Ended", "It takes no more messages.", False, False],
        ["waiting", "Not signed in", "Sign in in the terminal.", False, True],
        ["waiting", "Not signed in", "Sign in on Laptop.", False, True],
        ["waiting", "Waiting for an answer", "Answer it in the terminal.", False, True],
        ["waiting", "Waiting for permission", "Allow or refuse it in the terminal.", True, True],
    ]


def test_a_message_names_the_person_or_the_other_session_never_the_agent(page: Page) -> None:
    result = run(
        page,
        """
        const nameOf = (id) => (id === 'b' ? 'Review the API' : null);
        const senders = [{ kind: 'person' }, { kind: 'session', session: 'b' },
          { kind: 'session', session: 'x' }, { kind: 'agent' }, { kind: 'kernel' }];
        return senders.map((sender) => model.senderLabel(sender, nameOf));
        """,
    )

    assert result == ["You", "From Review the API", "From another session", None, None]


def test_drafts_are_kept_per_session_and_survive_broken_or_full_storage(page: Page) -> None:
    result = run(
        page,
        """
        const stored = new Map();
        const storage = {
          getItem: (k) => stored.get(k) ?? null,
          setItem: (k, v) => stored.set(k, v),
        };
        const drafts = new model.Drafts(storage);
        drafts.set('a', 'for a');
        drafts.set('b', 'for b');
        drafts.set('b', '');
        const kept = [drafts.get('a'), drafts.get('b'), stored.get('qoqpit.drafts')];
        const reloaded = new model.Drafts(storage).get('a');
        stored.set('qoqpit.drafts', '{broken');
        const broken = new model.Drafts(storage).get('a');
        stored.set('qoqpit.drafts', 'null');
        const nothing = new model.Drafts(storage).get('a');
        const refuse = () => { throw new Error('full'); };
        const full = new model.Drafts({ getItem: () => null, setItem: refuse });
        full.set('a', 'kept in memory');
        stored.clear();
        const [tab1, tab2] = [new model.Drafts(storage), new model.Drafts(storage)];
        tab2.set('a', 'old');
        tab1.set('a', 'typed in the first tab');
        const otherTab = tab2.get('a');
        const restored = ['', 'typed'].map((typed) => model.restoredDraft('sent', typed));
        return [kept, reloaded, broken, nothing, full.get('a'), otherTab, ...restored];
        """,
    )

    assert result == [
        ["for a", "", '{"a":"for a"}'],
        "for a",
        "",
        "",
        "kept in memory",
        "typed in the first tab",
        "sent",
        "sent\n\ntyped",
    ]


def test_keys_are_matched_by_the_physical_key_and_leave_typing_alone(page: Page) -> None:
    result = run(
        page,
        """
        const key = (fields, canStop = false) =>
          model.chatKey({ key: '', code: '', ...fields }, { canStop });
        return [
          key({ code: 'Enter', key: 'Enter' }),
          key({ code: 'NumpadEnter', key: 'Enter' }),
          key({ code: '', key: 'Enter' }),
          key({ code: 'Enter', key: 'Enter', shiftKey: true }),
          key({ code: 'Enter', key: 'Enter', isComposing: true }),
          key({ code: 'Enter', key: 'Process', keyCode: 229 }),
          key({ code: 'Escape', key: 'Escape' }, true),
          key({ code: 'Escape', key: 'Escape' }),
          key({ code: 'Escape', key: 'Escape', isComposing: true }, true),
          key({ code: 'ArrowDown', key: 'ArrowDown', altKey: true }),
          key({ code: 'KeyL', key: 'ł', altKey: true }),
          key({ code: 'KeyS', key: 'ś', altKey: true }),
          key({ code: 'Enter', key: 'Enter', metaKey: true }),
        ];
        """,
    )

    assert result == [
        "send",
        "send",
        "send",
        None,
        None,
        None,
        "stop",
        None,
        None,
        "newest",
        None,
        None,
        None,
    ]


def test_markdown_is_formatted_and_anything_that_runs_or_loads_is_text_or_gone(page: Page) -> None:
    result = run(
        page,
        """
        const html = (text) => {
          const box = document.createElement('div');
          box.append(markdown(text));
          return box.innerHTML.trim();
        };
        window.ran = false;
        const cases = [
          '**bold** and `code`',
          '```python\\nprint(1)\\n```',
          '<script>window.ran = true</script>',
          'a <img src=x onerror="window.ran = true"> b',
          '![picture](https://example.com/p.png)',
          '[link](javascript:window.ran=true) [site](https://example.com "Title")',
          '<b onclick="x()">bold?</b>',
          '- [x] done',
        ];
        const out = cases.map(html);
        await settle();
        return { out, ran: window.ran };
        """,
    )

    out = result["out"]
    assert out[0] == "<p><strong>bold</strong> and <code>code</code></p>"
    assert out[1] == '<pre><code class="language-python">print(1)\n</code></pre>'
    assert out[2] == "<p>&lt;script&gt;window.ran = true&lt;/script&gt;</p>"
    assert out[3] == '<p>a &lt;img src=x onerror="window.ran = true"&gt; b</p>'
    assert out[4] == (
        '<p><a href="https://example.com/p.png" title="Not loaded here; opens in the browser" '
        'target="_blank" rel="noopener noreferrer">picture</a></p>'
    )
    assert out[5] == (
        '<p><a target="_blank" rel="noopener noreferrer">link</a> '
        '<a href="https://example.com" title="Title" target="_blank" '
        'rel="noopener noreferrer">site</a></p>'
    )
    assert out[6] == '<p>&lt;b onclick="x()"&gt;bold?&lt;/b&gt;</p>'
    assert out[7] == '<ul>\n<li><input checked="" disabled="" type="checkbox"> done</li>\n</ul>'
    assert result["ran"] is False


def test_an_answer_puts_each_block_of_code_in_a_card_named_by_its_language_and_colours_it(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const { answer, colourCode } = await import('/markdown.js');
        const { grammarOf } = await import('/code-colours.js');
        const box = document.createElement('div');
        box.append(answer('Fix:\\n\\n```ts\\nconst a = 1;\\n```\\n\\n```\\nplain\\n```'));
        const cards = [...box.querySelectorAll('.code-block')].map((card) => ({
          parts: [...card.children].map((part) => part.className || part.localName),
          name: card.querySelector('.code-head > .code-language').textContent,
          hidden: card.querySelector('.code-language').getAttribute('aria-hidden'),
          code: card.querySelector('pre > code').textContent,
        }));
        document.body.append(box);
        colourCode(box);
        const code = box.querySelector('code.language-ts');
        for (let i = 0; i < 100 && code.dataset.language === undefined; i += 1) {
          await new Promise((resolve) => setTimeout(resolve, 20));
        }
        const words = ['ts', 'TSX', 'python', 'py', 'sh', 'shell', 'yml', 'html', 'c++', 'patch'];
        words.push('text', 'kotlin');
        return {
          first: box.firstElementChild.outerHTML,
          cards,
          coloured: code.dataset.language,
          keyword: code.querySelector('.hljs-keyword')?.textContent,
          text: code.textContent,
          plain: box.querySelectorAll('.code-block')[1].querySelector('code').children.length,
          grammars: words.map(grammarOf),
        };
        """,
    )

    assert result["first"] == "<p>Fix:</p>"
    assert result["cards"] == [
        {"parts": ["code-head", "pre"], "name": "ts", "hidden": "true", "code": "const a = 1;\n"},
        {"parts": ["code-head", "pre"], "name": "text", "hidden": "true", "code": "plain\n"},
    ]
    assert (result["coloured"], result["keyword"]) == ("typescript", "const")
    assert result["text"] == "const a = 1;\n"
    assert result["plain"] == 0
    assert result["grammars"] == [
        "typescript",
        "typescript",
        "python",
        "python",
        "bash",
        "bash",
        "yaml",
        "xml",
        "cpp",
        "diff",
        None,
        None,
    ]


def test_the_cleaner_keeps_only_listed_tags_and_attributes(page: Page) -> None:
    result = run(
        page,
        """
        const { clean } = await import('/markdown.js');
        const box = document.createElement('div');
        box.append(clean('<p style="color:red" class="x">a<iframe src="https://e.com"></iframe>'
          + '<span onclick="y()">b</span><!-- c --><code class="evil x">d</code>'
          + '<input type="text" value="e"><a href=" mailto:p@example.com ">f</a></p>'));
        return box.innerHTML;
        """,
    )

    assert result == (
        '<p>ab<code>d</code><a href=" mailto:p@example.com " target="_blank" '
        'rel="noopener noreferrer">f</a></p>'
    )
