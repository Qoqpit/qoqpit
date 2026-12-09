"""The logic of quotes, in a browser without a kernel: the one form a message carries them
in, read back to draw a person's message and to put a failed message back into the draft,
and the draft's quotes kept per session, in a storage that refuses them too."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

CODE = "def login(form):\n\n    return  check(form)\n"
"""A passage of code with a blank line, doubled spaces and a last newline."""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_a_message_carries_each_quote_before_its_comment_and_reads_back_exactly(
    page: Page,
) -> None:
    result = page.evaluate(
        """async (code) => {
            const { draftOf, messageParts, quoteBlock, quotedMessage } =
                await import('/quote-draft.js');
            const quote = (text, comment, source = null) => ({ text, comment, source });
            const quotes = [
                quote('Build 187 took 6 min 10 s', 'Say which step got slower. '),
                quote(code, ''),
                quote('184 · 3 of 4', 'Which check failed?', 'the note Build report'),
            ];
            const message = quotedMessage(quotes, ' Thanks.\\n');
            return {
                block: quoteBlock(code),
                message,
                parts: messageParts(message),
                draft: draftOf(message),
                bare: quotedMessage(quotes.map((quote) => ({ ...quote, comment: ' ' })), '  '),
                none: quotedMessage([], 'Just words '),
                plain: messageParts('One\\n\\n>not alone\\nTwo'),
                typedFirst: draftOf('Before\\n\\n> quoted'),
            };
        }""",
        CODE,
    )

    assert result["block"] == "> def login(form):\n>\n>     return  check(form)\n>"
    assert result["message"] == (
        "> Build 187 took 6 min 10 s\n\nSay which step got slower.\n\n"
        "> def login(form):\n>\n>     return  check(form)\n>\n\n"
        "From the note Build report:\n> 184 · 3 of 4\n\nWhich check failed?\n\nThanks."
    )
    assert result["parts"] == [
        {"quote": "Build 187 took 6 min 10 s", "source": None},
        {"text": "Say which step got slower."},
        {"quote": CODE, "source": None},
        {"quote": "184 · 3 of 4", "source": "the note Build report"},
        {"text": "Which check failed?\n\nThanks."},
    ]
    assert result["draft"] == {
        "quotes": [
            {
                "text": "Build 187 took 6 min 10 s",
                "comment": "Say which step got slower.",
                "source": None,
            },
            {"text": CODE, "comment": "", "source": None},
            {
                "text": "184 · 3 of 4",
                "comment": "Which check failed?\n\nThanks.",
                "source": "the note Build report",
            },
        ],
        "typed": "",
    }
    assert result["bare"] == ""
    assert result["none"] == "Just words "
    assert result["plain"] is None
    assert result["typedFirst"] == {
        "quotes": [{"text": "quoted", "comment": "", "source": None}],
        "typed": "Before",
    }


def test_the_draft_keeps_quotes_per_session_once_each_and_tells_what_changed(
    page: Page,
) -> None:
    result = page.evaluate(
        """async () => {
            const { QuoteDraft } = await import('/quote-draft.js');
            const kept = new Map();
            const storage = {
                getItem: (key) => kept.get(key) ?? null,
                setItem: (key, value) => kept.set(key, value),
            };
            const refusing = {
                getItem: () => null,
                setItem: () => { throw new DOMException('Full', 'QuotaExceededError'); },
            };
            const draft = new QuoteDraft(storage);
            const heard = [];
            draft.onChange((change) => heard.push(change));
            const first = draft.add('a', 'one');
            const second = draft.add('a', 'two', 'the note N');
            const again = draft.add('a', 'one');
            draft.comment('a', 1, 'About two');
            draft.add('b', 'other');
            draft.remove('a', 0);
            const afterRemove = draft.get('a');
            draft.restore('a', [{ text: 'back', comment: 'Said', source: null }]);
            const restored = draft.get('a').map((quote) => quote.text);
            draft.clear('b');
            const stored = JSON.parse(kept.get('qoqpit.quotes'));
            const reread = new QuoteDraft(storage).get('a').map((quote) => quote.text);
            const memory = new QuoteDraft(refusing);
            memory.add('c', 'kept here');
            return {
                at: [first, second, again], heard, afterRemove, restored,
                stored: Object.keys(stored), reread,
                memory: memory.get('c').map((quote) => quote.text), sessions: memory.sessions(),
            };
        }"""
    )

    assert result["at"] == [0, 1, 0]
    assert result["heard"] == [
        {"session": "a", "focus": 0},
        {"session": "a", "focus": 1},
        {"session": "a", "focus": 0},
        {"session": "a", "typed": 1},
        {"session": "b", "focus": 0},
        {"session": "a", "removed": 0},
        {"session": "a"},
        {"session": "b"},
    ]
    assert result["afterRemove"] == [
        {"text": "two", "comment": "About two", "source": "the note N"}
    ]
    assert result["restored"] == ["back", "two"]
    assert result["stored"] == ["a"]
    assert result["reread"] == ["back", "two"]
    assert result["memory"] == ["kept here"]
    assert result["sessions"] == ["c"]
