"""The chat's activity line, its logic and its view on a fake kernel, run in a browser: where
a turn begins, the turn's latest tool call, a tool call in a few words cut in its middle, the
length of each finished turn on its answer, a compaction asked for under way, and one
announcement for a screen reader."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.test_chat_logic import modules_page


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    """Run `body` with the activity line's logic and the chat's test support imported."""
    return page.evaluate(
        f"""async () => {{
            const activity = await import('/chat-activity.js');
            const {{ settle }} = await import('/support.js');
            const {{ EMPTY, event, session, fakeChat }} = await import('/chat-support.js');
            const at = (seconds) =>
                new Date(Date.UTC(2026, 11, 8, 10, 0, seconds)).toISOString();
            const by = (kind) => ({{ kind, session: null }});
            const person = (id, seconds, fields = {{}}) =>
                event(id, {{ at: at(seconds), sender: by('person'), ...fields }});
            const agent = (id, seconds, fields = {{}}) =>
                event(id, {{ at: at(seconds), ...fields }});
            const npm = '{{"command": "npm test"}}';
            const tool = (id, seconds, fields = {{}}) =>
                event(id, {{ at: at(seconds), kind: 'tool', tool: 'Bash', text: npm, ...fields }});
            const notice = (id, seconds) =>
                event(id, {{ at: at(seconds), kind: 'notice', sender: by('kernel') }});
            {body}
        }}"""
    )


def test_a_turn_begins_with_a_message_unless_the_agent_was_at_its_tools(page: Page) -> None:
    result = run(
        page,
        """
        const events = [
          person('p1', 0), agent('a1', 5),
          person('p2', 10), tool('t1', 12, { result: 'ok' }), person('late', 14), agent('a2', 20),
          notice('report', 30), agent('a3', 31),
          notice('compacted', 40), person('p3', 41), tool('t2', 42, { result: 'ok' }),
          notice('mid', 43), agent('a4', 44),
        ];
        return activity.turnStarts(events).map((index) => events[index].id);
        """,
    )

    assert result == ["p1", "p2", "report", "compacted", "p3"]


def test_the_turn_under_way_keeps_its_start_through_a_permission_and_after_a_stop(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const asked = [person('p1', 0), tool('t1', 2, { result: 'ok' }), tool('t2', 3)];
        const working = (seconds) => session('a', { state: 'working', since: at(seconds) });
        const permitted = activity.currentTurn(asked, working(30));
        const stopped = [...asked, person('p2', 40)];
        const again = activity.currentTurn(stopped, working(41));
        const unread = activity.currentTurn([tool('t3', 50)], working(45));
        return [permitted, again, unread]
          .map(({ start, began }) => [start, new Date(began).toISOString()]);
        """,
    )

    assert result == [
        [0, "2026-12-08T10:00:00.000Z"],
        [3, "2026-12-08T10:00:40.000Z"],
        [None, "2026-12-08T10:00:45.000Z"],
    ]


def test_the_line_under_working_is_the_turns_latest_call_returned_or_not(page: Page) -> None:
    result = run(
        page,
        """
        const read = { tool: 'Read', text: '{"file_path": "src/app.ts"}' };
        const turn = [person('p1', 0), tool('t1', 1), tool('t2', 2, read)];
        const done = (events) =>
          events.map((each) => ({ ...each, result: each.kind === 'tool' ? 'ok' : null }));
        return [
          activity.doing(turn, 0),
          activity.doing([...done(turn), agent('a1', 3)], 0),
          activity.doing([...done(turn), notice('n', 3)], 0),
          activity.doing([person('p2', 0), agent('a2', 1)], 0),
          activity.doing([tool('old', 0), person('p3', 1)], 1),
        ];
        """,
    )

    assert result == [
        {"kind": "tool", "tool": "Read", "words": "src/app.ts"},
        {"kind": "tool", "tool": "Read", "words": "src/app.ts"},
        {"kind": "tool", "tool": "Read", "words": "src/app.ts"},
        None,
        None,
    ]


def test_a_tool_call_in_a_few_words_and_cut_in_its_middle(page: Page) -> None:
    result = run(
        page,
        """
        const { toolWords } = await import('/call-words.js');
        const words = (text, name = 'Tool') => toolWords({ tool: name, text }).words;
        const code = 'text(await tools.exec_command({cmd:"ls -a",workdir:"/w"}));';
        return [
          words('{"description": "Run them", "command": "npm   test  -- --watch"}'),
          words('{"command": ["bash", "-lc", "cargo build"], "workdir": "/w"}'),
          words('{"command": ["git", "status"]}'),
          words('{"limit": 3, "symbol": "Kernel"}'),
          words('*** Begin Patch'),
          words(JSON.stringify({ input: code })),
          toolWords({ text: '{}' }),
          activity.middleCut('/workspaces/project/src/very/deep/file.ts', 21),
          activity.middleCut('short', 21),
          [5, 75, 3725].map((seconds) => activity.duration(seconds * 1000)),
        ];
        """,
    )

    assert result == [
        "npm test -- --watch",
        "cargo build",
        "git status",
        "Kernel",
        "*** Begin Patch",
        "ls -a",
        {"tool": "Tool", "words": ""},
        "/workspace…ep/file.ts",
        "short",
        ["5s", "1m 15s", "1h 02m"],
    ]


