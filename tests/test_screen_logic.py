"""The logic of the plugins' screens in the page and of their client, run as modules in a
browser: what the page passes on and refuses, the watchdog, the theme, the tabs and views,
the list of plugins, and extra subscriptions of the API client."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    """Run `body` as an async function with the modules imported, and return its result."""
    return page.evaluate(
        f"""async () => {{
            const host = await import('/screen-host.js');
            const client = await import('/screen-client.js');
            const screens = await import('/screens.js');
            const plugins = await import('/plugin-list.js');
            const {{ fakeKernel, settle }} = await import('/support.js');
            const port = () => {{
              const sent = [];
              return {{ sent, postMessage: (message) => sent.push(message), close() {{}} }};
            }};
            {body}
        }}"""
    )


def test_the_page_passes_on_calls_subscriptions_and_its_requests_and_nothing_else(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const r = host.refusal;
        return [
          r({ id: 1, type: 'call', method: 'kernel.info' }),
          r({ id: 2, type: 'call', method: 'board.list', params: { all: true } }),
          r({ id: 3, type: 'subscribe', topics: ['kernel.sessions.changed'] }),
          r({ id: 4, type: 'request', name: 'selectSession', params: { id: 's1' } }),
          r({ id: 5, type: 'request', name: 'showMessage', params: { text: 'Done' } }),
          r({ type: 'call', method: 'kernel.info' }),
          r('kernel.info'),
          r({ id: 6, type: 'call', method: 'kernel.subscribe', params: {} }),
          r({ id: 7, type: 'call', method: 'kernel.info', params: [1] }),
          r({ id: 8, type: 'call', method: 'x'.repeat(201) }),
          r({ id: 9, type: 'subscribe', topics: [] }),
          r({ id: 10, type: 'subscribe', topics: Array(21).fill('a') }),
          r({ id: 11, type: 'request', name: 'reload', params: {} }),
          r({ id: 12, type: 'request', name: 'openNote', params: {} }),
          r({ id: 13, type: 'request', name: 'showMessage', params: { text: 'x'.repeat(301) } }),
          r({ id: 14, type: 'request', name: 'showMessage', params: { text: '  ' } }),
          r({ id: 15, type: 'eval', code: '1' }),
          host.frameAddress({ address: '/plugins/board/board.html' }, 'ab'),
          /^[0-9a-f]{32}$/.test(host.newToken()),
        ];
        """,
    )

    assert result == [
        None,
        None,
        None,
        None,
        None,
        "Not a request",
        "Not a request",
        "kernel.subscribe is the page's; use on(topic)",
        "Params are not an object",
        "No method",
        "No topics",
        "No topics",
        "The page does not reload",
        "No id",
        "A message is text of at most 300 characters",
        "A message is text of at most 300 characters",
        "Unknown request",
        "/plugins/board/board.html#qoqpit-ab",
        True,
    ]


def test_a_frame_answers_each_request_and_refuses_beyond_its_limit(page: Page) -> None:
    result = run(
        page,
        """
        const never = new Promise(() => {});
        const fake = {
          session: null, theme: null,
          handle: (frame, { method }) => {
            if (method === 'slow') return never;
            const invalid = { code: -32602, message: 'Invalid params', data: { x: 1 } };
            return method === 'bad' ? Promise.reject(invalid) : Promise.resolve({ echoed: method });
          },
        };
        const frame = new host.ScreenFrame(fake, { title: 'Board', address: '/nothing.html' });
        frame.port = port();
        frame.received({ id: 1, type: 'call', method: 'kernel.info' });
        frame.received({ id: 2, type: 'call', method: 'bad' });
        frame.received({ id: 3, type: 'call', method: 'kernel.subscribe' });
        frame.received({ type: 'call' });
        await settle();
        for (let id = 10; id < 10 + host.LIMITS.inFlight; id += 1) {
          frame.received({ id, type: 'call', method: 'slow' });
        }
        frame.received({ id: 99, type: 'call', method: 'kernel.info' });
        await settle();
        const stale = frame.port;
        frame.port = port();
        return { replies: stale.sent, after: frame.port.sent, waiting: frame.waiting };
        """,
    )

    replies = {reply["id"]: reply for reply in result["replies"]}
    assert replies[1] == {"type": "reply", "id": 1, "result": {"echoed": "kernel.info"}}
    assert replies[2]["error"] == {"code": -32602, "message": "Invalid params", "data": {"x": 1}}
    assert replies[3]["error"]["data"]["reason"] == "kernel.subscribe is the page's; use on(topic)"
    assert replies[99]["error"]["data"]["reason"] == "Too many requests at once"
    assert set(replies) == {1, 2, 3, 99}
    assert result["after"] == []
    assert result["waiting"] == 32


