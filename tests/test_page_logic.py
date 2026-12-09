"""The page's API client and the logic of its parts, run as modules in a browser."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules, run


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def test_the_first_connection_subscribes_from_now_and_reads_everything(page: Page) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        kernel.client.start();
        kernel.socket().open();
        const subscribe = kernel.socket().sent[0];
        kernel.socket().reply({ sequence: 7, reload: false, run: 'a' });
        await settle();
        kernel.socket().event('kernel.sessions.changed', 8, { id: 's1' });
        const { url } = kernel.socket();
        return { url, subscribe, log: kernel.log, sequence: kernel.client.sequence };
        """,
    )

    assert result["url"] == "ws://kernel.test/api/v1/ws"
    assert result["subscribe"]["method"] == "kernel.subscribe"
    assert result["subscribe"]["params"] == {"topics": ["kernel.sessions.changed"]}
    assert result["log"] == [
        ["status", "connected"],
        ["ready", True],
        ["event", "kernel.sessions.changed", {"id": "s1"}],
    ]
    assert result["sequence"] == 8


def test_a_dropped_connection_is_made_again_and_catches_up_from_the_last_event(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        kernel.client.start();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 3, reload: false, run: 'a' });
        await settle();
        kernel.socket().event('kernel.sessions.changed', 4, { id: 's1' });
        kernel.socket().close();
        const delay = kernel.waits[0].delay;
        kernel.waits[0].run();
        kernel.socket().open();
        const subscribe = kernel.socket().sent[0].params;
        kernel.socket().event('kernel.sessions.changed', 5, { id: 's2' });
        kernel.socket().event('kernel.sessions.changed', 5, { id: 'twice' });
        kernel.socket().reply({ sequence: 5, reload: false, run: 'a' });
        await settle();
        return { delay, subscribe, log: kernel.log.slice(3), sockets: kernel.sockets.length };
        """,
    )

    assert result["delay"] == 250
    assert result["sockets"] == 2
    assert result["subscribe"] == {"topics": ["kernel.sessions.changed"], "after": 4, "run": "a"}
    assert result["log"] == [
        ["status", "unreachable"],
        ["status", "connected"],
        ["event", "kernel.sessions.changed", {"id": "s2"}],
        ["ready", False],
    ]


def test_a_kernel_that_started_again_makes_the_client_read_everything_again(page: Page) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        kernel.client.start();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 3, reload: false, run: 'a' });
        await settle();
        kernel.socket().close();
        kernel.waits[0].run();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 40, reload: true, run: 'b' });
        await settle();
        kernel.socket().event('kernel.sessions.changed', 41, { id: 's1' });
        return {
            log: kernel.log.slice(2),
            sequence: kernel.client.sequence,
            run: kernel.client.run,
        };
        """,
    )

    assert result["log"] == [
        ["status", "unreachable"],
        ["status", "connected"],
        ["ready", True],
        ["event", "kernel.sessions.changed", {"id": "s1"}],
    ]
    assert (result["sequence"], result["run"]) == (41, "b")


def test_waits_between_attempts_grow_to_a_ceiling_and_start_over_once_connected(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        kernel.client.start();
        for (let attempt = 0; attempt < 5; attempt++) {
            kernel.socket().close();
            kernel.waits.at(-1).run();
        }
        kernel.socket().open();
        kernel.socket().close();
        return kernel.waits.map((wait) => wait.delay);
        """,
    )

    assert result == [250, 500, 1000, 2000, 2000, 250]


def test_calls_are_answered_refused_or_failed_with_the_connection(page: Page) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel();
        const outcome = (promise) => promise.then(
            (value) => ({ value }),
            (error) => ({ code: error.code, message: error.message, reason: error.reason }),
        );
        const before = await outcome(kernel.client.call('kernel.info'));
        kernel.client.start();
        kernel.socket().open();
        const answered = kernel.client.call('kernel.info');
        kernel.socket().reply({ name: 'qoqpit' });
        const refused = kernel.client.call('kernel.sessions.end', { id: 's1' });
        kernel.socket().fail({ code: -32004, message: 'Refused', data: { reason: 'not yet' } });
        const cut = kernel.client.call('kernel.sessions.list');
        kernel.socket().close();
        kernel.socket().reply({ late: true }, 99);
        return {
            before, answered: await outcome(answered),
            refused: await outcome(refused), cut: await outcome(cut),
        };
        """,
    )

    assert result["before"] == {
        "code": -1,
        "message": "The kernel cannot be reached",
        "reason": None,
    }
    assert result["answered"] == {"value": {"name": "qoqpit"}}
    assert result["refused"] == {"code": -32004, "message": "Refused", "reason": "not yet"}
    assert result["cut"]["code"] == -1


def test_the_address_follows_the_page(page: Page) -> None:
    result = run(
        page,
        """
        return [
            api.apiAddress({ protocol: 'http:', host: '127.0.0.1:7800' }),
            api.apiAddress({ protocol: 'https:', host: 'example.test' }),
        ];
        """,
    )

    assert result == ["ws://127.0.0.1:7800/api/v1/ws", "wss://example.test/api/v1/ws"]


