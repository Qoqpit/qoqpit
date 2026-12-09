// The logic of the Files panel (files.js), which knows nothing of the page: what is kept
// of it per session in this browser, the tree drawn from the folders' listings
// (`kernel.sessions.files.list`), the folders read again while it is shown, a file's kind,
// size and language in words, whether the file shown changed, and the path a piece of an
// agent's answer names under the session's folder.

export const FILES_KEY = 'qoqpit.files';
// How often the folders unfolded and the file shown are looked at again, in milliseconds.
export const POLL = 3000;
// The most folders read at once, as the kernel takes them.
export const FOLDER_LIMIT = 64;
// The largest text given colours; a larger one is shown plain, with its line numbers.
export const COLOUR_LIMIT = 256 * 1024;
export const MIN_WIDTH = 260;
// What the panel leaves beside itself for the chat or the terminal.
export const ROOM_BESIDE = 320;
const PATH_LIMIT = 400;

const EMPTY = Object.freeze({ open: false, width: null, file: null, folders: [], raw: false });

// The state kept for each session in this browser, by the session's id.
export function readKept(storage) {
  try {
    const kept = JSON.parse(storage.getItem(FILES_KEY) ?? '{}');
    return kept !== null && typeof kept === 'object' && !Array.isArray(kept) ? kept : {};
  } catch {
    return {};
  }
}

// What is kept of the panel of the session `id`: whether it is open, its width, the file
// open in it, the folders unfolded and whether Markdown is shown raw.
export function keptOf(storage, id) {
  const kept = readKept(storage)[id];
  if (kept === null || typeof kept !== 'object') return { ...EMPTY, folders: [] };
  const folders = Array.isArray(kept.folders) ? kept.folders.filter((each) => typeof each === 'string' && each !== '') : [];
  return {
    open: kept.open === true,
    width: Number.isFinite(kept.width) ? kept.width : null,
    file: typeof kept.file === 'string' && kept.file !== '' ? kept.file : null,
    folders: [...new Set(folders)],
    raw: kept.raw === true,
  };
}

export function keep(storage, id, state) {
  const { open, width, file, folders, raw } = state;
  storage.setItem(FILES_KEY, JSON.stringify({ ...readKept(storage), [id]: { open, width, file, folders: [...folders], raw } }));
}

// The folder the session works in, as the kernel reads its files: its worktree while it
// has one, else its folder.
export function rootOf(session) {
  const tree = session?.worktree;
  return tree && !tree.removed ? tree.path : session?.folder ?? null;
}

export function nameOf(path) {
  return path.split('/').at(-1);
}

// The folder holding `path`, "" for the session's folder itself.
export function parentOf(path) {
  const at = path.lastIndexOf('/');
  return at < 0 ? '' : path.slice(0, at);
}

// The folders above `path`, the session's folder first.
export function ancestorsOf(path) {
  const parts = path.split('/').slice(0, -1);
  return ['', ...parts.map((_, index) => parts.slice(0, index + 1).join('/'))];
}

// Whether `path` is `folder` or lies under it.
export function within(path, folder) {
  return folder === '' || path === folder || path.startsWith(`${folder}/`);
}

// The folders read again while the panel is shown: the session's folder, the unfolded
// ones whose folders above are unfolded too, and the one holding the open file, at most
// as many as the kernel takes.
export function polledFolders(unfolded, file) {
  const shown = [...unfolded].filter((folder) => ancestorsOf(folder).every((each) => each === '' || unfolded.has(each)));
  shown.sort((a, b) => a.split('/').length - b.split('/').length || a.localeCompare(b));
  const folders = ['', ...shown, ...(file === null ? [] : [parentOf(file)])];
  return [...new Set(folders)].slice(0, FOLDER_LIMIT);
}

