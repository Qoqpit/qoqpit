"""The logic of notes in the page, run as modules in a browser: what changed marked, the
frame's document, the versions seen, and the note view on a fake kernel, where a late
reading of one session's note never reaches another's."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

SETUP = """
const doc = await import('/note-document.js');
const model = await import('/note-model.js');
const { NotesView } = await import('/notes.js');
const { MainArea } = await import('/main-area.js');
const { fakeKernel, settle } = await import('/support.js');
const memory = () => {
  const stored = new Map();
  return {
    getItem: (key) => stored.get(key) ?? null,
    setItem: (key, value) => stored.set(key, value),
    removeItem: (key) => stored.delete(key),
  };
};
const parsed = (html) => new DOMParser().parseFromString(html, 'text/html');
async function notesView(notes) {
  const layout = parsed(await (await fetch('/index.html')).text());
  document.body.replaceChildren(...layout.body.children);
  const kernel = fakeKernel(model.NOTE_TOPICS);
  const storage = memory();
  const shown = { chat: [], terminal: [] };
  const chat = { show: (session) => shown.chat.push(session?.id ?? null) };
  const terminal = { show: (session) => shown.terminal.push(session?.id ?? null) };
  const main = new MainArea({ root: document.body, storage, chat, terminal });
  const sessions = {
    get: (id) => ({ id, name: id.toUpperCase(), harness: 'fake' }),
    all: () => [],
    names: () => ({ harnesses: new Map([['fake', 'Fake']]) }),
  };
  const root = document.body;
  const voice = {
    reader: { key: null, onChange: () => {} },
    store: { onChange: () => {} },
    speaker: { available: false, voices: () => [] },
    offers: () => ({ read: false, listen: false }),
    talk: { on: false },
  };
  const view = new NotesView({ kernel: kernel.client, main, root, storage, sessions, voice });
  kernel.client.start();
  kernel.socket().open();
  kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
  await settle();
  const list = kernel.socket().sent.at(-1);
  kernel.socket().reply({ notes }, list.id);
  await settle();
  const reads = () => kernel.socket().sent.filter(
    (request) => request.method === 'kernel.notes.get');
  const frame = () => document.querySelector('#note iframe').srcdoc;
  const tabs = () => [...document.querySelectorAll('#notes .note-tab')].map(
    (tab) => tab.textContent + (tab.getAttribute('aria-current') ? '*' : ''));
  return { kernel, storage, main, view, reads, frame, tabs, shown };
}
const info = (id, holders, version = 1, more = {}) => ({
  id, title: `Note ${id}`, holders, writer: holders[0] ?? null, version,
  created: `2026-12-04T10:00:0${id.length}Z`, updated: `2026-12-04T11:00:0${version}Z`, ...more,
});
const full = (note, content) => ({ ...note, content });
"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    return page.evaluate(f"async () => {{ {SETUP}\n{body} }}")