def test_a_frame_that_stops_answering_is_stopped_and_can_be_loaded_again(page: Page) -> None:
    result = run(
        page,
        """
        const { ping, answer } = host.LIMITS;
        const frame = new host.ScreenFrame({}, { title: 'Board', address: '/nothing.html' });
        frame.port = port();
        const checks = [frame.check(0), frame.check(ping), frame.check(answer - 1)];
        frame.received({ type: 'pong', ping: 1 });
        checks.push(frame.check(answer - 1), frame.check(answer + ping));
        checks.push(frame.check(2 * answer + ping));
        const sent = frame.port.sent;
        frame.stop('answer');
        const stopped = frame.element.textContent;
        checks.push(frame.check(10 * answer));
        frame.element.querySelector('button').click();
        const iframe = frame.element.querySelector('iframe');
        const [sandbox, src] = [iframe.getAttribute('sandbox'), iframe.getAttribute('src')];
        return { checks, sent, stopped, sandbox, src };
        """,
    )

    assert result["checks"] == [None, None, None, None, None, "answer", None]
    assert result["sent"] == [{"type": "ping", "ping": 1}, {"type": "ping", "ping": 2}]
    assert result["stopped"] == "Board stopped responding and was closed.Load it again"
    assert result["sandbox"] == "allow-scripts"
    assert result["src"].startswith("/nothing.html#qoqpit-")


def test_a_frame_that_never_connects_is_stopped_but_not_while_the_page_is_hidden(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const { answer } = host.LIMITS;
        let now = 1000;
        let hidden = false;
        const document_ = { hidden: false, styleSheets: [] };
        Object.defineProperty(document_, 'hidden', { get: () => hidden });
        const window_ = {
          document: document_, addEventListener() {}, getComputedStyle: (e) => getComputedStyle(e),
        };
        const options = { kernel: fakeKernel().client, requests: {}, window: window_ };
        const hosting = new host.ScreenHost({ ...options, now: () => now });
        const frame = hosting.frame({ title: 'Silent', address: '/nothing.html' });
        const seen = [];
        hosting.check();
        now += answer - 1;
        hosting.check();
        seen.push(frame.element.textContent);
        hidden = true;
        now += 5 * answer;
        hosting.check();
        hidden = false;
        hosting.check();
        now += answer - 1;
        hosting.check();
        seen.push(frame.element.querySelector('iframe') !== null);
        now += 1;
        hosting.check();
        seen.push(frame.element.textContent);
        frame.element.querySelector('button').click();
        seen.push(frame.element.querySelector('iframe') !== null);
        return seen;
        """,
    )

    assert result == [
        "",
        True,
        "Silent did not connect to the page and was closed.Load it again",
        True,
    ]


def test_the_host_forwards_events_to_the_frames_that_subscribed_and_the_session_once(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        const subscribed = [];
        kernel.client.subscribe = async (topics) => { subscribed.push(topics); };
        const hosting = new host.ScreenHost({ kernel: kernel.client, requests: {} });
        const one = hosting.frame({ title: 'One', address: '/one.html' });
        const two = hosting.frame({ title: 'Two', address: '/two.html' });
        one.port = port();
        two.port = port();
        await hosting.subscribe(one, ['board.changed']);
        await hosting.subscribe(two, ['board.changed']);
        kernel.client.event({ topic: 'board.changed', sequence: 1, payload: { n: 1 } });
        hosting.setSession({ id: 's1' });
        hosting.setSession({ id: 's1' });
        let refusal;
        try {
          hosting.handle(one, { type: 'request', name: 'openNote', params: { id: 'n' } });
        } catch (error) {
          refusal = error.data.reason;
        }
        hosting.remove(two);
        kernel.client.event({ topic: 'board.changed', sequence: 2, payload: { n: 2 } });
        const frames = hosting.frames.size;
        return { subscribed, one: one.port.sent, two: two.port, frames, refusal };
        """,
    )

    assert result["subscribed"] == [["board.changed"], ["board.changed"]]
    assert result["one"] == [
        {"type": "event", "topic": "board.changed", "payload": {"n": 1}},
        {"type": "context", "session": {"id": "s1"}},
        {"type": "event", "topic": "board.changed", "payload": {"n": 2}},
    ]
    assert result["two"] is None
    assert result["frames"] == 1
    assert result["refusal"] == "This page cannot openNote yet"


