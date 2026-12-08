"""The logic of the chat's copy buttons, in a browser without a kernel: the code of a block
as it stood between its fences, the words of a message as they were written, what a button
says once the browser answered, and the one copy shared with the bar for selected text."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_the_code_of_a_block_is_what_stood_between_its_fences(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const { codeText } = await import('/chat-copy.js');
            const { markdown } = await import('/markdown.js');
            const code = (text) => {
                const holder = document.createElement('div');
                holder.append(markdown(text));
                return [...holder.querySelectorAll('pre')].map(codeText);
            };
            return {
                spaced: code('```py\\nfirst line   \\n\\n  second line  \\n```\\n'),
                trailing: code('```\\na\\n\\n\\n```\\n'),
                indented: code('Text\\n\\n    one  \\n\\n    two\\n'),
                listed: code('- item\\n\\n  ```\\n  in a list\\n  ```\\n'),
                two: code('```\\none\\n```\\n\\nand\\n\\n```sh\\nls -l\\n```\\n'),
                empty: code('```\\n```\\n'),
            };
        }"""
    )

    assert result == {
        "spaced": ["first line   \n\n  second line  "],
        "trailing": ["a\n\n"],
        "indented": ["one  \n\ntwo"],
        "listed": ["in a list"],
        "two": ["one", "ls -l"],
        "empty": [""],
    }


def test_a_message_is_copied_as_it_was_written_and_said_as_copied_only_when_it_was(
    page: Page,
) -> None:
    result = page.evaluate(
        """async () => {
            const { messageSource, copySaid } = await import('/chat-copy.js');
            const conversation = {
                events: [{ id: 'e1', text: 'Why?' }, { id: 'e2', text: 'It is **bold**.' }],
                ids: new Map([['e1', 0], ['e2', 1]]),
                waiting: [{ id: 'w1', text: 'Still waiting' }],
            };
            return {
                answer: messageSource(conversation, 'e2'),
                question: messageSource(conversation, 'e1'),
                waiting: messageSource(conversation, 'w1', true),
                unknown: messageSource(conversation, 'w1'),
                gone: messageSource(conversation, 'e1', true),
                copied: copySaid(true, 'Answer'),
                refused: copySaid(false, 'Code'),
            };
        }"""
    )

    assert result == {
        "answer": "It is **bold**.",
        "question": "Why?",
        "waiting": "Still waiting",
        "unknown": None,
        "gone": None,
        "copied": {"shown": "Copied", "heard": "Answer copied", "refused": False},
        "refused": {
            "shown": "The browser refused to copy",
            "heard": "The browser refused to copy",
            "refused": True,
        },
    }


def test_one_copy_for_the_bar_and_the_buttons_whose_refusal_stands(page: Page) -> None:
    result = page.evaluate(
        """async () => {
            const { canCopy, copyText } = await import('/chat-selection.js');
            const written = [];
            const taking = { writeText: async (text) => { written.push(text); } };
            const refusing = {
                writeText: async () => { throw new DOMException('No', 'NotAllowedError'); },
            };
            const noCopy = { queryCommandSupported: () => false };
            const eventCopy = { queryCommandSupported: () => true };
            return {
                taken: await copyText('a\\n  b  ', { clipboard: taking }),
                written,
                refused: await copyText('x', { clipboard: refusing }),
                can: [
                    canCopy({ clipboard: taking, doc: noCopy }),
                    canCopy({ clipboard: undefined, doc: eventCopy }),
                    canCopy({ clipboard: undefined, doc: noCopy }),
                ],
            };
        }"""
    )

    assert result == {
        "taken": True,
        "written": ["a\n  b  "],
        "refused": False,
        "can": [True, True, False],
    }
