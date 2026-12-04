"""The settings page's logic, run as modules in a browser: the control drawn from each
description, the pages, the store kept by the kernel's events, and the appearance."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.test_page_logic import ORIGIN, answer


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = browser.new_context()
    context.route(f"{ORIGIN}/**", answer)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{ORIGIN}/")
    yield page
    context.close()
    assert errors == []


def run(page: Page, body: str) -> Any:
    return page.evaluate(
        f"""async () => {{
            const api = await import('/api.js');
            const store = await import('/settings-store.js');
            const appearance = await import('/appearance.js');
            const {{ fakeKernel, settle }} = await import('/support.js');
            const memory = () => {{
                const stored = new Map();
                return {{
                    stored,
                    getItem: (key) => stored.get(key) ?? null,
                    setItem: (key, value) => stored.set(key, value),
                }};
            }};
            const change = (key, device, value) => ({{ key, device, value, isSet: true }});
            const described = (fields) => ({{
                key: 'example.it', owner: 'example', type: 'string', label: 'It',
                description: '', scope: 'shared', secret: false, choices: null,
                choiceLabels: null, minimum: null, maximum: null, order: 0, listed: true,
                default: '', value: '', isSet: false, ...fields,
            }});
            {body}
        }}"""
    )


def test_each_type_of_setting_gets_its_control_from_its_description(page: Page) -> None:
    result = run(
        page,
        """
        return [
            described({ type: 'boolean', value: true }),
            described({
                type: 'string', choices: ['a', 'b'], choiceLabels: ['A', 'B'], value: 'b',
            }),
            described({ type: 'integer', choices: [12, 14], value: 14 }),
            described({ type: 'integer', minimum: 0, maximum: 10, value: 3 }),
            described({ type: 'number', minimum: 0.5, value: 0.75 }),
            described({ type: 'string', value: 'Hello' }),
            described({ secret: true, value: null, isSet: true }),
        ].map(store.control);
        """,
    )

    assert result == [
        {"kind": "switch", "checked": True},
        {
            "kind": "choice",
            "options": [{"index": "0", "label": "A"}, {"index": "1", "label": "B"}],
            "chosen": "1",
        },
        {
            "kind": "choice",
            "options": [{"index": "0", "label": "12"}, {"index": "1", "label": "14"}],
            "chosen": "1",
        },
        {"kind": "number", "min": 0, "max": 10, "step": "1", "value": "3"},
        {"kind": "number", "min": 0.5, "max": None, "step": "any", "value": "0.75"},
        {"kind": "text", "value": "Hello"},
        {"kind": "secret", "isSet": True},
    ]


def test_a_control_gives_the_value_to_store_as_held_so_the_kernel_judges_it(page: Page) -> None:
    result = run(
        page,
        """
        const choice = described({ type: 'integer', choices: [12, 14], value: 12 });
        const number = described({ type: 'integer', value: 3 });
        return [
            store.entered(choice, '1'),
            store.entered(described({ type: 'boolean', value: false }), true),
            store.entered(number, '12'),
            store.entered(number, '1.5'),
            store.entered(number, ' '),
            store.entered(described({}), ' as typed '),
            store.scopeNote(described({ scope: 'device' })),
            store.scopeNote(described({})),
        ];
        """,
    )

    assert result == [14, True, 12, 1.5, None, " as typed ", "This device only", None]


def test_the_kernel_page_comes_first_then_each_plugin_by_its_name(page: Page) -> None:
    result = run(
        page,
        """
        const settings = [
            described({ key: 'notes.b', owner: 'notes', order: 2 }),
            described({ key: 'kernel.prices', owner: 'kernel', order: 10 }),
            described({ key: 'voice.enabled', owner: 'voice', listed: false }),
            described({ key: 'notes.a', owner: 'notes', order: 2 }),
            described({ key: 'notes.first', owner: 'notes', order: 1 }),
            described({ key: 'kernel.theme', owner: 'kernel', order: 1 }),
            described({ key: 'gone.x', owner: 'gone' }),
        ];
        const plugins = [{ id: 'voice', name: 'Voice' }, { id: 'notes', name: 'Notes' }];
        return store.settingPages(settings, plugins)
            .map((page) => [page.id, page.label, page.settings.map((s) => s.key)]);
        """,
    )

    assert result == [
        ["kernel", "General", ["kernel.theme", "kernel.prices"]],
        ["notes", "Notes", ["notes.first", "notes.b", "notes.a"]],
        ["gone", "gone", ["gone.x"]],
    ]


def test_the_store_reads_everything_then_follows_the_events_of_its_device(page: Page) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel(store.SETTINGS_TOPICS, 'here');
        const kept = new store.SettingStore({ kernel: kernel.client, device: 'here' });
        const told = [];
        kept.onChange((key) => told.push(key));
        kernel.client.start();
        kernel.socket().open();
        kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
        await settle();
        const [list, plugins] = kernel.socket().sent.slice(1);
        kernel.socket().reply({ settings: [
            described({ key: 'kernel.theme', owner: 'kernel', value: 'system' }),
            described({
                key: 'kernel.textSize', owner: 'kernel', scope: 'device', type: 'integer',
                value: 14,
            }),
        ] }, list.id);
        kernel.socket().reply({ plugins: [] }, plugins.id);
        await settle();
        const changed = 'kernel.settings.changed';
        kernel.socket().event(changed, 2, change('kernel.theme', null, 'dark'));
        kernel.socket().event(changed, 3, change('kernel.textSize', 'there', 20));
        kernel.socket().event(changed, 4, change('unknown.key', null, 1));
        kernel.socket().event('kernel.plugins.changed', 5, { id: 'voice' });
        const again = kernel.socket().sent.slice(3).map((request) => request.method);
        return {
            subscribe: kernel.socket().sent[0].params,
            list: list.params,
            told,
            theme: kept.get('kernel.theme'),
            size: kept.get('kernel.textSize').value,
            again,
        };
        """,
    )

    assert result["subscribe"]["device"] == "here"
    assert result["list"] == {"device": "here"}
    assert result["told"] == [None, None, "kernel.theme"]
    assert (result["theme"]["value"], result["theme"]["isSet"]) == ("dark", True)
    assert result["size"] == 14
    assert result["again"] == ["kernel.settings.list", "kernel.plugins.list"]