def test_each_finished_turn_has_its_length_and_the_one_under_way_none(page: Page) -> None:
    result = run(
        page,
        """
        const events = [
          agent('partial', 0),
          person('p1', 10), tool('t1', 12, { result: 'ok' }), agent('a1', 75),
          person('p2', 80), agent('quick', 80),
          person('p3', 90),
          person('p4', 100), tool('t2', 105, { result: 'ok' }), agent('a4', 112),
        ];
        return [[...activity.turnLengths(events)], [...activity.turnLengths(events, true)]];
        """,
    )

    assert result == [[["a1", 65000], ["a4", 12000]], [["a1", 65000]]]


def test_the_view_shows_the_turn_under_way_then_its_length_on_the_answer(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const began = new Date(Date.now() - 75_000).toISOString();
        const asked = event('p1', { at: began, sender: by('person'), text: 'Run the tests' });
        const running = event('t1', { at: began, kind: 'tool', tool: 'Bash', text: npm });
        const working = session('a', { state: 'working', since: began });
        t.chat.show(working);
        const read = { events: [asked, running], more: false, waiting: [] };
        await t.reply(t.pending('kernel.sessions.chat')[0], read);
        const status = t.root.querySelector('.chat-status');
        const part = (name) => status.querySelector(name);
        const line = () => ({
          label: part('.chat-state').textContent,
          moving: part('.chat-spin').hasAttribute('data-moving'),
          elapsed: part('.chat-elapsed').hidden ? null : part('.chat-elapsed').textContent,
          doing: part('.chat-doing').hidden ? null : part('.chat-doing').title,
          said: part('[role="status"]').textContent,
          took: [...t.root.querySelectorAll('.msg-took')].map((mark) => mark.textContent),
        });
        const first = line();
        const announced = [];
        const said = part('[role="status"]');
        new MutationObserver(() => announced.push(said.textContent))
          .observe(said, { childList: true, characterData: true, subtree: true });
        await t.change({ session: 'a', event: { ...running, result: '3 passed' } });
        const after = line();
        const answer = event('a1', { text: 'All pass.', at: new Date().toISOString() });
        await t.change({ session: 'a', event: answer });
        const done = line();
        t.chat.show({ ...working, state: 'idle', since: answer.at });
        await settle();
        const [returned, answered] = [after.doing, done.doing];
        return { first, returned, answered, idle: line(), announced };
        """,
    )

    assert result["first"] == {
        "label": "Working",
        "moving": True,
        "elapsed": "1m 15s",
        "doing": "Bash: npm test",
        "said": "The agent is working.",
        "took": [],
    }
    assert (result["returned"], result["answered"]) == ("Bash: npm test", "Bash: npm test")
    assert result["idle"] == {
        "label": "Idle",
        "moving": False,
        "elapsed": None,
        "doing": None,
        "said": "",
        "took": ["Worked for 1m 15s"],
    }
    assert result["announced"] == [""]


def test_a_compaction_asked_for_shows_while_it_runs_with_its_time(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const idle = session('a', { state: 'idle', since: at(0) });
        t.chat.show(idle, true, { changes: ['compaction'] });
        await t.reply(t.pending('kernel.sessions.chat')[0], EMPTY);
        const since = new Date(Date.now() - 12_000).toISOString();
        const reason = 'The agent is compacting the conversation.';
        const label = 'Compact now';
        const making = { kind: 'compaction', value: 'now', label, at: since, since, reason };
        const changes = { id: 'a', waiting: [making], making, last: null };
        await t.reply(t.pending('kernel.sessions.changes')[0], changes);
        const status = t.root.querySelector('.chat-status');
        const part = (name) => status.querySelector(name);
        const shown = () => [
          part('.chat-state').textContent,
          part('.chat-elapsed').hidden ? null : part('.chat-elapsed').textContent,
          part('.chat-doing').hidden,
          part('[role="status"]').textContent,
        ];
        const under = shown();
        const done = { id: 'a', waiting: [], making: null, last: null };
        t.kernel.socket().event('kernel.sessions.changes.changed', 9, done);
        await settle();
        return [under, shown()];
        """,
    )

    assert result == [
        ["Compacting the conversation", "12s", False, "The agent is compacting the conversation."],
        ["Idle", None, True, ""],
    ]


def test_a_wait_in_the_terminal_offers_the_terminal_while_the_chat_shows_alone(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        let shown = false;
        const opened = [];
        t.chat.openTerminal = () => opened.push('open');
        Object.defineProperty(t.chat, 'terminalShown', { get: () => shown });
        const since = new Date().toISOString();
        const asking = session('a', { state: 'waiting', waitingFor: 'question', since });
        t.chat.show(asking);
        const read = { events: [], more: false, waiting: [] };
        await t.reply(t.pending('kernel.sessions.chat')[0], read);
        const button = t.root.querySelector('.chat-open-terminal');
        const alone = { hidden: button.hidden, text: button.textContent };
        button.click();
        shown = true;
        t.chat.show(asking);
        await settle();
        const beside = button.hidden;
        shown = false;
        t.chat.show({ ...asking, state: 'idle', waitingFor: null });
        await settle();
        return { alone, opened, beside, idle: button.hidden };
        """,
    )

    assert result == {
        "alone": {"hidden": False, "text": "Open the terminal"},
        "opened": ["open"],
        "beside": True,
        "idle": True,
    }


def test_a_question_in_bold_is_answered_in_the_chat(page: Page) -> None:
    found = run(
        page,
        """const asked = session('s', { state: 'waiting', waitingFor: 'question' });
        const ask = (text) => activity.askedInChat(asked, [agent('a', 1, { text })]);
        return [ask('Done.\\n\\n**Restart now?**'), ask('Why? (see "the log?")'), ask('Done.')];""",
    )

    assert found == [True, True, False]