// The rows of the tree, in order: { kind: 'entry', entry, depth, open } for an entry,
// { kind: 'loading' | 'truncated' | 'error' | 'empty', path, depth, error } under a folder
// not yet read, listed in part, not read or with nothing in it. `listings` are the
// kernel's by folder. After a reading that `failed` as a whole, a session's folder never read
// has no rows, so that no Reading… stays under the failure.
export function treeRows(listings, unfolded, failed = false) {
  if (failed && !listings.has('')) return [];
  const rows = [];
  const add = (folder, depth) => {
    const listing = listings.get(folder);
    if (listing === undefined) {
      rows.push({ kind: 'loading', path: folder, depth });
      return;
    }
    if (listing.error) {
      rows.push({ kind: 'error', path: folder, depth, error: listing.error });
      return;
    }
    if (listing.entries.length === 0 && !listing.truncated) rows.push({ kind: 'empty', path: folder, depth });
    for (const entry of listing.entries) {
      const open = entry.kind === 'folder' && unfolded.has(entry.path);
      rows.push({ kind: 'entry', entry, depth, open });
      if (open) add(entry.path, depth + 1);
    }
    if (listing.truncated) rows.push({ kind: 'truncated', path: folder, depth });
  };
  add('', 0);
  return rows;
}

// Every file under the session's folder for Open a file…, read a level at a time through
// `list(folders)` (`kernel.sessions.files.list`), at most `FOLDER_LIMIT` folders a call:
// { files, partial }, the paths in the order found, without what the repository ignores,
// links and the folders under them; `partial` once a folder was listed in part, or the
// reading stopped after `SEARCH_CALLS` calls or `SEARCH_FILES` files.
export const SEARCH_CALLS = 8;
export const SEARCH_FILES = 5000;

export async function allFiles(list) {
  const files = [];
  let waiting = [''];
  let calls = 0;
  let partial = false;
  while (waiting.length > 0) {
    if (calls === SEARCH_CALLS || files.length >= SEARCH_FILES) {
      partial = true;
      break;
    }
    const folders = waiting.slice(0, FOLDER_LIMIT);
    waiting = waiting.slice(FOLDER_LIMIT);
    calls += 1;
    for (const listing of (await list(folders)).folders) {
      if (listing.error) continue;
      partial ||= listing.truncated;
      for (const entry of listing.entries) {
        if (entry.ignored) continue;
        if (entry.kind === 'file') files.push(entry.path);
        else if (entry.kind === 'folder') waiting.push(entry.path);
      }
    }
  }
  return { files: files.slice(0, SEARCH_FILES), partial };
}

// The most files Open a file… lists for what is typed.
export const FOUND_LIMIT = 50;

// The files whose path holds every word typed, as the cockpit ranks them: a name holding
// them all before a path holding them across its folders, a name that starts with the
// first word before one that does not, then the shorter name and path.
export function foundFiles(files, typed) {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return [];
  const scored = [];
  for (const path of files) {
    const lower = path.toLowerCase();
    if (!words.every((word) => lower.includes(word))) continue;
    const name = nameOf(lower);
    const score = (words.every((word) => name.includes(word)) ? 0 : 2) + (name.startsWith(words[0]) ? 0 : 1);
    scored.push([score, name.length, path.length, path]);
  }
  scored.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3].localeCompare(b[3]));
  return scored.slice(0, FOUND_LIMIT).map((each) => each[3]);
}

// The words of a folder that could not be read, by the kernel's reason.
export const FOLDER_ERRORS = {
  outside: 'Outside the session\'s folder',
  missing: 'No longer there',
  unreadable: 'Cannot be read',
};

// Whether the kernel refused a reading because the session's folder itself is not there.
export function folderMissing(error) {
  return typeof error?.data?.missing === 'string';
}

// The folders unfolded that the newest listings say are gone, with those under them.
export function withoutGone(unfolded, listings) {
  const gone = [...listings.values()].filter((listing) => listing.error).map((listing) => listing.path);
  return new Set([...unfolded].filter((folder) => !gone.some((each) => each !== '' && within(folder, each))));
}

