// The sidebar: the kernel's sessions, kept current by their events, the chosen one, and
// creating and ending a session. The functions above `Sidebar` hold its logic and know
// nothing of the page; `Sidebar` draws them.

import { Submissions, pageStorage } from './api.js';
import { icon } from './icons.js';
import { modelChoices } from './model-field.js';
import { NameField } from './session-name.js';
import { Peeks } from './session-peek.js';
import { Resumes } from './session-resume.js';
import { Sleeps } from './session-sleep.js';
import { Wakes } from './session-wake.js';
import { describe, element, refreshTimes, rowLine, rowTitle, sessionFacts } from './session-row.js';
import { markPlace } from './shortcut-keys.js';
import { PLAIN_TOPICS, PlainTerminals } from './plain-terminals.js';
import { SessionCreation, showError } from './session-create.js';
import { newSession, placeChoices } from './session-preparation.js';

export { modelChoices, newSession, placeChoices };
export { describe, FROM_CONVERSATION, rowTitle, stateLabel } from './session-row.js';

export const TOPICS = ['kernel.sessions.changed', 'kernel.sessions.removed', 'kernel.agentKinds.changed', ...PLAIN_TOPICS];
const CHOSEN = 'qoqpit.session';
const MINUTE = 60000;

// The sessions as the kernel last told them, and the plain terminals (plain-terminals.js)
// among them. A reading of the whole list replaces the sessions, or with `plain` the plain
// terminals, the moment it arrives: it comes over the same connection as the events, after
// every event published before it was read, so an event that arrives later is newer and
// applies on top.
export class SessionList {
  constructor() {
    this.sessions = new Map();
  }

  replace(sessions, plain = false) {
    const others = [...this.sessions.values()].filter((each) => Boolean(each.plain) !== plain);
    this.sessions = new Map([...others, ...sessions].map((session) => [session.id, session]));
  }

  change(session) {
    this.sessions.set(session.id, session);
  }

  remove(id) {
    this.sessions.delete(id);
  }

  get(id) {
    return this.sessions.get(id) ?? null;
  }

  // In the person's order when `order` gives it (session-groups.js), else the oldest
  // first, as the kernel lists them.
  ordered() {
    const oldest = [...this.sessions.values()].sort((a, b) => a.created.localeCompare(b.created) || a.id.localeCompare(b.id));
    return this.order ? this.order(oldest) : oldest;
  }
}

// The session a window was opened on (Open in a new window, session-groups.js), taken out of
// its address once read; else null.
export function askedSession(location, history) {
  const address = new URL(location.href);
  const id = address.searchParams.get('session');
  if (id === null) return null;
  address.searchParams.delete('session');
  history.replaceState(history.state, '', address);
  return id;
}

// The session to show: the one chosen before, while it is listed.
export function chosen(stored, list) {
  return stored !== null && list.get(stored) !== null ? stored : null;
}

export function errorText(error) {
  return error.reason ? `${error.message}: ${error.reason}` : error.message;
}

