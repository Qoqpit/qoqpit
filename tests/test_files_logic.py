"""The logic of the Files panel, run as modules in a browser: the path an agent's answer
names under the session's folder, what is kept per session, the tree from the listings,
the folders read again, every file read for Open a file… and what it finds, a file's kind,
size and language in words, whether the file shown changed, and the panel's width."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.page_modules import modules

SETUP = """
const model = await import('/files-model.js');
const store = () => {
  const items = new Map();
  return { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => items.set(k, String(v)) };
};
const entry = (path, kind, extra) => ({
  name: path.split('/').at(-1), path, kind, size: 3, modified: 7, ignored: false, ...extra,
});
const file = (path, extra = {}) => entry(path, 'file', extra);
const folder = (path) => entry(path, 'folder', { size: null, modified: 1 });
const listing = (path, entries, extra = {}) => ({
  path, entries, truncated: false, error: null, ...extra,
});
"""


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules(browser) as page:
        yield page


def run(page: Page, body: str) -> Any:
    return page.evaluate(f"async () => {{ {SETUP} {body} }}")


def test_a_path_in_an_answer_is_one_under_the_folder_with_its_line_left_off(page: Page) -> None:
    result = run(
        page,
        """
        const root = '/home/me/work';
        return [
          'src/app.py', './src/app.py:12', 'src/app.py:12:4', 'README.md#L3-L9', 'Makefile',
          '/home/me/work/docs/plan.md', '/home/me/work/', '/home/me/workshop/a.py', '/etc/passwd',
          '../up.py', 'src/../a.py', 'npm test', 'https://x.org/a.py', 'feature/login', 'e.g.',
          '1.5', 'dist/app.bundle', 'a.py', '.git/config', '.env', '',
        ].map((text) => model.pathIn(text, root));
        """,
    )
    assert result == [
        "src/app.py",
        "src/app.py",
        "src/app.py",
        "README.md",
        "Makefile",
        "docs/plan.md",
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        "dist/app.bundle",
        "a.py",
        None,
        ".env",
        None,
    ]
    assert run(page, "return model.pathIn('a.py', null);") is None


def test_the_kept_state_is_per_session_and_survives_what_another_writer_left(page: Page) -> None:
    result = run(
        page,
        """
        const storage = store();
        const empty = model.keptOf(storage, 's1');
        model.keep(storage, 's1', {
          open: true, width: 400, file: 'src/a.py', folders: new Set(['src']), raw: true,
        });
        const kept = model.keptOf(storage, 's1');
        const other = model.keptOf(storage, 's2');
        const s3 = { open: 'yes', width: 'wide', file: 4, folders: ['', 'a', 'a', 3] };
        storage.setItem(model.FILES_KEY, JSON.stringify({ s3 }));
        const odd = model.keptOf(storage, 's3');
        storage.setItem(model.FILES_KEY, '{broken');
        return [empty, kept, other, odd, model.keptOf(storage, 's1')];
        """,
    )
    nothing: dict[str, Any] = {
        "open": False,
        "width": None,
        "file": None,
        "folders": [],
        "raw": False,
    }
    assert result == [
        nothing,
        {"open": True, "width": 400, "file": "src/a.py", "folders": ["src"], "raw": True},
        nothing,
        {**nothing, "folders": ["a"]},
        nothing,
    ]


def test_the_tree_lists_unfolded_folders_under_their_rows_with_what_is_not_read(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const listings = new Map([
          ['', listing('', [folder('a'), folder('b'), folder('c'), file('x.txt')])],
          ['a', listing('a', [folder('a/d'), file('a/y.py')], { truncated: true })],
          ['a/d', listing('a/d', [file('a/d/z.md')])],
          ['c', listing('c', [], { error: 'missing' })],
        ]);
        const rows = model.treeRows(listings, new Set(['a', 'a/d', 'b', 'c']));
        return rows.map((row) => [
          row.kind, row.entry?.path ?? row.path, row.depth, row.open ?? row.error ?? null,
        ]);
        """,
    )
    assert result == [
        ["entry", "a", 0, True],
        ["entry", "a/d", 1, True],
        ["entry", "a/d/z.md", 2, False],
        ["entry", "a/y.py", 1, False],
        ["truncated", "a", 1, None],
        ["entry", "b", 0, True],
        ["loading", "b", 1, None],
        ["entry", "c", 0, True],
        ["error", "c", 1, "missing"],
        ["entry", "x.txt", 0, False],
    ]


