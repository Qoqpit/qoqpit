// The steps of the agent's work, as the chat draws each tool call on one quiet line: an icon,
// a verb in the past once it returned ("Read", "Edited", "Ran") or going on while it runs, what
// it touched, and the lines an edit added and removed, or that it failed. Knows nothing of
// the page; the kind of step is told from the keys of its input, and for one that names a
// file only, from its tool's name.

import { toolWords } from './chat-activity.js';
import { languageOf } from './files-model.js';

const LONGEST = 200;
const KINDS = {
  read: { icon: 'file', done: 'Read', running: 'Reading' },
  edit: { icon: 'rename', done: 'Edited', running: 'Editing' },
  run: { icon: 'terminal', done: 'Ran', running: 'Running' },
  search: { icon: 'search', done: 'Searched for', running: 'Searching for' },
  fetch: { icon: 'globe', done: 'Fetched', running: 'Fetching' },
};
const PATCHED = /^\*\*\* (?:Update|Add|Delete) File: (.+)$/m;
const COMMAND = /\b(?:cmd|command)"?\s*:/;
const EDITS = ['old_string', 'new_string', 'old_str', 'new_str'];

function parsed(text) {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function has(input, ...keys) {
  return typeof input === 'object' && input !== null && keys.some((key) => input[key] !== undefined);
}

function lines(text) {
  return typeof text === 'string' && text !== '' ? text.replace(/\n$/, '').split('\n').length : 0;
}

// The kind of a tool call, by what its input holds: an edit, a command, an address, a search;
// a call that names a file only is an edit when its tool's name says so, else a reading.
export function stepKind(tool, input) {
  if (has(input, ...EDITS, 'edits', 'content', 'file_text') || (typeof input === 'string' && PATCHED.test(input))) return 'edit';
  if (has(input, 'command', 'cmd') || (typeof input === 'string' && COMMAND.test(input))) return 'run';
  if (has(input, 'url')) return 'fetch';
  if (has(input, 'pattern', 'query')) return 'search';
  if (!has(input, 'file_path', 'path')) return null;
  return /edit|write|patch|replace|create/i.test(tool ?? '') ? 'edit' : 'read';
}

// The lines an edit added and removed, from its input: the strings it replaced, the content
// it wrote, or the patch it applied; null when the input says neither.
export function editCounts(input) {
  if (typeof input === 'string') {
    if (!PATCHED.test(input)) return null;
    const body = input.split('\n').filter((line) => !/^(?:\+\+\+|---|\*\*\*)/.test(line));
    return { added: body.filter((line) => line.startsWith('+')).length, removed: body.filter((line) => line.startsWith('-')).length };
  }
  if (typeof input !== 'object' || input === null) return null;
  const edits = Array.isArray(input.edits) ? input.edits : [input];
  if (edits.some((edit) => EDITS.some((key) => typeof edit?.[key] === 'string'))) {
    return {
      added: edits.reduce((sum, edit) => sum + lines(edit?.new_string ?? edit?.new_str), 0),
      removed: edits.reduce((sum, edit) => sum + lines(edit?.old_string ?? edit?.old_str), 0),
    };
  }
  const written = input.content ?? input.file_text;
  return typeof written === 'string' ? { added: lines(written), removed: 0 } : null;
}

// `+12 −3`, `+21`, `−4`, or nothing for an edit that changed no line.
export function countsText(counts) {
  if (counts === null) return '';
  const parts = [];
  if (counts.added > 0) parts.push(`+${counts.added}`);
  if (counts.removed > 0) parts.push(`−${counts.removed}`);
  return parts.join(' ');
}

export function outcome(event) {
  if (event.result === null || event.result === undefined) return 'running';
  return event.error ? 'failed' : 'done';
}

// The one line of a tool call: its icon, verb and target, what is said at its end, how it
// went, and the tool's own name with the whole target for its tooltip.
export function stepLine(event) {
  let input = parsed(event.text);
  if (typeof input?.input === 'string' && PATCHED.test(input.input)) input = input.input;
  const { tool, words } = toolWords(event);
  const kind = stepKind(event.tool, input);
  const state = outcome(event);
  const known = KINDS[kind];
  let target = words.length > LONGEST ? `${words.slice(0, LONGEST - 1)}…` : words;
  if (kind === 'search' && has(input, 'pattern', 'query')) {
    const where = typeof input.path === 'string' ? ` in ${input.path}` : '';
    target = `"${input.pattern ?? input.query}"${where}`;
  }
  if (kind === 'edit' && typeof input === 'string') target = PATCHED.exec(input)?.[1] ?? target;
  let end = '';
  if (state === 'failed') end = 'Failed';
  else if (kind === 'edit' && state === 'done') end = countsText(editCounts(input));
  return {
    icon: known?.icon ?? 'bolt',
    verb: known ? known[state === 'running' ? 'running' : 'done'] : tool,
    target,
    end,
    outcome: state,
    title: words ? `${tool}: ${words.slice(0, 5 * LONGEST)}` : tool,
  };
}

// The languages of a step's input and result, for their colours: an input written as JSON
// is JSON and a patch is a diff, and what a reading gave back is in the language of the
// file it read; null where there is none.
export function stepLanguages(event) {
  const shown = parsed(event.text);
  let input = shown;
  if (typeof input?.input === 'string' && PATCHED.test(input.input)) input = input.input;
  let given = null;
  if (typeof shown === 'object' && shown !== null) given = 'json';
  else if (typeof shown === 'string' && PATCHED.test(shown)) given = 'diff';
  const path = has(input, 'file_path', 'path') ? input.file_path ?? input.path : null;
  const read = stepKind(event.tool, input) === 'read' && typeof path === 'string';
  return { input: given, result: read ? languageOf(path) : null };
}