export class Sidebar {
  // `onChoose` learns of the session to show on every drawing; `onPick` only when the
  // person, or a screen on their behalf, picks one; `onStarted` once a session the New
  // session window started is shown.
  constructor({ kernel, root, storage, submissions = new Submissions(kernel, pageStorage(() => storage)), sleeps = new Sleeps({ kernel, describe: errorText }), settings = null, openSettings = () => {}, onChoose, onPick = () => {}, onStarted = () => {} }) {
    this.kernel = kernel;
    this.submissions = submissions;
    this.root = root;
    this.storage = storage;
    this.onChoose = onChoose;
    this.onPick = onPick;
    this.onStarted = onStarted;
    this.started = null;
    this.list = new SessionList();
    this.names = { harnesses: new Map(), places: new Map(), marks: new Map(), kinds: new Map() };
    const asked = askedSession(location, history);
    if (asked !== null) storage.setItem(CHOSEN, asked);
    this.choice = storage.getItem(CHOSEN);
    this.loaded = false;
    this.synced = false;
    this.container = root.querySelector('#sessions');
    this.groups = { fill: (sessions, row, empty) => this.container.replaceChildren(...(sessions.length ? sessions.map(row) : [empty()])) };
    this.naming = new NameField({ kernel, redraw: () => this.draw(), describe: errorText });
    this.resumes = new Resumes({ kernel, redraw: () => this.draw(), describe: errorText });
    this.wakes = new Wakes({ kernel, redraw: () => this.draw(), describe: errorText });
    this.sleeps = sleeps;
    sleeps.onChange(() => this.draw());
    this.peeks = new Peeks({ kernel, container: this.container, find: (id) => this.list.get(id), choose: (id) => this.choose(id), describe: errorText });
    this.container.before(this.resumes.places);
    this.plain = new PlainTerminals({ kernel, sidebar: this, root });
    kernel.on('kernel.sessions.changed', (session) => this.changed(() => this.list.change(session)));
    kernel.on('kernel.sessions.removed', ({ id }) => this.changed(() => this.list.remove(id)));
    kernel.on('kernel.agentKinds.changed', (list) => this.changed(() => this.keepKinds(list)));
    kernel.onReady(({ reload }) => (reload || !this.synced) && this.load());
    this.setUpCreating(settings, openSettings);
    this.setUpEnding();
    setInterval(() => document.visibilityState === 'visible' && refreshTimes(this.container), MINUTE);
  }

  // Read the sessions, the names of the harnesses and places and the kinds of agents, each
  // applied as soon as its answer comes: the list's answer is followed by the events
  // published after it, so it has to be in place before them. Until all are read, every
  // new connection reads them again, even one that caught up through the events.
  async load() {
    this.synced = false;
    const reading = [
      this.kernel.call('kernel.sessions.list').then(({ sessions }) => {
        this.loaded = true;
        this.changed(() => this.list.replace(sessions));
      }),
      this.kernel.call('kernel.harnesses.list').then(({ harnesses }) => {
        this.harnesses = harnesses;
        this.changed(() => {
          this.names.harnesses = new Map(harnesses.map((h) => [h.id, h.name]));
          this.names.marks = new Map(harnesses.map((h) => [h.id, h.mark ?? null]));
        });
        this.refreshOpenHarnesses();
      }),
      this.loadPlaces(),
      this.plain.load(),
      this.kernel.call('kernel.agentKinds.list').then((list) => this.changed(() => this.keepKinds(list))),
    ];
    try {
      await Promise.all(reading);
      this.synced = true;
    } catch {
      // The connection dropped; the next one reads again.
    }
  }

  async loadPlaces() {
    const { places } = await this.kernel.call('kernel.terminals.list');
    this.places = places;
    this.changed(() => { this.names.places = new Map(places.map((place) => [place.id, place.name])); });
  }

  keepKinds({ agentKinds }) {
    const ready = agentKinds.filter((kind) => kind.state === 'ready');
    this.names.kinds = new Map(ready.map((kind) => [kind.id, { name: kind.name, icon: kind.icon ?? null }]));
  }

  changed(update) {
    update();
    this.draw();
  }

  choose(id) {
    this.choice = id;
    this.storage.setItem(CHOSEN, id);
    this.onPick(id);
    this.draw();
  }

  draw() {
    const sessions = this.list.ordered();
    const current = this.loaded ? chosen(this.choice, this.list) : null;
    this.root.querySelector('#session-count').textContent = sessions.length || '';
    if (this.list.get(this.naming.id) === null) this.naming.id = null;
    this.resumes.drawPlaces(sessions, this.names.places);
    const row = (session, index) => this.row(session, session.id === current, index);
    this.naming.keep(() => this.groups.fill(sessions, row, () => this.emptyNote()));
    if (this.loaded) this.onChoose(current === null ? null : this.list.get(current));
    if (this.loaded && current !== null && current === this.started) {
      this.started = null;
      this.onStarted(current);
    }
  }

  // While the list is read, a quiet line; an empty list says what a session is and offers
  // one.
  emptyNote() {
    if (!this.loaded) return element('p', 'empty', 'Loading…');
    const note = element('div', 'empty-state sessions-empty');
    const start = element('button', 'small primary', 'New session');
    start.type = 'button';
    start.addEventListener('click', () => this.root.querySelector('#new-session').click());
    const words = element('p', '', 'No sessions yet. A session is an agent working in one folder.');
    note.append(icon('prompt'), words, start);
    return note;
  }