def test_writes_and_resets_name_this_device(page: Page) -> None:
    result = run(
        page,
        """
        const kernel = fakeKernel(store.SETTINGS_TOPICS);
        const kept = new store.SettingStore({ kernel: kernel.client, device: 'here' });
        kernel.client.start();
        kernel.socket().open();
        kept.write('kernel.textSize', 18);
        kept.reset('kernel.theme');
        return kernel.socket().sent.slice(1).map(({ method, params }) => [method, params]);
        """,
    )

    assert result == [
        ["kernel.settings.set", {"key": "kernel.textSize", "value": 18, "device": "here"}],
        ["kernel.settings.reset", {"key": "kernel.theme", "device": "here"}],
    ]


def test_the_appearance_is_kept_in_the_browser_and_applied_only_when_it_moved(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const values = new Map([
            ['kernel.theme', { value: 'dark' }], ['kernel.textSize', { value: 18 }],
        ]);
        const kept = { get: (key) => values.get(key) ?? null };
        const storage = memory();
        const applied = [];
        const apply = (moved) => applied.push(moved);
        const every = ['kernel.theme', 'kernel.textSize'];
        appearance.keepAppearance(kept, storage, every, apply);
        appearance.keepAppearance(kept, storage, ['kernel.theme'], apply);
        appearance.keepAppearance(kept, storage, ['example.other'], apply);
        values.set('kernel.textSize', { value: 13 });
        appearance.keepAppearance(kept, storage, ['kernel.textSize'], apply);
        return { applied, stored: Object.fromEntries(storage.stored) };
        """,
    )

    assert result == {
        "applied": [{"theme": "dark", "textSize": "18"}, {"textSize": "13"}],
        "stored": {"qoqpit.themeSetting": "dark", "qoqpit.textSize": "13"},
    }


def test_a_theme_chosen_before_the_kernel_kept_it_is_given_once_while_none_is_chosen(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const storage = memory();
        storage.removeItem = (key) => storage.stored.delete(key);
        const earlier = (value, theme) => {
            if (value === null) storage.removeItem('qoqpit.theme');
            else storage.setItem('qoqpit.theme', value);
            return [appearance.earlierTheme(storage, theme), storage.getItem('qoqpit.theme')];
        };
        return [
            earlier('dark', { isSet: false }),
            earlier('dark', { isSet: true }),
            earlier('system', { isSet: false }),
            earlier(null, { isSet: false }),
        ];
        """,
    )

    assert result == [["dark", "dark"], [None, None], [None, None], [None, None]]