def test_a_reading_that_failed_leaves_no_reading_under_a_folder_never_read(page: Page) -> None:
    result = run(
        page,
        """
        const read = new Map([['', listing('', [file('a.txt')])]]);
        const kinds = (listings, failed) => model.treeRows(listings, new Set(), failed)
          .map((row) => row.kind);
        const missing = { data: { reason: "the session's folder is not there", missing: '/w' } };
        return [
          kinds(new Map(), true), kinds(new Map(), false), kinds(read, true),
          [missing, { data: { reason: 'the machine is stopped' } }, new Error('x'), null]
            .map(model.folderMissing),
        ];
        """,
    )
    assert result == [[], ["loading"], ["entry"], [True, False, False, False]]


def test_an_empty_folder_says_so_where_it_is_unfolded(page: Page) -> None:
    result = run(
        page,
        """
        const empty = new Map([['', listing('', [])]]);
        const listings = new Map([
          ['', listing('', [folder('a'), folder('b')])],
          ['a', listing('a', [])],
          ['b', listing('b', [], { truncated: true })],
        ]);
        return [empty, listings].map((each) => model.treeRows(each, new Set(['a', 'b']))
          .map((row) => [row.kind, row.entry?.path ?? row.path, row.depth]));
        """,
    )
    assert result == [
        [["empty", "", 0]],
        [["entry", "a", 0], ["empty", "a", 1], ["entry", "b", 0], ["truncated", "b", 1]],
    ]


