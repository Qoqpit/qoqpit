"""The question card and the quick answers on a fake kernel, run as modules in a browser:
the agent's choices as buttons, a press that answers once, a refusal said on the card,
the keyboard, the message box kept, and the quick answers to a simple question."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.test_chat_logic import modules_page

PERMISSION = """{
  id: 'q1', asks: 'permission', title: 'Bash command',
  text: ['Create probe-dir directory', 'Do you want to proceed?'], action: 'mkdir probe-dir',
  typed: false,
  choices: [
    { label: 'Yes, and always allow access to /work', detail: '', wider: true },
    { label: 'Yes', detail: '', wider: false },
    { label: 'No', detail: '', wider: false },
  ],
}"""
QUESTION = """{
  id: 'q2', asks: 'question', title: 'Create an empty file probe.txt?', text: [], action: '',
  typed: true,
  choices: [
    { label: 'Yes', detail: 'Create it.', wider: false },
    { label: 'No', detail: '', wider: false },
  ],
}"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    """Run `body` as an async function with the question's modules and the chat's support."""
    return page.evaluate(
        f"""async () => {{
            const model = await import('/question-model.js');
            const {{ QuestionView }} = await import('/question-view.js');
            const {{ settle }} = await import('/support.js');
            const {{ EMPTY, event, session, fakeChat }} = await import('/chat-support.js');
            const permission = {PERMISSION};
            const question = {QUESTION};
            const card = (t) => t.root.querySelector('.question');
            const buttons = (t) => [...t.root.querySelectorAll('.question-choice')];
            const said = (t, name) => card(t).querySelector(`.question-${{name}}`)?.textContent;
            const asking = (asked, waitingFor) =>
              session('a', {{ state: 'waiting', waitingFor, question: asked }});
            {body}
        }}"""
    )


def test_a_permission_shows_the_agents_choices_and_never_highlights_a_wider_one(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(asking(permission, 'permission'));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        t.type('kept while the question waits');
        return {
          kind: card(t).querySelector('.question-kind').textContent,
          title: card(t).querySelector('.question-title').textContent,
          text: [...card(t).querySelectorAll('.question-text')].map((p) => p.textContent),
          action: card(t).querySelector('.question-action').textContent,
          labels: buttons(t).map((b) => b.querySelector('.question-label').textContent),
          primary: buttons(t).map((b) => b.classList.contains('primary')),
          own: card(t).querySelector('.question-own') !== null,
          placeholder: t.box().placeholder,
          note: t.root.querySelector('.chat-state-note').textContent,
          box: t.box().value,
        };
        """,
    )

    assert result == {
        "kind": "Permission requested",
        "title": "Bash command",
        "text": ["Create probe-dir directory", "Do you want to proceed?"],
        "action": "mkdir probe-dir",
        "labels": ["Yes, and always allow access to /work", "Yes", "No"],
        "primary": [False, True, False],
        "own": False,
        "placeholder": "A message you send now waits until the question above is answered",
        "note": "Choose an answer below, or answer in the terminal.",
        "box": "kept while the question waits",
    }


def test_a_press_answers_once_and_the_card_goes_with_the_question(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const waiting = asking(permission, 'permission');
        t.chat.show(waiting);
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        buttons(t)[2].click();
        buttons(t)[1].click();
        await settle();
        const sent = t.pending('kernel.sessions.answer').map((r) => r.params);
        const sending = [said(t, 'sending'), buttons(t).every((b) => b.disabled)];
        await t.reply(t.pending('kernel.sessions.answer')[0], { answer: 'No' });
        const answered = said(t, 'sending');
        t.chat.show(session('a', { state: 'waiting', waitingFor: 'permission' }));
        const until = [card(t).hidden, said(t, 'sending'), buttons(t).length,
          t.root.querySelector('.chat-state-note').hidden];
        t.chat.show(session('a', { state: 'working' }));
        const { placeholder } = t.box();
        return { sent, sending, answered, until, hidden: card(t).hidden, placeholder };
        """,
    )

    assert result == {
        "sent": [{"id": "a", "question": "q1", "choice": 2}],
        "sending": ["Sending “No”…", True],
        "answered": "Answered “No” from the chat.",
        "until": [False, "Answered “No” from the chat.", 0, True],
        "hidden": True,
        "placeholder": "Message Session a",
    }


def test_a_refused_answer_says_why_on_the_card_of_the_question_now_asked(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(asking(permission, 'permission'));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        buttons(t)[1].click();
        await settle();
        await t.fail(t.pending('kernel.sessions.answer')[0], 'Refused',
          'The question changed before the answer; nothing was sent.');
        const refused = said(t, 'note');
        t.chat.show(asking(question, 'question'));
        const next = [said(t, 'title'), said(t, 'note')];
        t.chat.show(session('a', { state: 'working' }));
        return { refused, next, hidden: card(t).hidden };
        """,
    )

    assert result == {
        "refused": "The question changed before the answer; nothing was sent.",
        "next": [
            "Create an empty file probe.txt?",
            "The question changed before the answer; nothing was sent.",
        ],
        "hidden": True,
    }