def test_a_screen_is_given_every_token_of_the_page_with_its_value(page: Page) -> None:
    result = run(
        page,
        """
        const sheet = new CSSStyleSheet();
        sheet.replaceSync(':root { --surface: #fff; --space-1: 2px; color: red } p { --not: 1 }');
        document.adoptedStyleSheets = [sheet];
        const names = host.tokenNames([sheet]);
        const page = document.documentElement;
        const theme = host.themeOf(page, names, getComputedStyle(page));
        const root = document.createElement('div');
        client.applyTheme(root, { name: 'dark', tokens: { '--surface': '#111', color: 'red' } });
        const { style } = root;
        const applied = [root.dataset.theme, style.getPropertyValue('--surface'), style.color];
        return { names, theme, applied };
        """,
    )

    assert result["names"] == ["--space-1", "--surface"]
    assert result["theme"] == {"name": "light", "tokens": {"--space-1": "2px", "--surface": "#fff"}}
    assert result["applied"] == ["dark", "#111", ""]


def test_the_client_calls_subscribes_and_follows_the_page(page: Page) -> None:
    result = run(
        page,
        """
        const channel = port();
        const root = document.createElement('div');
        const theme = { name: 'light', tokens: { '--surface': '#fff' } };
        const qoqpit = new client.ScreenClient(channel, { session: null, theme }, root);
        const seen = [];
        qoqpit.onSession((session) => seen.push(['session', session.id]));
        qoqpit.onTheme((changed) => seen.push(['theme', changed.name]));
        qoqpit.onReady(() => seen.push(['ready']));
        const info = qoqpit.call('kernel.info');
        channel.onmessage({ data: { type: 'reply', id: 1, result: { name: 'qoqpit' } } });
        const refused = qoqpit.selectSession('gone').catch((error) => [error.code, error.reason]);
        const error = { code: -32004, message: 'Refused', data: { reason: 'No such session' } };
        channel.onmessage({ data: { type: 'reply', id: 2, error } });
        const subscribing = qoqpit.on('board.changed', ({ n }) => seen.push(['event', n]));
        channel.onmessage({ data: { type: 'reply', id: 3, result: null } });
        await subscribing;
        await qoqpit.on('board.changed', () => seen.push(['again']));
        channel.onmessage({ data: { type: 'event', topic: 'board.changed', payload: { n: 7 } } });
        channel.onmessage({ data: { type: 'context', session: { id: 's2' } } });
        const dark = { name: 'dark', tokens: { '--surface': '#111' } };
        channel.onmessage({ data: { type: 'context', theme: dark } });
        channel.onmessage({ data: { type: 'ping', ping: 4 } });
        channel.onmessage({ data: { type: 'ready' } });
        return {
          info: await info, refused: await refused, seen, sent: channel.sent,
          session: qoqpit.session.id,
          surface: root.style.getPropertyValue('--surface'),
          tokens: ['#qoqpit-' + 'a'.repeat(32), '#qoqpit-x', ''].map(client.tokenOf),
          outside: await client.connect().catch((error) => error.message),
        };
        """,
    )

    assert result["info"] == {"name": "qoqpit"}
    assert result["refused"] == [-32004, "No such session"]
    assert result["seen"] == [
        ["event", 7],
        ["again"],
        ["session", "s2"],
        ["theme", "dark"],
        ["ready"],
    ]
    assert result["sent"] == [
        {"type": "call", "method": "kernel.info", "params": {}, "id": 1},
        {"type": "request", "name": "selectSession", "params": {"id": "gone"}, "id": 2},
        {"type": "subscribe", "topics": ["board.changed"], "id": 3},
        {"type": "pong", "ping": 4},
    ]
    assert result["session"] == "s2"
    assert result["surface"] == "#111"
    assert result["tokens"] == ["a" * 32, None, None]
    assert result["outside"] == "This screen is shown only in the page of Qoqpit"