def test_open_a_file_reads_every_folder_but_the_ignored_and_ranks_names_first(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const tree = {
          '': [folder('src'), folder('build'), file('README.md'), file('login.log')],
          src: [folder('src/auth'), file('src/main.ts')],
          'src/auth': [file('src/auth/login.ts'), file('src/auth/session.ts')],
        };
        tree[''][1].ignored = true;
        tree[''][3].ignored = true;
        const calls = [];
        const list = async (folders) => {
          calls.push(folders);
          return { folders: folders.map((path) => listing(path, tree[path] ?? [])) };
        };
        const all = await model.allFiles(list);
        const wide = { '': Array.from({ length: 600 }, (_, index) => folder(`f${index}`)) };
        let wideCalls = 0;
        const partial = await model.allFiles(async (folders) => {
          wideCalls += 1;
          const entries = (path) => wide[path] ?? [file(`${path}/x.py`)];
          return { folders: folders.map((path) => listing(path, entries(path))) };
        });
        const files = [
          'src/auth/login.ts', 'tests/auth/test_login.py', 'docs/login/plan.md', 'logo.png',
        ];
        return {
          all, calls, partial: [partial.partial, partial.files.length, wideCalls],
          found: [model.foundFiles(files, 'log'), model.foundFiles(files, 'auth login'),
            model.foundFiles(files, 'LOGIN plan'), model.foundFiles(files, '  ')],
        };
        """,
    )
    assert result["all"] == {
        "files": ["README.md", "src/main.ts", "src/auth/login.ts", "src/auth/session.ts"],
        "partial": False,
    }
    assert result["calls"] == [[""], ["src"], ["src/auth"]]
    assert result["partial"] == [True, 448, 8]
    assert result["found"] == [
        ["logo.png", "src/auth/login.ts", "tests/auth/test_login.py", "docs/login/plan.md"],
        ["src/auth/login.ts", "tests/auth/test_login.py"],
        ["docs/login/plan.md"],
        [],
    ]


def test_the_folders_read_again_are_those_shown_and_the_open_files_and_gone_ones_fold(
    page: Page,
) -> None:
    result = run(
        page,
        """
        const unfolded = new Set(['a/b', 'a', 'z/q', 'c']);
        const polled = model.polledFolders(unfolded, 'k/l/m.txt');
        const eighty = new Set(Array.from({ length: 80 }, (_, i) => `f${i}`));
        const many = model.polledFolders(eighty, null).length;
        const missing = new Map([['a', listing('a', [], { error: 'missing' })]]);
        const gone = model.withoutGone(unfolded, missing);
        return [
          polled, many, [...gone], [...model.folded(unfolded, 'a')],
          model.ancestorsOf('a/b/c.txt'), model.parentOf('c.txt'),
        ];
        """,
    )
    assert result == [
        ["", "a", "c", "a/b", "k/l"],
        64,
        ["z/q", "c"],
        ["z/q", "c"],
        ["", "a", "a/b"],
        "",
    ]


def test_a_file_is_described_by_its_kind_size_and_language(page: Page) -> None:
    result = run(
        page,
        """
        const read = (path, kind, extra = {}) => ({
          path, kind, mime: 'text/plain', size: 10, modified: 1, large: false, data: 'eA==',
          ...extra,
        });
        const encoded = btoa(String.fromCharCode(...new TextEncoder().encode('zażółć')));
        return {
          sizes: [0, 1, 1023, 1024, 5000, 1536 * 1024, 30 * 1024 ** 3].map(model.sizeText),
          kinds: [
            read('a.py', 'text'), read('notes.md', 'text'), read('a.txt', 'text'),
            read('Dockerfile', 'text'), read('p.png', 'image', { mime: 'image/png' }),
            read('d.svg', 'image', { mime: 'image/svg+xml' }),
            read('x.pdf', 'pdf', { mime: 'application/pdf' }),
            read('b.bin', 'binary', { data: null }),
          ].map(model.kindLabel),
          notices: [
            read('a.py', 'text'),
            read('b.bin', 'binary', { data: null, size: 30 }),
            read('big.log', 'text', { data: null, large: true, size: 2 * 1024 * 1024 }),
          ].map(model.noticeOf),
          languages: [
            'a.tsx', 'x/Makefile', 'b.YAML', 'c.toml', 'page.html', 'notes', '.bashrc', 'd.unknown',
          ].map(model.languageOf),
          lines: ['', 'one', 'one\\n', 'one\\ntwo', 'a\\n\\n'].map(model.lineCount),
          text: model.decodeText(encoded),
          markdown: ['a.md', 'A.MARKDOWN', 'a.mdx'].map(model.isMarkdown),
        };
        """,
    )
    assert result["sizes"] == [
        "0 bytes",
        "1 byte",
        "1023 bytes",
        "1.0 KB",
        "4.9 KB",
        "1.5 MB",
        "30 GB",
    ]
    assert result["kinds"] == [
        "Python file",
        "Markdown",
        "Text file",
        "Dockerfile",
        "PNG image",
        "SVG image",
        "PDF document",
        "Binary file",
    ]
    assert result["notices"] == [
        None,
        {"title": "Not shown: this is not a text file", "about": "Binary file · 30 bytes"},
        {"title": "Not shown: this file is too large", "about": "Text file · 2.0 MB"},
    ]
    assert result["languages"] == [
        "typescript",
        "makefile",
        "yaml",
        "ini",
        "xml",
        None,
        None,
        None,
    ]
    assert result["lines"] == [1, 1, 1, 2, 2]
    assert result["text"] == "zażółć"
    assert result["markdown"] == [True, True, False]


def test_the_file_shown_changed_when_its_folder_lists_it_otherwise(page: Page) -> None:
    result = run(
        page,
        """
        const shown = { path: 'a/x.py', size: 3, modified: 7 };
        return [
          model.changedSince(shown, listing('a', [file('a/x.py')])),
          model.changedSince(shown, listing('a', [file('a/x.py', { size: 4 })])),
          model.changedSince(shown, listing('a', [file('a/x.py', { modified: 8 })])),
          model.changedSince(shown, listing('a', [])),
          model.changedSince(shown, listing('a', [], { truncated: true })),
          model.changedSince(shown, listing('a', [], { error: 'missing' })),
          model.changedSince(shown, undefined),
          model.changedSince(null, listing('a', [])),
        ];
        """,
    )
    assert result == [False, True, True, True, False, True, False, False]


def test_the_width_stays_within_the_room_beside_it(page: Page) -> None:
    result = run(
        page,
        """
        const sizes = [[100, 1000], [500, 1000], [900, 1000], [400, 500]];
        return sizes.map(([width, room]) => model.widthWithin(width, room));
        """,
    )
    assert result == [260, 500, 680, 260]