def test_the_keyboard_reaches_and_presses_a_choice_and_the_box_keeps_its_text(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(asking(question, 'question'));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        t.type('my draft');
        buttons(t)[0].focus();
        const key = (code) => document.activeElement.dispatchEvent(
          new KeyboardEvent('keydown', { code, key: code, bubbles: true, cancelable: true }));
        key('ArrowDown');
        const moved = document.activeElement.querySelector('.question-label').textContent;
        key('ArrowDown');
        const wrapped = document.activeElement.querySelector('.question-label').textContent;
        key('Digit2');
        await settle();
        const field = card(t).querySelector('.question-field');
        return {
          moved, wrapped,
          sent: t.pending('kernel.sessions.answer').map((r) => r.params),
          detail: buttons(t)[0].querySelector('.question-detail').textContent,
          field: field.getAttribute('aria-label'),
          box: t.box().value,
        };
        """,
    )

    assert result == {
        "moved": "No",
        "wrapped": "Yes",
        "sent": [{"id": "a", "question": "q2", "choice": 1}],
        "detail": "Create it.",
        "field": "Answer in your own words",
        "box": "my draft",
    }


def test_an_answer_in_the_persons_words_is_sent_where_the_agent_takes_one(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        t.chat.show(asking(question, 'question'));
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        const field = card(t).querySelector('.question-field');
        field.value = '  Use the other file ';
        card(t).querySelector('.question-own').requestSubmit();
        await settle();
        return t.pending('kernel.sessions.answer').map((r) => r.params);
        """,
    )

    assert result == [{"id": "a", "question": "q2", "text": "Use the other file"}]


@pytest.mark.parametrize(
    ("text", "answers"),
    [
        ("I can add the test as well. Should I?", ["Yes", "No"]),
        ("Gotowe. Czy mam wysłać zmiany?", ["Tak", "Nie"]),
        ("Which one: the first or the second?", ["the first", "the second"]),
        ("Pick one: red, green, or blue?", ["red", "green", "blue"]),
        (
            "Two ways:\n1. **Rebase** - keeps history flat\n2. Merge\nWhich do you prefer?",
            ["Rebase", "Merge"],
        ),
        ("Which do you prefer?\n- Postgres\n- SQLite", ["Postgres", "SQLite"]),
        ("Should I use Postgres or SQLite?", []),
        ("What should the new name be?", []),
        ("Done. The tests pass.", []),
        ("Pick one: a, b, c, d, e?", []),
        ("Is that fine?\nI will wait.", []),
    ],
)
def test_quick_answers_follow_a_simple_question_at_the_end_of_the_agents_message(
    page: Page, text: str, answers: list[str]
) -> None:
    found = page.evaluate(
        """async (text) => {
            const model = await import('/question-model.js');
            const message = { kind: 'message', sender: { kind: 'agent' }, text };
            return model.quickAnswers([message]);
        }""",
        text,
    )

    assert found == answers


def test_a_quick_answer_is_sent_as_a_message_and_the_setting_turns_them_off(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const events = [event('e1', { text: 'Which one: the first or the second?' })];
        const asked = { events, more: false, waiting: [] };
        t.chat.show(session('a'));
        await t.reply(t.pending('kernel.sessions.chat')[0], asked);
        const quick = () => [...t.root.querySelectorAll('.quick-answer')];
        const offered = quick().map((b) => b.textContent);
        t.type('draft stays');
        quick()[1].click();
        await settle();
        const sent = t.pending('kernel.sessions.send')
          .map(({ params: { id, text } }) => ({ id, text }));
        const handlers = [];
        const settings = { get: () => ({ value: false }), onChange: (h) => handlers.push(h) };
        const view = new QuestionView({ kernel: t.kernel.client, settings, say: () => {} });
        view.show(session('a'), asked.events);
        t.chat.show(asking(question, 'question'));
        const withCard = quick().length;
        return { offered, sent, box: t.box().value, off: view.quick.hidden, withCard };
        """,
    )

    assert result == {
        "offered": ["the first", "the second"],
        "sent": [{"id": "a", "text": "the second"}],
        "box": "draft stays",
        "off": True,
        "withCard": 0,
    }


def test_a_question_asked_in_the_agents_message_sends_nobody_to_the_terminal(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const events = [event('e1', { text: 'It works.\\n\\nShall I fix it?' })];
        const status = () => t.root.querySelector('.chat-status');
        t.chat.show(session('a', { state: 'waiting', waitingFor: 'question' }));
        await t.reply(t.pending('kernel.sessions.chat')[0], { events, more: false, waiting: [] });
        const inChat = status().hidden;
        const offered = [...t.root.querySelectorAll('.quick-answer')].map((b) => b.textContent);
        t.chat.show(asking(question, 'question'));
        await settle();
        return { inChat, offered, inTerminal: status().hidden };
        """,
    )

    assert result == {"inChat": True, "offered": ["Yes", "No"], "inTerminal": False}
