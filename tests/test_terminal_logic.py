"""The terminal view's logic and its handling of the terminal stream, run as the page's
modules in a browser against a fake kernel."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules, run


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_only_a_session_whose_harness_declares_a_terminal_has_one(page: Page) -> None:
    result = run(
        page,
        """
        const harnesses = [
            { id: 'cc', capabilities: { terminal: true } },
            { id: 'fake', capabilities: { terminal: false } },
        ];
        const session = (harness, name) => ({ id: 's', harness, place: 'local', terminal: name });
        return [
            terminal.hasTerminal(session('cc', 's'), harnesses),
            terminal.hasTerminal(session('cc', null), harnesses),
            terminal.hasTerminal(session('fake', 's'), harnesses),
            terminal.hasTerminal(session('gone', 's'), harnesses),
            terminal.hasTerminal(null, harnesses),
            terminal.terminalOf(session('cc', 's')),
        ];
        """,
    )

    assert result == [True, False, False, False, False, {"place": "local", "name": "s"}]


def test_a_screen_replaces_the_view_and_a_letter_cut_in_two_is_drawn_whole(page: Page) -> None:
    result = run(
        page,
        """
        const bytes = new TextEncoder().encode('zażółć');
        const data = (part) => terminal.toBase64(part);
        const feed = new terminal.TerminalFeed();
        return [
            feed.take({ data: data(bytes.slice(0, 3)), screen: true }),
            feed.take({ data: data(bytes.slice(3, 6)) }),
            feed.take({ data: data(bytes.slice(6)), screenTooLarge: true }),
            feed.take({ data: data(bytes.slice(6)) }),
            feed.take({ data: '', ended: true }),
            [...terminal.fromBase64(data(bytes))].length,
        ];
        """,
    )

    assert result == [
        {"reset": True, "text": "za", "ended": False},
        {"reset": False, "text": "żó", "ended": False},
        {"reset": True, "text": "łć", "ended": False},
        {"reset": False, "text": "łć", "ended": False},
        {"reset": False, "text": "", "ended": True},
        10,
    ]


def test_input_goes_in_the_order_typed_one_request_at_a_time(page: Page) -> None:
    result = run(
        page,
        """
        const sent = [], failures = [], waits = [];
        const input = new terminal.InputQueue(
            (data) => {
                sent.push(new TextDecoder().decode(data));
                return new Promise((resolve, reject) => waits.push({ resolve, reject }));
            },
            (error) => failures.push(error.message),
        );
        input.push(terminal.typedText('ż'));
        input.push(terminal.typedText('a'));
        input.push(terminal.typedBinary('\\x1b[M !!'));
        const first = [...sent];
        waits[0].reject(new Error('refused'));
        await settle();
        waits[1].resolve();
        await settle();
        input.push(terminal.typedText('b'));
        input.clear();
        return { first, sent, failures, sending: input.sending };
        """,
    )

    assert result == {
        "first": ["ż"],
        "sent": ["ż", "a\x1b[M !!", "b"],
        "failures": ["refused"],
        "sending": True,
    }


def test_a_size_is_sent_when_it_changes_and_always_when_shown_again(page: Page) -> None:
    result = run(
        page,
        """
        const sizes = new terminal.SizeKeeper();
        const size = (width, height) => ({ width, height });
        const sent = [
            sizes.next(size(80, 24), false),
            sizes.next(size(80, 24), false),
            sizes.next(size(100, 30), false),
            sizes.next(size(100, 30), true),
        ];
        sizes.forget();
        sent.push(sizes.next(size(100, 30), false));
        return sent;
        """,
    )

    assert result == [
        {"width": 80, "height": 24},
        None,
        {"width": 100, "height": 30},
        {"width": 100, "height": 30},
        {"width": 100, "height": 30},
    ]


def test_copying_and_pasting_follow_the_shortcuts_of_the_system(page: Page) -> None:
    result = run(
        page,
        """
        const key = (code, more = {}) => ({ type: 'keydown', code, ctrlKey: false, shiftKey: false,
            altKey: false, metaKey: false, ...more });
        const ctrl = { ctrlKey: true };
        return [
            terminal.clipboardKey(key('KeyC', ctrl), false, true),
            terminal.clipboardKey(key('KeyC', ctrl), false, false),
            terminal.clipboardKey(key('KeyC', ctrl), true, true),
            terminal.clipboardKey(key('KeyV', ctrl), false, false),
            terminal.clipboardKey(key('KeyV', { ctrlKey: true, shiftKey: true }), false, false),
            terminal.clipboardKey(key('Insert', { shiftKey: true }), false, false),
            terminal.clipboardKey(key('KeyC', { ctrlKey: true, type: 'keyup' }), false, true),
            terminal.clipboardKey(key('Escape'), false, true),
        ];
        """,
    )

    assert result == ["copy", None, None, "paste", "paste", "paste", None, None]


def test_the_view_says_why_it_shows_no_live_terminal(page: Page) -> None:
    result = run(
        page,
        """
        const errors = [
            new api.RpcError(-32003, 'Terminal not found', {}),
            new api.RpcError(-32001, 'Place unreachable', { reason: 'tmux is not installed' }),
            new api.RpcError(api.UNREACHABLE, 'The kernel cannot be reached'),
            new api.RpcError(-32602, 'Invalid params', { reason: 'too wide' }),
        ];
        return {
            phases: errors.map(terminal.phaseOfError),
            notices: [
                terminal.noticeOf('live', null, false),
                terminal.noticeOf('watching', null, false),
                terminal.noticeOf('live', null, true),
                terminal.noticeOf('ended', null, false),
                terminal.noticeOf('reconnecting', null, false),
                terminal.noticeOf('unreachable', 'tmux is not installed', false),
                terminal.noticeOf('failed', 'Invalid params: too wide', false),
            ],
        };
        """,
    )

    assert result["phases"] == [
        ["ended", None],
        ["unreachable", "tmux is not installed"],
        ["reconnecting", None],
        ["failed", "Invalid params: too wide"],
    ]
    assert result["notices"] == [
        None,
        None,
        {"text": "This terminal has ended.", "retry": False},
        {"text": "This terminal has ended.", "retry": False},
        {"text": "Reconnecting…", "retry": False},
        {"text": "The place cannot be reached: tmux is not installed", "retry": True},
        {"text": "Invalid params: too wide", "retry": True},
    ]


def test_a_session_opens_in_the_chat_or_the_view_kept_for_it_while_it_has_it(page: Page) -> None:
    result = run(
        page,
        """
        const stored = new Map();
        const storage = {
            getItem: (key) => stored.get(key) ?? null,
            setItem: (key, value) => stored.set(key, value),
        };
        const session = { id: 's1' };
        const all = ['terminal', 'chat', 'both'];
        const before = main.viewOf(main.readViews(storage), session, all);
        main.keepView(storage, 's1', 'terminal');
        main.keepView(storage, 's2', 'chat');
        const views = main.readViews(storage);
        stored.set('qoqpit.views', 'not json');
        const broken = main.readViews(storage);
        return [
            before,
            views,
            main.viewOf(views, session, all),
            main.viewOf(views, session, ['chat']),
            main.viewOf(views, session, ['chat', 'screen:p.s']),
            main.viewOf({ s1: 'screen:p.s' }, session, ['chat', 'screen:p.s']),
            main.viewOf(views, null, all),
            main.viewOf(views, { id: 'plain' }, ['terminal']),
            broken,
        ];
        """,
    )

    assert result == [
        "chat",
        {"s1": "terminal", "s2": "chat"},
        "terminal",
        "chat",
        "chat",
        "screen:p.s",
        "chat",
        "terminal",
        {},
    ]


def test_notifications_reach_their_handlers_and_are_not_events(page: Page) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        const got = [];
        kernel.client.onNotification('kernel.terminals.output', (params) => got.push(params));
        kernel.client.start();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 3, reload: false, run: 'a' });
        await settle();
        kernel.socket().notify('kernel.terminals.output', { name: 't', data: '' });
        kernel.socket().notify('kernel.other.stream', { name: 'u' });
        return { got, sequence: kernel.client.sequence, log: kernel.log };
        """,
    )

    assert result["got"] == [{"name": "t", "data": ""}]
    assert result["sequence"] == 3
    assert result["log"] == [["status", "connected"], ["ready", True]]