def test_the_page_storage_falls_back_to_the_page_when_the_browser_refuses(page: Page) -> None:
    result = run(
        page,
        """
        const refused = () => { throw new DOMException('denied', 'SecurityError'); };
        const off = api.pageStorage(refused);
        off.setItem('qoqpit.textSize', 18);
        const failing = api.pageStorage(() => ({ getItem: refused, setItem: refused,
            removeItem: refused }));
        failing.setItem('a', 'kept');
        const shared = memory();
        shared.removeItem = (key) => shared.stored.delete(key);
        shared.setItem('b', 'from before');
        const working = api.pageStorage(() => shared);
        working.setItem('c', 'written');
        working.removeItem('b');
        return [
            off.getItem('qoqpit.textSize'), off.getItem('missing'), failing.getItem('a'),
            working.getItem('b'), shared.getItem('c'), api.deviceId(off) === api.deviceId(off),
        ];
        """,
    )

    assert result == ["18", None, "kept", None, "written", True]


def test_a_value_whose_write_failed_is_kept_for_the_page_until_one_is_saved(page: Page) -> None:
    result = run(
        page,
        """
        const shared = memory();
        shared.removeItem = (key) => shared.stored.delete(key);
        const refuse = () => { throw new DOMException('full', 'QuotaExceededError'); };
        const full = { ...shared, setItem: refuse, removeItem: refuse };
        let browser = full;
        const tab = api.pageStorage(() => ({
            getItem: (key) => browser.getItem(key),
            setItem: (key, value) => browser.setItem(key, value),
            removeItem: (key) => browser.removeItem(key),
        }));
        shared.setItem('a', 'from another tab');
        const read = [];
        tab.setItem('a', 'unsaved');
        read.push(tab.getItem('a'));
        tab.removeItem('a');
        read.push(tab.getItem('a'));
        browser = shared;
        tab.setItem('a', 'saved');
        shared.setItem('a', 'newer from another tab');
        read.push(tab.getItem('a'));
        return read;
        """,
    )

    assert result == ["unsaved", None, "newer from another tab"]


def test_tabs_see_each_others_writes_and_removals(page: Page) -> None:
    other = page.context.new_page()
    other.goto(f"{ORIGIN}/")
    load = "async () => { window.kept = (await import('/api.js')).pageStorage(); }"
    page.evaluate(load)
    other.evaluate(load)

    page.evaluate("kept.setItem('qoqpit.drafts', 'first')")
    other.evaluate("kept.setItem('qoqpit.drafts', 'second')")
    after_write = page.evaluate("kept.getItem('qoqpit.drafts')")
    other.evaluate("kept.removeItem('qoqpit.drafts')")
    after_removal = page.evaluate("kept.getItem('qoqpit.drafts')")
    other.close()

    assert (after_write, after_removal) == ("second", None)


def test_a_device_id_is_made_once_and_fits_the_kernel(page: Page) -> None:
    result = run(
        page,
        """
        const storage = memory();
        const first = api.deviceId(storage);
        return { first, again: api.deviceId(storage), other: api.deviceId(memory()) };
        """,
    )

    assert result["first"] == result["again"] != result["other"]
    assert len(result["first"]) == 24
    assert all(character in "0123456789abcdef" for character in result["first"])