def test_events_after_a_reading_of_the_list_apply_on_top_of_it(page: Page) -> None:
    result = run(
        page,
        """
        const session = (id, created, state) => ({ id, created, state, name: id });
        const list = new sidebar.SessionList();
        list.change(session('s1', '2026-01-01T00:00:02Z', 'working'));
        list.replace([
            session('s2', '2026-01-01T00:00:03Z', 'idle'),
            session('s1', '2026-01-01T00:00:02Z', 'idle'),
            session('s0', '2026-01-01T00:00:02Z', 'idle'),
        ]);
        list.change(session('s2', '2026-01-01T00:00:03Z', 'working'));
        list.change(session('s3', '2026-01-01T00:00:01Z', 'starting'));
        list.remove('s0');
        return list.ordered().map((s) => `${s.id}:${s.state}`);
        """,
    )

    assert result == ["s3:starting", "s1:idle", "s2:working"]


SIDEBAR_PRELUDE = """
    const { kernel, rows, sent } = await fakeSidebar();
    const at = (created) => `2026-01-01T00:00:0${created}Z`;
    const session = (id, created, state) => ({
        id, name: id, harness: 'fake', place: 'here', created: at(created), state,
    });
    const answer = (method, result) => {
        const request = kernel.socket().sent.find((sent) => sent.method === method);
        kernel.socket().reply(result, request.id);
    };
    kernel.client.start();
    kernel.socket().open();
    kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
    await settle();
"""


def test_the_sidebar_keeps_events_that_come_while_the_names_are_still_read(page: Page) -> None:
    result = run(
        page,
        SIDEBAR_PRELUDE
        + """
        const asked = sent();
        const sessions = [session('s0', 1, 'idle'), session('s2', 2, 'idle')];
        answer('kernel.sessions.list', { sessions });
        await settle();
        const listed = rows();
        kernel.socket().event('kernel.sessions.changed', 2, session('s1', 3, 'starting'));
        kernel.socket().event('kernel.sessions.changed', 3, session('s2', 2, 'working'));
        kernel.socket().event('kernel.sessions.removed', 4, { id: 's0' });
        answer('kernel.harnesses.list', { harnesses: [{ id: 'fake', name: 'Fake' }] });
        await settle();
        answer('kernel.terminals.list', { terminals: [], places: [{ id: 'here', name: 'Here' }] });
        await settle();
        return { asked, listed, shown: rows() };
        """,
    )

    assert result["asked"] == [
        "kernel.subscribe",
        "kernel.sessions.list",
        "kernel.harnesses.list",
        "kernel.terminals.list",
        "kernel.plainTerminals.list",
        "kernel.agentKinds.list",
    ]
    assert result["listed"] == ["s0:Idle:fake:here", "s2:Idle:fake:here"]
    assert result["shown"] == ["s2:Working:Fake:Here", "s1:Starting:Fake:Here"]


def test_a_reading_cut_off_by_the_connection_is_made_again_on_the_next_one(page: Page) -> None:
    result = run(
        page,
        SIDEBAR_PRELUDE
        + """
        answer('kernel.sessions.list', { sessions: [] });
        await settle();
        kernel.socket().close();
        kernel.waits[0].run();
        kernel.socket().open();
        kernel.socket().event('kernel.sessions.changed', 2, session('s1', 1, 'idle'));
        kernel.socket().reply({ sequence: 2, reload: false, run: 'a' });
        await settle();
        const asked = sent();
        answer('kernel.sessions.list', { sessions: [session('s1', 1, 'working')] });
        answer('kernel.harnesses.list', { harnesses: [{ id: 'fake', name: 'Fake' }] });
        answer('kernel.terminals.list', { terminals: [], places: [{ id: 'here', name: 'Here' }] });
        answer('kernel.plainTerminals.list', { terminals: [] });
        answer('kernel.agentKinds.list', { agentKinds: [] });
        await settle();
        const shown = rows();
        kernel.socket().close();
        kernel.waits[1].run();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 2, reload: false, run: 'a' });
        await settle();
        return { asked, shown, afterwards: sent() };
        """,
    )

    assert result["asked"] == [
        "kernel.subscribe",
        "kernel.sessions.list",
        "kernel.harnesses.list",
        "kernel.terminals.list",
        "kernel.plainTerminals.list",
        "kernel.agentKinds.list",
    ]
    assert result["shown"] == ["s1:Working:Fake:Here"]
    assert result["afterwards"] == ["kernel.subscribe"]


