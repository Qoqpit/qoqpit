// Plain terminals: a shell in a folder of a place, with no agent (`kernel.plainTerminals.*`).
// The kernel keeps them like sessions; the sidebar lists them among the sessions, each with
// its own mark (session-mark.js) and its place, and the main area shows one as its terminal
// alone. The New session form offers one beside the harnesses, and a session's bar opens one
// in that session's place and folder, shown in a tab of the session's terminal view. The functions above `PlainTerminals` hold its logic and
// know nothing of the page.

import { icon } from './icons.js';
import { markFacts, markOf, sessionMark } from './session-mark.js';
import { markPlace } from './shortcut-keys.js';

export const PLAIN_TOPICS = ['kernel.plainTerminals.changed', 'kernel.plainTerminals.removed'];
// The form's choice of a plain terminal among the harnesses: no harness's id has a colon.
export const PLAIN_CHOICE = ':plain-terminal';
export const PLAIN_LABEL = 'Plain terminal';
const START = 'kernel.plainTerminals.start';
const END = 'kernel.plainTerminals.end';
const MESSAGE_TIME = 5000;

// A plain terminal as the sidebar's list keeps it, beside the sessions.
export function entryOf(info) {
  return { ...info, plain: true };
}

export function isPlainChoice(form) {
  return form.elements.harness.value === PLAIN_CHOICE;
}

// What the kernel is asked for from the form: a browsed path is already the place's path,
// and `group` the group of the list it is started in (session-groups.js).
export function newPlainTerminal({ place, folder, name, pickedFolder, group = '' }) {
  const params = { place, folder: pickedFolder ?? folder.trim() };
  if (name.trim() !== '') params.name = name.trim();
  if (group) params.group = group;
  return params;
}

// What a row shows: its mark, its name and its place by its name, and its folder as the
// tooltip.
export function describePlain(entry, names) {
  return {
    mark: markOf(entry, names),
    name: entry.name,
    place: names.places.get(entry.place) ?? entry.place,
    title: `Shell in ${entry.folder}`,
  };
}

// Whether `session` can have a plain terminal opened beside it: it runs or can run again,
// and its place is not one that keeps each session in a container of its own.
export function offersBeside(session, places) {
  if (session === null || session.plain || session.state === 'ended') return false;
  return !(places ?? []).some((place) => place.id === session.place && place.worktreeOnly);
}

export class PlainTerminals {
  // `sidebar` keeps the list, draws the rows and opens a session, its own or this one's.
  constructor({ kernel, sidebar, root }) {
    this.kernel = kernel;
    this.sidebar = sidebar;
    this.toast = root.querySelector('#toast');
    this.beside = root.querySelector('#open-terminal');
    this.beside.append(icon('terminal'));
    this.beside.addEventListener('click', () => this.openBeside());
    this.besideOpened = (info) => this.sidebar.choose(info.id);
    this.endButton = root.querySelector('#end-dialog [type="submit"]');
    root.querySelector('#end-dialog').addEventListener('close', () => { this.endButton.textContent = 'End session'; });
    kernel.on('kernel.plainTerminals.changed', (info) => sidebar.changed(() => sidebar.list.change(entryOf(info))));
    kernel.on('kernel.plainTerminals.removed', ({ id }) => sidebar.changed(() => sidebar.list.remove(id)));
  }

  async load() {
    const { terminals } = await this.kernel.call('kernel.plainTerminals.list');
    this.sidebar.changed(() => this.sidebar.list.replace(terminals.map(entryOf), true));
  }