// The folders unfolded once `folder` is folded: none of those under it.
export function folded(unfolded, folder) {
  return new Set([...unfolded].filter((each) => !within(each, folder)));
}

// The size in bytes as a person reads it.
export function sizeText(bytes) {
  if (!Number.isFinite(bytes)) return '';
  if (bytes < 1024) return bytes === 1 ? '1 byte' : `${bytes} bytes`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

const IMAGE_NAMES = {
  'image/png': 'PNG image', 'image/jpeg': 'JPEG image', 'image/gif': 'GIF image', 'image/bmp': 'BMP image',
  'image/x-icon': 'Icon', 'image/webp': 'WebP image', 'image/svg+xml': 'SVG image',
};

// The kind of a file read (`kernel.sessions.files.read`) in a few words.
export function kindLabel(content) {
  if (content.kind === 'image') return IMAGE_NAMES[content.mime] ?? 'Image';
  if (content.kind === 'pdf') return 'PDF document';
  if (content.kind === 'binary') return 'Binary file';
  if (isMarkdown(content.path)) return 'Markdown';
  return LANGUAGE_NAMES[languageOf(content.path)] ?? 'Text file';
}

// What the view says in place of a file it does not show, or null for one it shows.
export function noticeOf(content) {
  if (content.data !== null && !content.large && content.kind !== 'binary') return null;
  const about = `${kindLabel(content)} · ${sizeText(content.size)}`;
  if (content.kind === 'binary') return { title: 'Not shown: this is not a text file', about };
  return { title: 'Not shown: this file is too large', about };
}

// Whether the file shown changed since it was read, by the newest listing of its folder:
// another size or time, or no longer there.
export function changedSince(content, listing) {
  if (content === null || listing === undefined) return false;
  if (listing.error) return true;
  const entry = listing.entries.find((each) => each.path === content.path);
  if (entry === undefined || entry.kind !== 'file') return !listing.truncated;
  return entry.size !== content.size || entry.modified !== content.modified;
}

// The text of a file's base64 content, as UTF-8.
export function decodeText(data) {
  return new TextDecoder().decode(decodeBytes(data));
}

export function decodeBytes(data) {
  const raw = atob(data);
  const bytes = new Uint8Array(raw.length);
  for (let index = 0; index < raw.length; index += 1) bytes[index] = raw.charCodeAt(index);
  return bytes;
}

// The numbers of a text's lines, one per line, the last empty one after a final newline left out.
export function lineCount(text) {
  if (text === '') return 1;
  const lines = text.split('\n').length;
  return text.endsWith('\n') ? lines - 1 : lines;
}

export function isMarkdown(path) {
  return /\.(md|markdown|mdown|mkd)$/i.test(path);
}

// highlight.js's grammars kept in vendor/highlight/languages, by the extensions and names
// of the files written in them; a grammar may need others for the parts it embeds.
const EXTENSIONS = {
  bash: ['sh', 'bash', 'zsh'], c: ['c', 'h'], cpp: ['cc', 'cpp', 'cxx', 'hpp', 'hh', 'hxx'], css: ['css'],
  diff: ['diff', 'patch'], dockerfile: ['dockerfile'], go: ['go'], ini: ['ini', 'toml', 'cfg', 'conf', 'lock'],
  java: ['java'], javascript: ['js', 'mjs', 'cjs', 'jsx'], json: ['json', 'jsonc', 'jsonl'], makefile: ['mk'],
  markdown: ['md', 'markdown', 'mdown', 'mkd'], python: ['py', 'pyi'], ruby: ['rb'], rust: ['rs'], sql: ['sql'],
  typescript: ['ts', 'tsx', 'mts', 'cts'], xml: ['html', 'htm', 'xml', 'svg', 'xsd', 'plist'], yaml: ['yml', 'yaml'],
};
const NAMES = { Dockerfile: 'dockerfile', Containerfile: 'dockerfile', Makefile: 'makefile', makefile: 'makefile', GNUmakefile: 'makefile' };
const LANGUAGE_NAMES = {
  bash: 'Shell script', c: 'C file', cpp: 'C++ file', css: 'CSS file', diff: 'Diff', dockerfile: 'Dockerfile',
  go: 'Go file', ini: 'Settings file', java: 'Java file', javascript: 'JavaScript file', json: 'JSON file',
  makefile: 'Makefile', markdown: 'Markdown', python: 'Python file', ruby: 'Ruby file', rust: 'Rust file',
  sql: 'SQL file', typescript: 'TypeScript file', xml: 'Markup file', yaml: 'YAML file',
};
export const EMBEDDED = { xml: ['css', 'javascript'] };
export const GRAMMARS = new Set(Object.keys(EXTENSIONS));
const BY_EXTENSION = new Map(Object.entries(EXTENSIONS).flatMap(([language, endings]) => endings.map((ending) => [ending, language])));

// The grammar of the file at `path`, or null for text without one.
export function languageOf(path) {
  const name = nameOf(path);
  if (name in NAMES) return NAMES[name];
  const at = name.lastIndexOf('.');
  return at <= 0 ? null : BY_EXTENSION.get(name.slice(at + 1).toLowerCase()) ?? null;
}

// Files named so without an extension, which a path in an answer may name.
const PLAIN_NAMES = new Set([...Object.keys(NAMES), 'README', 'LICENSE', 'LICENCE', 'CHANGELOG', 'AUTHORS', 'NOTICE']);
const OTHER_ENDINGS = new Set(['txt', 'log', 'csv', 'tsv', 'png', 'jpg', 'jpeg', 'gif', 'bmp', 'ico', 'webp', 'pdf', 'env', 'lock', 'tex', 'rst', 'kt', 'swift', 'php', 'pl', 'lua', 'r', 'scss', 'less', 'vue', 'svelte', 'cs', 'fs', 'ex', 'exs', 'erl', 'hs', 'ml', 'scala', 'dart', 'tf', 'proto', 'graphql', 'gradle', 'properties', 'bat', 'ps1']);
const PATH_TEXT = /^[\w@+.-]+(\/[\w@+.-]+)*$/u;
const PLACE = /(?::\d+(?:[:-]\d+)?|#L\d+(?:-L?\d+)?)$/;

function namesAFile(relative) {
  const name = nameOf(relative);
  if (PLAIN_NAMES.has(name)) return true;
  const at = name.lastIndexOf('.');
  if (at < 0 || at === name.length - 1) return false;
  const ending = name.slice(at + 1).toLowerCase();
  if (BY_EXTENSION.has(ending) || OTHER_ENDINGS.has(ending)) return true;
  // Another ending counts only in a path with a folder, as `dist/app.bundle`.
  return relative.includes('/') && at > 0 && /^[a-z][a-z0-9]{0,7}$/.test(ending);
}

// The path, relative to the session's folder `root`, that `text` from an agent's answer
// names: relative, or absolute under `root`, with `./` before it or a line after it
// (`:12`, `:12:4`, `#L12`) left off; null when it names none.
export function pathIn(text, root) {
  let path = text.trim().replace(PLACE, '');
  if (path === '' || path.length > PATH_LIMIT || root === null) return null;
  if (path.startsWith('/')) {
    const base = root.replace(/\/+$/, '');
    if (!path.startsWith(`${base}/`)) return null;
    path = path.slice(base.length + 1);
  }
  while (path.startsWith('./')) path = path.slice(2);
  if (!PATH_TEXT.test(path)) return null;
  if (path.split('/').some((part) => part === '.' || part === '..' || part === '.git')) return null;
  return namesAFile(path) ? path : null;
}

// The panel's width once dragged to `width`, within `room`, the workspace's width.
export function widthWithin(width, room) {
  const most = Math.max(MIN_WIDTH, room - ROOM_BESIDE);
  return Math.round(Math.min(Math.max(width, MIN_WIDTH), most));
}