  row(session, isCurrent, index) {
    if (session.plain) return this.plain.row(session, isCurrent, index);
    const shown = describe(session, this.names);
    const row = element('div', 'row');
    row.dataset.id = session.id;
    row.classList.toggle('ended', shown.ended);
    if (isCurrent) row.setAttribute('aria-current', 'true');
    const renaming = this.naming.id === session.id;
    const main = element(renaming ? 'div' : 'button', 'row-main');
    main.title = rowTitle(shown);
    if (!renaming) {
      main.type = 'button';
      main.addEventListener('click', () => this.choose(session.id));
    }
    const name = renaming ? this.naming.input : element('span', 'row-name', shown.name);
    rowLine(main, shown, name, { ...sessionFacts(shown), marks: [...this.sleeps.marks(session), ...this.wakes.marks(session)] });
    if (!renaming) markPlace(main, index);
    row.append(main, this.actions(session, shown));
    return row;
  }

  actions(session, shown) {
    const action = shown.ended
      ? iconButton('remove', `Remove ${shown.name}`, () => this.remove(session))
      : iconButton('close', `End ${shown.name}`, () => this.askToEnd(session));
    action.classList.add('danger');
    const resume = this.resumes.button(session, shown.name);
    const rename = iconButton('rename', `Rename ${shown.name}`, () => this.naming.open(session));
    const wake = this.wakes.buttons(session, shown.name);
    const sleep = this.sleeps.buttons(session, shown.name);
    const peek = this.peeks.button(session, shown.name);
    return this.rowActions(session, [peek, ...(resume === null ? [] : [resume]), ...sleep, ...wake, rename, action]);
  }

  // A row's actions, and the button that opens its menu in their place on a telephone.
  rowActions(session, buttons) {
    const actions = element('span', 'row-actions');
    const more = iconButton('more', `Actions for ${session.name}`, () => this.groups.openMenu?.(more.closest('.row'), null));
    more.classList.add('row-more');
    actions.append(...buttons, more);
    return actions;
  }

  async remove(session) {
    try {
      await this.kernel.call('kernel.sessions.remove', { id: session.id });
    } catch {
      // A failed removal leaves the row as it was; the kernel's events tell the truth.
    }
  }

  // The New session window (session-create.js); `openCreating` opens it, the place
  // `place` chosen when given.
  setUpCreating(settings, openSettings) {
    this.creation = new SessionCreation({ sidebar: this, kernel: this.kernel, root: document, settings, openSettings });
    this.createDialog = this.creation.dialog;
    this.folders = this.creation.folders;
    const button = this.root.querySelector('#new-session');
    button.prepend(icon('plus'));
    button.addEventListener('click', () => this.openCreating());
  }

  openCreating(_dialog = null, _form = null, place = null) { return this.creation.open(place); }

  checkCreating() { return this.creation.check(); }

  refreshOpenHarnesses() { this.creation.refreshHarnesses(); }

  setUpEnding() {
    const dialog = document.getElementById('end-dialog');
    const form = dialog.querySelector('form');
    form.querySelector('.cancel').addEventListener('click', () => dialog.close());
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const { method, id } = this.ending;
      // A plain terminal's end answers nothing; the dialog closes once either has ended.
      await this.submit(dialog, form, () => this.kernel.call(method, { id }).then(() => id), () => {});
    });
  }

  askToEnd(session) {
    const dialog = document.getElementById('end-dialog');
    this.ending = { method: 'kernel.sessions.end', id: session.id };
    dialog.querySelector('#end-title').textContent = `End “${session.name}”?`;
    dialog.querySelector('.lead').textContent =
      'Its agent is stopped. The session stays in the list, ended, until it is removed.';
    showError(dialog.querySelector('form'), null);
    dialog.showModal();
  }

  // A failure shows under `head`, when given, as the New session form says what did not happen.
  async submit(dialog, form, request, done, head = null) {
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
      const result = await request();
      if (result !== null) dialog.close();
      done(result);
    } catch (error) {
      showError(form, errorText(error), head);
    } finally {
      button.disabled = false;
    }
  }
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