  // `index` is its place in the list, which a key goes to (shortcut-keys.js).
  row(entry, isCurrent, index) {
    const shown = describePlain(entry, this.sidebar.names);
    const naming = this.sidebar.naming;
    const row = element('div', 'row plain');
    row.dataset.id = entry.id;
    if (isCurrent) row.setAttribute('aria-current', 'true');
    const renaming = naming.id === entry.id;
    const main = element(renaming ? 'div' : 'button', 'row-main');
    main.title = shown.title;
    if (!renaming) {
      main.type = 'button';
      main.addEventListener('click', () => this.sidebar.choose(entry.id));
    }
    const facts = element('span', 'row-facts');
    facts.append(...markFacts(shown.mark), element('span', 'place', shown.place));
    main.append(sessionMark(shown.mark), renaming ? naming.input : element('span', 'row-name', shown.name), facts);
    if (!renaming) markPlace(main, index);
    const actions = element('span', 'row-actions');
    const end = iconButton('stop', `End ${shown.name}`, () => this.askToEnd(entry));
    end.classList.add('danger');
    actions.append(iconButton('rename', `Rename ${shown.name}`, () => naming.open(entry)), end);
    row.append(main, actions);
    return row;
  }

  // `why`, when given, says first why it asks, as a tab does that is closed while something
  // runs in its shell (terminal-tabs.js).
  askToEnd(entry, why = null) {
    const dialog = document.getElementById('end-dialog');
    this.sidebar.ending = { method: END, id: entry.id };
    dialog.querySelector('#end-title').textContent = `End ${entry.name}?`;
    const text = 'Its shell and whatever runs in it stop, and it leaves the list. Files are kept.';
    dialog.querySelector('.note-text').textContent = why === null ? text : `${why} ${text}`;
    this.endButton.textContent = 'End terminal';
    dialog.querySelector('form > .error').hidden = true;
    dialog.showModal();
  }

  // Show the form's fields for a plain terminal, or for an agent: a plain terminal needs a
  // place, a folder and, if the person likes, a name, and nothing else. A place that keeps
  // each session in a container of its own is not offered for one.
  drawForm(form) {
    const plain = isPlainChoice(form);
    form.classList.toggle('plain-terminal', plain);
    const select = form.elements.place;
    for (const option of select.options) {
      const place = this.sidebar.places?.find((each) => each.id === option.value);
      if (place?.worktreeOnly) option.disabled = plain || !place.reachable;
    }
    if (select.selectedOptions[0]?.disabled) {
      const first = [...select.options].find((option) => !option.disabled);
      if (first) select.value = first.value;
    }
  }

  async create(dialog, form) {
    const { place, folder, name, group } = form.elements;
    const params = newPlainTerminal({
      place: place.value, folder: folder.value, name: name.value, pickedFolder: this.sidebar.folders.selection(), group: group.value,
    });
    await this.sidebar.submit(dialog, form, () => this.kernel.call(START, params), (info) => this.opened(info));
  }

  // The session's bar offers a plain terminal beside the session shown, when it can have one.
  show(session, places) {
    this.session = offersBeside(session, places) ? session : null;
    this.beside.hidden = this.session === null;
  }

  async openBeside() {
    const session = this.session;
    if (session === null || this.beside.disabled) return;
    this.beside.disabled = true;
    try {
      this.opened(await this.kernel.call(START, { beside: session.id }), true);
    } catch (error) {
      this.say(`The terminal did not open: ${error.reason ?? error.message}`);
    } finally {
      this.beside.disabled = false;
    }
  }

  // A plain terminal just started: one opened beside the session shown goes to its tab
  // (`besideOpened`, terminal-tabs.js) and the session stays shown; another is chosen.
  opened(info, beside = false) {
    if (beside) this.besideOpened(info);
    this.sidebar.changed(() => this.sidebar.list.change(entryOf(info)));
    if (!beside) this.sidebar.choose(info.id);
  }

  say(text) {
    this.toast.textContent = text;
    this.toast.hidden = false;
    clearTimeout(this.hideToast);
    this.hideToast = setTimeout(() => { this.toast.hidden = true; }, MESSAGE_TIME);
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(name, label, onClick) {
  const button = element('button', 'icon');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', onClick);
  return button;
}