def test_a_row_names_the_harness_place_and_state(page: Page) -> None:
    result = run(
        page,
        """
        const names = {
            harnesses: new Map([['fake', 'Fake']]),
            places: new Map([['here', 'Here']]),
        };
        const base = { name: 'n', harness: 'fake', place: 'here' };
        const row = (fields) => sidebar.describe({ ...base, ...fields }, names);
        return [
            row({ state: 'working' }),
            row({ state: 'waiting', waitingFor: 'permission' }),
            row({ state: 'waiting', waitingFor: 'question', harness: 'gone', place: 'away' }),
            row({ state: 'interrupted', reason: 'the agent stopped' }),
            row({ state: 'ended' }),
            row({ state: 'new-state' }),
        ];
        """,
    )

    assert [(r["harness"], r["place"], r["stateLabel"]) for r in result] == [
        ("Fake", "Here", "Working"),
        ("Fake", "Here", "Waiting for permission"),
        ("gone", "away", "Waiting for an answer"),
        ("Fake", "Here", "Interrupted"),
        ("Fake", "Here", "Ended"),
        ("Fake", "Here", "new-state"),
    ]
    assert result[3]["reason"] == "the agent stopped"
    assert [r["ended"] for r in result] == [False, False, False, False, True, False]


def test_a_row_ends_in_a_pill_for_what_it_waits_for_or_works_else_in_its_time(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const row = await import('/session-row.js');
        const now = Date.parse('2026-12-08T12:00:00Z');
        const before = (ms) => new Date(now - ms).toISOString();
        return {
            pills: [
                { state: 'waiting', waitingFor: 'permission' },
                { state: 'waiting', waitingFor: 'question' },
                { state: 'waiting' },
                { state: 'working' },
                { state: 'idle' },
                { state: 'ended' },
            ].map((session) => row.pillOf(session)),
            times: [0, 59e3, 60e3, 59 * 60e3, 3 * 3600e3, 2 * 86400e3, 30 * 86400e3, -5e3]
                .map((ms) => row.ago(before(ms), now)),
            broken: row.ago('not a time', now),
        };
        """,
    )

    assert result["pills"] == [
        {"tone": "waiting", "label": "Approve"},
        {"tone": "waiting", "label": "Answer"},
        {"tone": "waiting", "label": "Waiting"},
        {"tone": "working", "label": "Working"},
        None,
        None,
    ]
    assert result["times"] == ["now", "now", "1m", "59m", "3h", "Sun", "Nov 8", "now"]
    assert result["broken"] == ""


def test_the_chosen_session_is_kept_while_it_is_listed(page: Page) -> None:
    result = run(
        page,
        """
        const list = new sidebar.SessionList();
        list.replace([{ id: 's1', created: '2026-01-01T00:00:00Z' }]);
        return ['s1', 'gone', null].map((id) => sidebar.chosen(id, list));
        """,
    )

    assert result == ["s1", None, None]


def test_the_form_gives_the_params_of_a_new_session_and_offers_reachable_places(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const where = { harness: 'h', place: 'p' };
        return {
            named: sidebar.newSession({ ...where, folder: ' /work ', name: ' Fix it ' }),
            unnamed: sidebar.newSession({ ...where, folder: '/work', name: '  ' }),
            told: sidebar.newSession({
                ...where, folder: '/work', name: '', kind: 'k', message: '  Look at it\\n  ',
            }),
            silent: sidebar.newSession({ ...where, folder: '/work', name: '', message: ' \\n ' }),
            places: sidebar.placeChoices([
                { id: 'here', name: 'Here', reachable: true },
                { id: 'far', name: 'Far', reachable: false, reason: 'no answer' },
                { id: 'gone', name: 'Gone', reachable: false },
            ]),
            errors: [
                sidebar.errorText(new api.RpcError(-32004, 'Refused', { reason: 'it runs' })),
                sidebar.errorText(new api.RpcError(-32602, 'Unknown place', { place: 'x' })),
            ],
        };
        """,
    )

    assert result["named"] == {"harness": "h", "place": "p", "folder": "/work", "name": "Fix it"}
    assert result["unnamed"] == {"harness": "h", "place": "p", "folder": "/work"}
    assert result["told"] == {
        **result["unnamed"],
        "kind": "k",
        "message": "Look at it",
    }
    assert result["silent"] == result["unnamed"]
    assert result["places"] == [
        {"value": "here", "label": "Here", "disabled": False},
        {"value": "far", "label": "Far (no answer)", "disabled": True},
        {"value": "gone", "label": "Gone (unreachable)", "disabled": True},
    ]
    assert result["errors"] == ["Refused: it runs", "Unknown place"]


def test_the_main_area_names_the_chosen_session(page: Page) -> None:
    result = run(
        page,
        """
        const sessions = [
            { id: 's1', name: 'Fix it', namedBy: 'person' },
            { id: 's2', name: 'Login flow', namedBy: 'conversation' },
        ];
        return [[null, ...sessions].map(main.heading), sessions.map(main.headingTitle)];
        """,
    )

    assert result == [
        ["Choose a session", "Fix it", "Login flow"],
        ["Rename", "Named from the conversation\nRename"],
    ]
