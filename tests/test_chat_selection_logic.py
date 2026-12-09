"""The logic of the actions for text selected in the chat, in a browser without a kernel:
where the bar goes beside a selection, which actions it shows and in what order, how the
text taken is tidied, and the page's Copy with a clipboard that takes or refuses it."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_the_bar_goes_above_the_selection_else_below_inside_the_chat_and_never_on_it(
    page: Page,
) -> None:
    result = page.evaluate(
        """async () => {
            const { bubblePlace } = await import('/chat-selection.js');
            const rect = (left, top, right, bottom) => ({ left, top, right, bottom });
            const area = rect(300, 50, 1100, 650);
            const bounds = rect(300, 50, 1100, 750);
            const size = { width: 100, height: 30 };
            const at = (rects, more = {}) => bubblePlace({ rects, area, bounds, ...size, ...more });
            return {
                above: at([rect(500, 300, 700, 320), rect(320, 320, 400, 340)]),
                below: at([rect(500, 70, 700, 90), rect(320, 90, 600, 110)]),
                touch: at([rect(500, 300, 700, 320)], { coarse: true }),
                touchAbove: at([rect(500, 630, 700, 710)], { coarse: true }),
                foot: at([rect(320, 40, 1000, 400), rect(320, 400, 1000, 720)]),
                left: at([rect(301, 300, 320, 320)]),
                right: at([rect(1080, 300, 1099, 320)]),
                unseen: at([rect(500, 0, 700, 20), rect(500, 700, 700, 720)]),
                partly: at([rect(500, 30, 700, 60), rect(500, 60, 700, 80)]),
                empty: at([rect(500, 300, 500, 320), rect(520, 300, 600, 320)]),
                narrow: bubblePlace({ rects: [rect(10, 300, 50, 320)], area: rect(0, 50, 90, 650),
                                      bounds: rect(0, 50, 90, 750), ...size }),
            };
        }"""
    )

    assert result == {
        "above": {"side": "above", "left": 550, "top": 262},
        "below": {"side": "below", "left": 410, "top": 118},
        "touch": {"side": "below", "left": 550, "top": 328},
        "touchAbove": {"side": "above", "left": 550, "top": 592},
        "foot": {"side": "foot", "left": 610, "top": 712},
        "left": {"side": "above", "left": 308, "top": 262},
        "right": {"side": "above", "left": 992, "top": 262},
        "unseen": None,
        "partly": {"side": "below", "left": 550, "top": 88},
        "empty": {"side": "above", "left": 510, "top": 262},
        "narrow": {"side": "above", "left": 8, "top": 262},
    }


def test_actions_show_in_their_order_only_while_they_can_work_and_text_is_tidied(
    page: Page,
) -> None:
    result = page.evaluate(
        """async () => {
            const { shownActions } = await import('/selection-actions.js');
            const { tidyPassage } = await import('/chat-selection.js');
            const registered = new Map([
                ['copy', { label: 'Copy' }],
                ['read-aloud', { label: 'Read aloud', available: () => false }],
                ['other', { label: 'Other', hint: 'Something else' }],
                ['comment', {
                    label: 'Comment',
                    available: (selection, session) => selection.text === 'x' && session.id === 's',
                }],
                ['talk-about', { label: 'Talk about it' }],
            ]);
            const shown = (selection, session) => shownActions(registered, selection, session)
                .map((action) => [action.id, action.hint, action.coming]);
            return {
                shown: shown({ text: 'x' }, { id: 's' }),
                otherSession: shown({ text: 'x' }, { id: 't' }).map(([id]) => id),
                tidy: ['\\n  \\n    indented();\\n  next();\\n\\n', 'words ', '\\t\\tcode\\n',
                       'one\\n\\ntwo'].map((text) => tidyPassage(text)),
                code: [{ fromCode: true }, { toCode: true }, { fromCode: true, toCode: true }]
                    .map((ends) => tidyPassage('\\n  a  \\n', ends)),
            };
        }"""
    )

    assert result == {
        "shown": [
            ["comment", "Comment", False],
            ["side-chat", "Side chat is coming", True],
            ["talk-about", "Talk about it", False],
            ["copy", "Copy", False],
            ["other", "Something else", False],
        ],
        "otherSession": ["side-chat", "talk-about", "copy", "other"],
        "tidy": ["    indented();\n  next();", "words", "\t\tcode", "one\n\ntwo"],
        "code": ["\n  a", "  a  \n", "\n  a  \n"],
    }


def test_registering_turns_a_coming_action_on_and_its_answer_takes_it_away(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const { SelectionActions } = await import('/selection-actions.js');
            const actions = new SelectionActions();
            let told = 0;
            actions.onChange(() => { told += 1; });
            const ids = () => actions.shown({ text: 'x' }, null)
                .map((action) => `${action.id}${action.coming ? ' (coming)' : ''}`);
            const before = ids();
            const side = { label: 'Side chat', icon: 'side-chat', run: () => {} };
            const unregister = actions.register('side-chat', side);
            const registered = ids();
            const replaced = actions.register('side-chat', { ...side, available: () => false });
            unregister();
            const hidden = ids();
            replaced();
            return { before, registered, hidden, after: ids(), told };
        }"""
    )

    assert result == {
        "before": ["side-chat (coming)", "talk-about (coming)"],
        "registered": ["side-chat", "talk-about (coming)"],
        "hidden": ["talk-about (coming)"],
        "after": ["side-chat (coming)", "talk-about (coming)"],
        "told": 3,
    }