def test_after_a_lost_connection_the_view_reconnects_and_shows_the_current_screen(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const root = document.createElement('section');
        root.style.cssText = 'width: 640px; height: 360px; display: flex';
        document.body.append(root);
        const kernel = fakeKernel(terminal.TERMINAL_TOPICS);
        const view = new terminal.TerminalView({ kernel: kernel.client, root, mac: false });
        const methods = () => kernel.socket().sent.map((request) => request.method)
            .filter((method) => method !== 'kernel.terminals.resize');
        const notice = () => (root.querySelector('.terminal-notice').hidden
            ? null : root.querySelector('.terminal-notice').textContent);
        const session = { id: 's1', place: 'local', terminal: 's1', state: 'idle' };
        kernel.client.start();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
        await settle();
        view.show(session, false);
        const hidden = methods();
        view.show(session, true);
        await settle();
        const sent = (socket, method) => socket.sent.filter((request) => request.method === method);
        const [watch] = sent(kernel.socket(), 'kernel.terminals.watch');
        kernel.socket().reply(null, watch.id);
        await settle();
        await new Promise((resolve) => requestAnimationFrame(resolve));
        const screen = (text) => ({
            place: 'local', name: 's1', screen: true,
            data: terminal.toBase64(terminal.typedText(text)),
        });
        kernel.socket().notify('kernel.terminals.output', screen('first'));
        kernel.socket().close();
        const lost = notice();
        kernel.waits[0].run();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
        await settle();
        const again = methods();
        const waiting = notice();
        kernel.socket().notify('kernel.terminals.output', screen('current'));
        const shown = notice();
        view.show({ ...session, state: 'ended' }, true);
        const ended = notice();
        view.show(session, false);
        const resized = sent(kernel.sockets[0], 'kernel.terminals.resize').length > 0;
        const last = methods().at(-1);
        return { hidden, watch: watch.params, lost, again, waiting, shown, ended, resized, last };
        """,
    )

    assert result["hidden"] == ["kernel.subscribe"]
    assert result["watch"] == {"place": "local", "name": "s1"}
    assert result["lost"] == "Reconnecting…"
    assert result["again"] == ["kernel.subscribe", "kernel.terminals.watch"]
    assert result["waiting"] == "Reconnecting…"
    assert result["shown"] is None
    assert result["ended"] == "This terminal has ended."
    assert result["resized"] is True
    assert result["last"] == "kernel.terminals.unwatch"


def test_a_view_added_by_another_part_is_offered_and_shows_its_sections(page: Page) -> None:
    result = run(
        page,
        """
        const layout = new DOMParser().parseFromString(
            await (await fetch('/index.html')).text(), 'text/html');
        document.body.replaceChildren(...layout.body.children);
        const stored = new Map();
        const storage = {
            getItem: (key) => stored.get(key) ?? null,
            setItem: (key, value) => stored.set(key, value),
        };
        const shown = [], chats = [];
        const area = new main.MainArea({
            root: document.body,
            storage,
            chat: { show: (s) => chats.push(s?.id ?? null) },
            terminal: { show: (s, visible) => shown.push(visible) },
        });
        const extra = document.createElement('section');
        document.querySelector('#workspace').append(extra);
        const read = () => ({
            views: document.querySelector('#views').hidden
                ? [] : area.viewItems().map((item) => item.label),
            hidden: ['#chat', '#terminal'].map((s) => document.querySelector(s).hidden)
                .concat(extra.hidden),
            view: document.querySelector('#workspace').dataset.view,
        });
        area.show({ id: 's1', name: 'One', harness: 'fake', terminal: null }, []);
        const plain = read();
        area.addView({ id: 'screen:p.s', label: 'Board', available: (s) => s?.id === 's1',
            sections: [extra] });
        const offered = read();
        document.querySelector('#views .view-button').click();
        document.querySelectorAll('.view-menu .menu-row')[1].click();
        const chosen = read();
        area.show({ id: 's2', name: 'Two', harness: 'fake', terminal: null }, []);
        const kept = storage.getItem('qoqpit.views');
        return { plain, offered, chosen, other: read(), shown, kept, chats: [...new Set(chats)] };
        """,
    )

    assert result["plain"] == {"views": [], "hidden": [False, True, False], "view": "chat"}
    assert result["offered"] == {
        "views": ["Chat", "Board"],
        "hidden": [False, True, True],
        "view": "chat",
    }
    assert result["chosen"] == {
        "views": ["Chat", "Board"],
        "hidden": [True, True, False],
        "view": "screen:p.s",
    }
    assert result["other"] == {"views": [], "hidden": [False, True, True], "view": "chat"}
    assert set(result["shown"]) == {False}
    assert result["kept"] == '{"s1":"screen:p.s"}'
    assert result["chats"] == ["s1", "s2"]


def test_a_late_failure_of_one_terminal_leaves_the_next_one_shown_alone(page: Page) -> None:
    result = run(
        page,
        """
        const { kernel, view, notice, sent, output, session } = await fakeTerminalView();
        const { RpcError } = api;
        view.show(session('a'), true);
        await settle();
        view.type(terminal.typedText('for a'));
        const [toA] = sent('kernel.terminals.send');
        view.show(session('b'), true);
        await settle();
        output('b', 'screen of b', { screen: true });
        kernel.socket().fail({ code: -32003, message: 'Terminal not found', data: {} }, toA.id);
        await settle();
        const afterA = { notice: notice(), stdin: view.term.options.disableStdin };
        view.type(terminal.typedText('for b'));
        const toB = sent('kernel.terminals.send').at(-1);
        kernel.socket().fail({ code: -32003, message: 'Terminal not found', data: {} }, toB.id);
        await settle();
        return {
            afterA,
            sends: sent('kernel.terminals.send').map((request) => request.params.name),
            afterB: notice(),
        };
        """,
    )

    assert result["afterA"] == {"notice": None, "stdin": False}
    assert result["sends"] == ["a", "b"]
    assert result["afterB"] == "This terminal has ended."


def test_a_late_watch_or_input_failure_leaves_the_restarted_terminal_working(page: Page) -> None:
    result = run(
        page,
        """
        const { kernel, view, notice, sent, output, session } = await fakeTerminalView();
        const socket = kernel.socket();
        const change = (sequence, change) => socket.event(
          'kernel.terminals.changed', sequence, { place: 'local', name: 'a', change },
        );
        view.show(session('a'), true);
        const [oldWatch] = sent('kernel.terminals.watch');
        view.type(terminal.typedText('old request'));
        const [oldInput] = sent('kernel.terminals.send');
        change(2, 'ended');
        change(3, 'started');
        output('a', 'the new screen', { screen: true });

        const missing = { code: -32003, message: 'Terminal not found', data: {} };
        socket.fail(missing, oldWatch.id);
        socket.fail(missing, oldInput.id);
        await settle();
        view.type(terminal.typedText('new request'));
        return {
          notice: notice(), stdin: view.term.options.disableStdin,
          watches: sent('kernel.terminals.watch').length,
          sends: sent('kernel.terminals.send').length,
        };
        """,
    )

    assert result == {"notice": None, "stdin": False, "watches": 2, "sends": 2}


def test_a_screen_too_large_to_send_is_explained_and_output_still_shows(page: Page) -> None:
    result = run(
        page,
        """
        const { view, notice, output, session } = await fakeTerminalView();
        view.show(session('a'), true);
        await settle();
        output('a', '', { screenTooLarge: true });
        const large = notice();
        output('a', 'new output');
        await new Promise((resolve) => view.term.write('', resolve));
        const line = view.term.buffer.active.getLine(0).translateToString(true);
        output('a', 'whole', { screen: true });
        return { large, line, after: notice() };
        """,
    )

    assert result == {
        "large": "The screen is too large to show; what the terminal writes now is shown.",
        "line": "new output",
        "after": None,
    }