def test_tabs_views_and_plugins_are_drawn_from_what_the_kernel_lists(page: Page) -> None:
    result = run(
        page,
        """
        const board = { id: 'board', place: 'sidebar', title: 'Board', address: '/b/b.html' };
        const facts = { id: 'facts', place: 'session', title: 'Facts', address: '/b/f.html' };
        const failed = {
          id: 'odd', name: 'Odd', description: '', kinds: [], state: 'failed', reason: 'bad',
          sites: [],
        };
        const shown = {
          id: 'board', name: 'Board', description: 'Tasks.', kinds: ['screens', 'model-sources'],
          state: 'enabled', sites: ['https://cdn.example.com'],
        };
        return {
          arranged: screens.arrange([board, facts]),
          view: screens.viewId(facts),
          chosen: [screens.chosenTab('board', [board])?.id, screens.chosenTab('gone', [board])],
          gone: screens.gone([board, facts], [{ ...board, title: 'Tasks' }]).map((s) => s.id),
          plugins: [plugins.describePlugin(failed), plugins.describePlugin(shown)],
          labels: ['disabled', 'loading'].map(
            (state) => plugins.describePlugin({ ...shown, state }).stateLabel,
          ),
          ordered: plugins.ordered([shown, failed]).map((p) => p.id),
        };
        """,
    )

    assert result["arranged"]["tabs"][0]["id"] == "board"
    assert [screen["id"] for screen in result["arranged"]["views"]] == ["facts"]
    assert result["view"] == "screen:facts"
    assert result["chosen"] == ["board", None]
    assert result["gone"] == ["board", "facts"]
    assert result["plugins"][0]["stateLabel"] == "Failed to load"
    assert result["plugins"][0]["reason"] == "bad"
    assert result["plugins"][0]["enabled"] is False
    assert result["plugins"][1]["kinds"] == "Screens, Model sources"
    assert result["plugins"][1]["stateLabel"] is None
    assert result["labels"] == [None, "loading"]
    assert result["plugins"][1]["sites"] == "Loads from https://cdn.example.com"
    assert result["plugins"][1]["enabled"] is True
    assert result["ordered"] == ["board", "odd"]


def test_extra_topics_are_subscribed_on_every_connection_without_the_unknown_ones(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        kernel.client.start();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
        await settle();
        const adding = kernel.client.subscribe(['board.changed', 'kernel.sessions.changed']);
        const first = kernel.socket().sent.at(-1);
        kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
        await adding;
        await kernel.client.subscribe(['board.changed']);
        const refused = kernel.client.subscribe(['gone.changed']).catch((error) => error.message);
        const unknownTopic = (topic) => (
          { code: -32602, message: 'Unknown topics', data: { topics: [topic] } }
        );
        kernel.socket().fail(unknownTopic('gone.changed'));
        const unknown = await refused;
        kernel.socket().close();
        kernel.waits.at(-1).run();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
        await settle();
        const again = kernel.socket().sent.at(-1);
        kernel.socket().fail(unknownTopic('board.changed'));
        await settle();
        const ready = kernel.log.filter((entry) => entry[0] === 'ready').length;
        const [extra, sent] = [[...kernel.client.extra], kernel.socket().sent.length];
        return { first: first.params, again: again.params, unknown, extra, sent, ready };
        """,
    )

    assert result["first"] == {"topics": ["board.changed"]}
    assert result["again"] == {"topics": ["board.changed"]}
    assert result["unknown"] == "Unknown topics"
    assert result["extra"] == []
    assert result["sent"] == 2
    assert result["ready"] == 2