def test_copy_puts_the_text_in_the_clipboard_or_says_the_browser_refused(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const { copyAction } = await import('/chat-selection.js');
            const written = [];
            const taking = { writeText: async (text) => { written.push(text); } };
            const refusing = {
                writeText: async () => { throw new DOMException('No', 'NotAllowedError'); },
            };
            const copy = copyAction({ clipboard: taking, mac: false });
            const withoutCopy = { queryCommandSupported: () => false };
            return {
                named: [copy.label, copy.icon, copy.hint],
                available: [
                    copy.available(),
                    copyAction({ clipboard: undefined }).available(),
                    copyAction({ clipboard: undefined, doc: withoutCopy })
                        .available(),
                ],
                taken: await copy.run({ text: 'def f():\\n    pass' }),
                written,
                refused: await copyAction({ clipboard: refusing, mac: true }).run({ text: 'x' }),
            };
        }"""
    )

    assert result == {
        "named": ["Copy", "copy", "Copy the selected text"],
        "available": [True, True, False],
        "taken": {"said": "Copied"},
        "written": ["def f():\n    pass"],
        "refused": {
            "said": "The browser did not let the page copy. "
            "The text stays selected: copy it with ⌘C.",
            "refused": True,
        },
    }


def test_without_the_clipboard_api_a_copy_event_carries_the_text_and_keeps_the_selection(
    page: Page,
) -> None:
    result = page.evaluate(
        """async () => {
            const { copyAction, copyBySelection } = await import('/chat-selection.js');
            document.body.innerHTML = '<p id="words">Some words here</p><button id="b">B</button>';
            const words = document.getElementById('words').firstChild;
            const button = document.getElementById('b');
            const select = () => getSelection().setBaseAndExtent(words, 5, words, 10);
            // A browser's copy: the event to the listeners, then the selection moved away.
            const browser = (made) => ({
                getSelection: () => document.getSelection(),
                get activeElement() { return document.activeElement; },
                addEventListener: (...args) => document.addEventListener(...args),
                removeEventListener: (...args) => document.removeEventListener(...args),
                queryCommandSupported: () => true,
                execCommand(command) {
                    const data = new DataTransfer();
                    const given = { clipboardData: data, cancelable: true };
                    const event = new ClipboardEvent(command, given);
                    document.dispatchEvent(event);
                    this.carried.push([data.getData('text/plain'), event.defaultPrevented]);
                    getSelection().removeAllRanges();
                    document.body.focus();
                    return made;
                },
                carried: [],
            });
            const kept = () => [getSelection().toString(), document.activeElement === button];
            const taking = browser(true);
            select();
            button.focus();
            const copy = copyAction({ clipboard: undefined, mac: false, doc: taking });
            const said = copy.run({ text: '  code  \\n' });
            const after = kept();
            const refusing = browser(false);
            const refused = copyAction({ clipboard: undefined, mac: false, doc: refusing })
                .run({ text: 'x' });
            const lone = copyBySelection('y', { ...browser(true), addEventListener() {} });
            return { said, carried: taking.carried, after, refused, stays: kept(), lone };
        }"""
    )

    assert result == {
        "said": {"said": "Copied"},
        "carried": [["  code  \n", True]],
        "after": ["words", True],
        "refused": {
            "said": "The browser did not let the page copy. "
            "The text stays selected: copy it with Ctrl+C.",
            "refused": True,
        },
        "stays": ["words", True],
        "lone": False,
    }
