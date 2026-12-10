// A session's Properties (`#properties-dialog`), opened from its row's and its head's menu
// (session-groups.js) and from the Files panel's (files.js): the place it works on, the
// folder it works in and its worktree's branch, its agent by its harness's name and mark, its model and effort, its id, when it started and
// its group, each with a button that copies it. It is one of the page's dialogs: Escape
// and its close button close it, the focus goes back to what opened it, and a screen reader
// hears its name, the session's name and each value by its label. A copy says in place
// that it was copied, and a screen reader hears the same. The functions above
// `SessionProperties` hold its logic and know nothing of the page.

import { copyText } from './chat-selection.js';
import { rootOf } from './files-model.js';
import { icon } from './icons.js';
import { chipWords } from './model-menu.js';
import { markLetters } from './session-mark.js';

const SAID = 1500;
export const REFUSED = 'The browser refused to copy';
export const AS_TYPED = 'As typed; the agent starts in it under the place\'s home folder';

// The folder a session works in, as its record gives it: its worktree while it has one,
// else its folder, and a line under it. A folder kept as typed, not from the root or the
// home folder, says so; the worktree names the folder it was made from, and its branch.
export function folderOf(session) {
  const path = rootOf(session) ?? '';
  const tree = session.worktree && !session.worktree.removed ? session.worktree : null;
  if (tree) return { path, help: `Worktree of ${session.folder}`, branch: tree.branch };
  return { path, help: path && !/^[/~]/.test(path) ? AS_TYPED : null, branch: null };
}

// When `at` was, as a person reads a date and a time, in the browser's own words.
export function startedWords(at) {
  const time = Date.parse(at ?? '');
  if (Number.isNaN(time)) return '';
  return new Date(time).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

// The rows of the view, in order: { key, label, value, what, help, mono, mark, title }, where
// `what` names the value for its copy button and `mark` the harness's drawing or letters.
// `names` are the sidebar's (harnesses, their marks and places); `group` is the session's
// group's name, or null. A folder outside a worktree has no branch; a plain terminal runs no
// agent: it has no agent or model.
export function propertyRows(session, names, group) {
  const folder = folderOf(session);
  const place = names.places?.get(session.place) ?? session.place ?? '';
  return [
    { key: 'place', label: 'Place', value: place, what: 'place', title: session.place ?? '' },
    { key: 'folder', label: 'Folder', value: folder.path, what: 'folder', help: folder.help, mono: true },
    ...(folder.branch === null ? [] : [{ key: 'branch', label: 'Branch', value: folder.branch, what: 'branch', mono: true }]),
    ...(session.plain ? [] : agentRows(session, names)),
    { key: 'id', label: 'Session ID', value: session.id, what: 'session ID', mono: true },
    { key: 'started', label: 'Started', value: startedWords(session.created), what: 'start time', title: session.created ?? '' },
    { key: 'group', label: 'Group', value: group, what: 'group', help: group === null ? 'Not in a group' : null },
  ];
}

function agentRows(session, names) {
  const harness = names.harnesses.get(session.harness) ?? session.harness;
  const drawing = names.marks?.get(session.harness) ?? null;
  const { name, effort } = chipWords(session);
  return [
    { key: 'agent', label: 'Agent', value: harness, what: 'agent', mark: drawing === null ? { letters: markLetters(harness) } : { drawing } },
    { key: 'model', label: 'Model', value: effort ? `${name} · ${effort}` : name, what: 'model', title: session.answered ?? session.model ?? '' },
  ];
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// The harness's mark beside its name: its plugin's drawing, else its letters in a frame.
function markNode(mark) {
  const glyph = element('span', 'agent-glyph');
  glyph.setAttribute('aria-hidden', 'true');
  if (mark.drawing) {
    glyph.classList.add('drawn');
    glyph.style.maskImage = `url(${JSON.stringify(mark.drawing)})`;
  } else {
    glyph.textContent = mark.letters;
  }
  return glyph;
}

export class SessionProperties {
  // `names()` gives the sidebar's names, `group(id)` the name of the session's group or null.
  constructor({ root, names, group = () => null }) {
    Object.assign(this, { names, group });
    this.dialog = root.querySelector('#properties-dialog');
    this.lead = this.dialog.querySelector('#properties-lead');
    this.list = this.dialog.querySelector('.properties');
    this.status = this.dialog.querySelector('.properties-status');
    this.opener = null;
    this.timers = new Map();
    const close = this.dialog.querySelector(':scope > .close');
    close.append(icon('close'));
    close.addEventListener('click', () => this.dialog.close());
    this.dialog.addEventListener('close', () => {
      if (this.opener?.isConnected) this.opener.focus();
      this.opener = null;
    });
  }

  // Show the properties of `session`; the focus goes back to `opener` once it closes.
  show(session, opener = null) {
    this.opener = opener;
    this.session = session;
    this.lead.textContent = session.name;
    this.status.textContent = '';
    for (const timer of this.timers.values()) clearTimeout(timer);
    this.timers.clear();
    const rows = propertyRows(session, this.names(), this.group(session.id));
    this.list.replaceChildren(...rows.map((row) => this.row(row)));
    if (!this.dialog.open) this.dialog.showModal();
  }

  row({ key, label, value, what, help = null, mono = false, mark = null, title = '' }) {
    const line = element('div', 'property');
    line.dataset.key = key;
    const term = element('dt', 'property-label', label);
    const detail = element('dd', 'property-detail');
    const words = element('span', 'property-words');
    const shown = element('span', `property-value${mono ? ' mono' : ''}`, value ?? '');
    if (title) shown.title = title;
    if (mark !== null) words.append(markNode(mark));
    words.append(shown);
    if (help !== null) words.append(element('span', 'property-help', help));
    detail.append(words);
    if (value) {
      const copy = element('button', 'icon property-copy');
      copy.type = 'button';
      copy.title = `Copy ${what}`;
      copy.setAttribute('aria-label', `Copy ${what}`);
      copy.append(icon('copy'));
      copy.addEventListener('click', () => this.copy(copy, value, what));
      detail.append(copy);
    }
    line.append(term, detail);
    return line;
  }

  // Copy `value`, saying in place on `button` and to a screen reader whether the browser took it.
  async copy(button, value, what) {
    const made = await copyText(value);
    const heard = made ? `${what.charAt(0).toUpperCase()}${what.slice(1)} copied` : REFUSED;
    button.replaceChildren(icon(made ? 'check' : 'warning'));
    button.classList.toggle('done', made);
    button.classList.toggle('refused', !made);
    button.title = made ? 'Copied' : REFUSED;
    this.status.textContent = heard;
    clearTimeout(this.timers.get(button));
    this.timers.set(button, setTimeout(() => {
      button.replaceChildren(icon('copy'));
      button.classList.remove('done', 'refused');
      button.title = `Copy ${what}`;
    }, made ? SAID : 3 * SAID));
  }
}