def test_what_changed_is_marked_by_block_and_by_word(page: Page) -> None:
    result = run(
        page,
        """
        const head = '<h1>Plan</h1><p>Read the code.</p>';
        const before = `${head}<p>Fix the redirect now.</p><p>Gone soon.</p><ul><li>Keep</li></ul>`;
        const list = '<ul><li>Keep</li><li>New item</li></ul>';
        const after = `${head}<p>Fix the login redirect.</p>${list}`;
        const tokens = { '--surface': '#000' };
        const options = { previous: before, theme: 'dark', tokens };
        const { html, marked } = doc.noteDocument(after, options);
        const shown = parsed(html);
        const texts = (selector) => [...shown.querySelectorAll(selector)]
          .map((node) => node.textContent);
        const same = doc.noteDocument(after, { previous: after });
        const first = doc.noteDocument(
          '<p>a <a href="https://e.com">out</a> <a href="#x">in</a></p>');
        const links = [...parsed(first.html).querySelectorAll('a')].map((a) => [a.target, a.rel]);
        return {
          marked,
          changed: texts('.q-changed'),
          inserted: texts('ins.q-ins'),
          deleted: texts('del.q-del'),
          added: texts('.q-added'),
          removed: texts('.q-removed'),
          plain: texts('p:not([class])'),
          theme: shown.documentElement.dataset.theme,
          policy: shown.head.firstElementChild.getAttribute('content'),
          root: shown.head.children[1].textContent.slice(0, 50),
          styles: shown.head.querySelectorAll('style').length,
          same: [same.marked, parsed(same.html).querySelectorAll('style').length],
          links,
          firstMarked: first.marked,
        };
        """,
    )

    assert result["marked"] == 3
    assert result["changed"] == ["Fix the redirect now. login redirect."]
    assert result["inserted"] == ["login redirect."]
    assert result["deleted"] == ["redirect now. "]
    assert result["added"] == ["New item"]
    assert result["removed"] == ["Gone soon."]
    assert result["plain"] == ["Read the code."]
    assert result["theme"] == "dark"
    assert result["policy"] == "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    assert result["root"].startswith(":root{--surface:#000;--note-scheme:dark}")
    assert result["styles"] == 2
    assert result["same"] == [0, 1]
    assert result["links"] == [["_blank", "noopener noreferrer"], ["", ""]]
    assert result["firstMarked"] == 0


def test_changes_between_paragraphs_inside_a_cell_are_kept_separate(page: Page) -> None:
    result = run(
        page,
        """
        const table = (first, second) =>
          `<table><tr><td><p>${first}</p><p>${second}</p></td><td>Keep</td></tr></table>`;
        const { html } = doc.noteDocument(table('AB', 'C'), { previous: table('A', 'BC') });
        const shown = parsed(html);
        const texts = (selector) => [...shown.querySelectorAll(selector)]
          .map((node) => node.textContent);
        return {
          inserted: texts('td:first-child p > ins.q-ins'),
          deleted: texts('td:first-child p > del.q-del'),
          other: texts('td:last-child'),
          markedOther: texts('td:last-child.q-changed, td:last-child .q-changed'),
        };
        """,
    )
    assert result == {
        "inserted": ["AB", "C"],
        "deleted": ["A ", "BC "],
        "other": ["Keep"],
        "markedOther": [],
    }


def test_each_nested_table_compares_its_own_cells(page: Page) -> None:
    result = run(
        page,
        """
        const table = (first, second) =>
          `<table><tr><td>${first}</td><td>${second}</td></tr></table>`;
        const nested = (first, second) => table('Summary', `Totals ${table(first, second)}`);
        const { html } = doc.noteDocument(nested('12', '3'), { previous: nested('1', '23') });
        const shown = parsed(html);
        const text = (selector) => [...shown.querySelectorAll(selector)]
          .map((node) => node.textContent.trim());
        return {
          inserted: text('table table td > ins.q-ins'),
          deleted: text('table table td > del.q-del'),
          changed: text('td.q-changed'),
        };
        """,
    )
    assert result == {"inserted": ["12", "3"], "deleted": ["1", "23"], "changed": ["1 12", "23 3"]}


def test_blocks_that_only_moved_words_or_vanished_are_marked_and_huge_ones_are_not(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const emptied = parsed('<p></p>');
        const counts = [
          doc.markChanges(parsed('<p>x</p>'), parsed('<p>a</p><p>b</p>')),
          doc.markChanges(emptied, parsed('<p>gone</p>')),
          doc.markChanges(parsed('<p>one <b>two</b> three</p>'), parsed('<p>one three</p>')),
        ];
        const many = Array.from({ length: 2100 }, (_, n) => `<p>${n}</p>`).join('');
        const huge = doc.markChanges(parsed(many), parsed(many.replace('<p>5</p>', '<p>6</p>')));
        const block = parsed('<p></p>').body.firstChild;
        block.append(' ');
        const blank = doc.markWords(block, 'was');
        const long = parsed(`<p>${'x '.repeat(2100)}</p>`).body.firstChild;
        const wide = doc.markWords(long, 'y '.repeat(2100));
        return {
          counts, huge, blank, wide,
          emptied: emptied.body.innerHTML,
          common: doc.common([1, 2, 3], [2, 3, 4]),
        };
        """,
    )

    assert result["counts"] == [2, 1, 1]
    assert result["huge"] == 0
    assert result["blank"] is True
    assert result["wide"] is True
    assert result["emptied"] == '<p class="q-changed"><del class="q-del">gone </del></p>'
    assert result["common"] == [[1, 0], [2, 1]]


def test_the_versions_seen_and_the_note_open_are_kept_per_note_and_session(page: Page) -> None:
    result = run(
        page,
        """
        const storage = memory();
        const before = model.unseen({ id: 'a', version: 1 }, model.readSeen(storage));
        model.keepSeen(storage, 'a', 3);
        model.keepSeen(storage, 'a', 2);
        model.keepSeen(storage, 'b', 1);
        const seen = model.readSeen(storage);
        model.forgetSeen(storage, 'b');
        storage.setItem('qoqpit.notesOpen', '[1]');
        const broken = model.readOpen(storage);
        storage.setItem('qoqpit.notesOpen', '{');
        const unreadable = model.readOpen(storage);
        model.keepOpen(storage, 's1', 'b');
        const listed = [info('b', ['s1'], 1), info('aa', ['s1', 's2'], 4), info('c', ['s2'])];
        const notes = new Map(listed.map((note) => [note.id, note]));
        const of = (version, id = 'a') => ({ id, version });
        const ones = model.heldBy(notes, { id: 's1' });
        const held = model.heldBy(notes, { id: 's1' }).map((note) => note.id);
        return {
          before, seen, after: model.readSeen(storage), broken, unreadable,
          open: model.readOpen(storage),
          unseen: [model.unseen(of(3), seen), model.unseen(of(4), seen)],
          base: [of(4), of(3), of(2, 'z')].map((note) => model.markBase(note, seen)),
          held, none: model.heldBy(notes, null),
          chosen: [model.openNote(ones, 'b').id, model.openNote(ones, 'gone').id,
            model.openNote([], null)],
          opens: [
            model.opensItself({ change: 'created', note: { writer: 's1' } }, { id: 's1' }),
            model.opensItself({ change: 'written', note: { writer: 's1' } }, { id: 's1' }),
            model.opensItself({ change: 'created', note: { writer: 's2' } }, { id: 's1' }),
            model.opensItself({ change: 'created', note: { writer: 's1' } }, null),
          ],
        };
        """,
    )

    assert result["before"] is True
    assert result["seen"] == {"a": 3, "b": 1}
    assert result["after"] == {"a": 3}
    assert result["broken"] == result["unreadable"] == {}
    assert result["open"] == {"s1": "b"}
    assert result["unseen"] == [False, True]
    assert result["base"] == [3, None, None]
    assert result["held"] == ["b", "aa"]
    assert result["none"] == []
    assert result["chosen"] == ["b", "aa", None]
    assert result["opens"] == [True, False, False, False]


def test_a_late_reading_of_one_sessions_note_never_reaches_another_session(page: Page) -> None:
    result = run(
        page,
        """
        const a = info('a', ['s1']);
        const b = info('b', ['s2']);
        const { kernel, storage, main, view, reads, frame, tabs } = await notesView([a, b]);
        storage.setItem('qoqpit.views', JSON.stringify({ s1: 'note', s2: 'note' }));
        const s1 = { id: 's1', name: 'One' };
        const s2 = { id: 's2', name: 'Two' };
        main.show(s1);
        view.show(s1);
        const readA = reads().at(-1);
        main.show(s2);
        view.show(s2);
        const blank = frame();
        const readB = reads().at(-1);
        kernel.socket().reply(full(b, '<p>Note of two</p>'), readB.id);
        await settle();
        kernel.socket().reply(full(a, '<p>Note of one</p>'), readA.id);
        await settle();
        return {
          blank,
          asked: [readA.params, readB.params],
          frame: frame().includes('Note of two') && !frame().includes('Note of one'),
          seen: model.readSeen(storage),
          title: document.querySelector('.note-title').textContent,
          about: document.querySelector('.note-about').title.split(' · ').slice(0, 2),
          tabs: tabs(),
          view: main.current.id,
        };
        """,
    )

    assert result["blank"] == ""
    assert result["asked"] == [{"id": "a"}, {"id": "b"}]
    assert result["frame"] is True
    assert result["seen"] == {"b": 1}
    assert result["title"] == "Note b"
    assert result["about"] == ["Version 1", "written by S2"]
    assert result["tabs"] == ["Note b*"]
    assert result["view"] == "note"


def test_a_note_shared_by_two_sessions_stays_shown_and_a_write_is_read_with_its_base(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const shared = info('shared', ['s1', 's2']);
        const { kernel, storage, main, view, reads, frame, tabs } = await notesView([shared]);
        const s1 = { id: 's1', name: 'One' };
        const s2 = { id: 's2', name: 'Two' };
        main.show(s1);
        view.show(s1);
        const chosenBefore = main.current.id;
        view.open('shared');
        kernel.socket().reply(full(shared, '<p>First</p>'), reads().at(-1).id);
        await settle();
        const count = reads().length;
        main.choose('chat');
        storage.setItem('qoqpit.views', JSON.stringify({ s1: 'note', s2: 'note' }));
        main.show(s2);
        view.show(s2);
        const again = reads().length - count;
        const written = info('shared', ['s1', 's2'], 2);
        const change = (sequence, note, kind, session = null) => kernel.socket().event(
          'kernel.notes.changed', sequence, { note, change: kind, session });
        change(2, written, 'written');
        change(3, written, 'written');
        const asked = reads().slice(-2).map((request) => request.params);
        const both = reads().length - count;
        kernel.socket().reply(full(shared, '<p>First</p>'), reads().at(-1).id);
        kernel.socket().reply(full(written, '<p>First and second</p>'), reads().at(-2).id);
        await settle();
        const marked = frame().includes('class="q-ins"');
        view.redraw();
        const stillMarked = frame().includes('class="q-ins"');
        change(4, info('shared', ['s1']), 'detached', 's2');
        const canAttach = !document.querySelector('#notes').hidden;
        const afterDetach = { tabs: tabs(), view: main.current.id, canAttach };
        kernel.socket().event('kernel.notes.removed', 5, { id: 'shared' });
        return {
          chosenBefore, again, asked, both, marked, stillMarked, afterDetach,
          seen: model.readSeen(storage),
          view: main.current.id,
        };
        """,
    )

    assert result["chosenBefore"] == "chat"
    assert result["again"] == 0
    assert result["asked"] == [{"id": "shared"}, {"id": "shared", "version": 1}]
    assert result["both"] == 2
    assert result["marked"] is True
    assert result["stillMarked"] is True
    assert result["afterDetach"] == {"tabs": [], "view": "chat", "canAttach": True}
    assert result["seen"] == {}
    assert result["view"] == "chat"


def test_a_note_that_cannot_be_read_says_why_and_a_new_note_of_the_session_opens(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const { kernel, storage, main, view, reads, frame, tabs } = await notesView([]);
        const s1 = { id: 's1', name: 'One' };
        main.show(s1);
        view.show(s1);
        const before = main.current.id;
        const made = info('made', ['s1']);
        const change = (sequence, note) => kernel.socket().event(
          'kernel.notes.changed', sequence, { note, change: 'created', session: null });
        change(2, made);
        const opened = main.current.id;
        const refusal = { code: -32004, message: 'Refused', data: { reason: 'it went away' } };
        kernel.socket().fail(refusal, reads().at(-1).id);
        await settle();
        const failure = document.querySelector('#note .placeholder');
        const other = info('other', ['s2']);
        change(3, other);
        const frameHidden = document.querySelector('#note iframe').hidden;
        view.show(null);
        view.open('made');
        return {
          before, opened, tabs: tabs(),
          failure: [failure.hidden, failure.textContent, frameHidden],
          view: main.current.id,
          frame: frame(),
        };
        """,
    )

    assert result["before"] == "chat"
    assert result["opened"] == "note"
    assert result["failure"] == [False, "The note could not be read: Refused: it went away", True]
    assert result["tabs"] == []
    assert result["view"] == "note"
    assert result["frame"] == ""
