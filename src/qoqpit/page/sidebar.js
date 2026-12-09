// The sidebar: the kernel's sessions, kept current by their events, the chosen one, and
// creating and ending a session. The functions above `Sidebar` hold its logic and know
// nothing of the page; `Sidebar` draws them.

import { Submissions, pageStorage } from './api.js';
import { icon } from './icons.js';
import { FolderPicker } from './folder-picker.js';
import { ModelField, modelChoices } from './model-field.js';
import { NameField } from './session-name.js';
import { showFolderHelp } from './new-session-form.js';
import { StartFields } from './start-fields.js';
import { Resumes } from './session-resume.js';
import { Sleeps } from './session-sleep.js';
import { Wakes } from './session-wake.js';
import { describe, element, refreshTimes, rowLine, rowTitle, sessionFacts } from './session-row.js';
import { markPlace } from './shortcut-keys.js';
import { isPlainChoice, PLAIN_TOPICS, PlainTerminals } from './plain-terminals.js';
import { applyPlaceWorkspace, fill, fillHarnesses, newSession, placeChoices, SessionPreparation, showWorkspaceTrust, workspaceTrustFor } from './session-preparation.js';

export { modelChoices, newSession, placeChoices };
export { describe, FROM_CONVERSATION, rowTitle, stateLabel } from './session-row.js';

export const TOPICS = ['kernel.sessions.changed', 'kernel.sessions.removed', 'kernel.agentKinds.changed', ...PLAIN_TOPICS];
const CHOSEN = 'qoqpit.session';
const START = 'kernel.sessions.create';
const START_FAILED = 'Could not start the session.';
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
  // person, or a screen on their behalf, picks one.
  constructor({ kernel, root, storage, submissions = new Submissions(kernel, pageStorage(() => storage)), sleeps = new Sleeps({ kernel, describe: errorText }), onChoose, onPick = () => {} }) {
    this.kernel = kernel;
    this.submissions = submissions;
    this.root = root;
    this.storage = storage;
    this.onChoose = onChoose;
    this.onPick = onPick;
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
    this.container.before(this.resumes.places);
    this.plain = new PlainTerminals({ kernel, sidebar: this, root });
    kernel.on('kernel.sessions.changed', (session) => this.changed(() => this.list.change(session)));
    kernel.on('kernel.sessions.removed', ({ id }) => this.changed(() => this.list.remove(id)));
    kernel.on('kernel.agentKinds.changed', (list) => this.changed(() => this.keepKinds(list)));
    kernel.onReady(({ reload }) => (reload || !this.synced) && this.load());
    this.setUpCreating();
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
    return this.rowActions(session, [...(resume === null ? [] : [resume]), ...sleep, ...wake, rename, action]);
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

  setUpCreating() {
    const dialog = document.getElementById('create-dialog');
    this.createDialog = dialog;
    const form = dialog.querySelector('form');
    this.folders = new FolderPicker(this.kernel, dialog, form);
    const button = this.root.querySelector('#new-session');
    this.preparation = new SessionPreparation(this.kernel, form.querySelector('.creation-progress'));
    button.prepend(icon('plus'));
    button.addEventListener('click', () => this.openCreating(dialog, form));
    form.querySelector('.cancel').addEventListener('click', () => dialog.close());
    form.querySelector('.dismiss-retry').addEventListener('click', () => {
      this.submissions.dismiss(START);
      this.drawCreating(form);
    });
    const defaults = () => this.sessionDefaults ?? Promise.resolve(null);
    this.models = new ModelField(this.kernel, form, () => this.harnesses, defaults);
    this.start = new StartFields(form, { harnesses: () => this.harnesses, model: () => this.models.chosen(), defaults });
    for (const field of [form.querySelector('.agent-cards'), form.elements.place, form.elements.runInProot]) {
      field.addEventListener('change', () => this.loadModels(form));
    }
    const readWorkspace = () => {
      clearTimeout(this.workspaceTimer);
      this.workspaceReading = null;
      showFolderHelp(form);
      applyPlaceWorkspace(this.places, form);
      this.workspaceTimer = setTimeout(() => this.loadWorkspace(dialog, form), 200);
    };
    form.elements.folder.addEventListener('input', readWorkspace);
    form.elements.place.addEventListener('change', readWorkspace);
    form.elements.workspace.addEventListener('change', () => { this.workspaceChosen = true; });
    dialog.addEventListener('close', () => clearTimeout(this.workspaceTimer));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      await this.createSession(dialog, form);
    });
  }

  async createSession(dialog, form) {
    if (isPlainChoice(form) && !this.submissions.pending(START)) return this.plain.create(dialog, form);
    const pending = this.submissions.pending(START);
    const { harness, place } = form.elements;
    if (this.creating || this.submissions.active(START) ||
        (pending === null && (!harness.value || !place.value))) return;
    clearTimeout(this.workspaceTimer);
    const opening = this.opening;
    const values = pending === null
      ? {
          ...Object.fromEntries(new FormData(form)),
          pickedFolder: this.folders.selection(),
          trustWorkspace: workspaceTrustFor(this.harnesses, harness.value),
        }
      : null;
    const current = this.preparation.watch('start', dialog, (pending ?? values).place);
    showError(form, null);
    this.creating = true;
    try {
      await this.submit(dialog, form, async () => {
        if (values !== null && applyPlaceWorkspace(this.places, form)) {
          values.workspace = 'worktree';
        } else if (values !== null && !this.workspaceChosen) {
          values.workspace = await this.workspaceFor(values) ? 'worktree' : 'folder';
        }
        if (!dialog.open || opening !== this.opening) return null;
        return this.submissions.run(START, START, values === null ? null : newSession(values));
      }, (session) => {
        if (!session) return;
        // The first message went with the session; the next start begins without it.
        form.elements.message.value = '';
        this.choose(session.id);
      }, START_FAILED);
    } finally {
      this.creating = false;
      this.preparation.done('start', current);
      this.drawCreating(form);
    }
  }

  checkCreating() { return this.preparation.check(); }

  // Open the New session form, with the place `place` chosen when given.
  async openCreating(dialog, form, place = null) {
    const select = form.elements.place;
    const opening = (this.opening ?? 0) + 1;
    this.opening = opening;
    this.workspaceChosen = false;
    this.workspaceReading = null;
    form.elements.workspace.value = 'folder';
    showFolderHelp(form);
    this.preparation.reset();
    this.sessionDefaults = this.kernel.call('kernel.sessionDefaults.list').catch(() => null);
    this.start.reset();
    fillHarnesses(form.querySelector('.agent-cards'), this.harnesses);
    fill(select, placeChoices(this.places ?? []));
    if (place !== null) select.value = place;
    applyPlaceWorkspace(this.places, form);
    const pending = this.submissions.pending(START);
    form.elements.runInProot.checked = pending?.runInProot === true;
    showError(form, pending ? 'The previous start is awaiting a result. Retry with its original settings.' : null);
    this.drawCreating(form);
    dialog.showModal();
    this.loadModels(form);
    select.setAttribute('aria-busy', 'true');
    const refreshed = await this.loadPlaces().then(() => true, () => false);
    if (this.opening !== opening) return;
    select.removeAttribute('aria-busy');
    if (!refreshed || !dialog.open) return;
    const current = select.value || place;
    const choices = placeChoices(this.places);
    fill(select, choices);
    if (choices.some((choice) => choice.value === current && !choice.disabled)) select.value = current;
    this.drawCreating(form);
    if (select.value !== current) this.loadModels(form);
    this.loadWorkspace(dialog, form);
  }

  refreshOpenHarnesses() {
    if (!this.createDialog.open) return;
    const form = this.createDialog.querySelector('form');
    const selected = form.elements.harness.value;
    fillHarnesses(form.querySelector('.agent-cards'), this.harnesses, selected);
    this.drawCreating(form);
    if (form.elements.harness.value !== selected) this.loadModels(form);
  }

  async loadWorkspace(dialog, form) {
    const { workspace, place, folder } = form.elements;
    if (applyPlaceWorkspace(this.places, form) || this.workspaceChosen) return;
    if (!place.value || !folder.value.trim()) {
      workspace.value = 'folder';
      return;
    }
    const typed = { place: place.value, folder: folder.value, pickedFolder: this.folders.selection() };
    const request = this.workspaceOptions(typed);
    const reading = this.workspaceReading;
    const current = this.preparation.watch('workspace', dialog, place.value);
    try {
      const { worktree, folder: full } = await request;
      if (!this.workspaceChosen && this.workspaceReading === reading && !applyPlaceWorkspace(this.places, form)) {
        workspace.value = worktree ? 'worktree' : 'folder';
        showFolderHelp(form, typed.pickedFolder ?? typed.folder, full);
      }
    } finally {
      this.preparation.done('workspace', current);
    }
  }

  workspaceFor(values) {
    return this.workspaceOptions(values).then(({ worktree }) => worktree);
  }

  // Whether the folder can start a worktree, and the full path a session starts in there.
  workspaceOptions({ place, folder, pickedFolder }) {
    const params = { place, folder: pickedFolder ?? folder.trim() };
    if (!place || !params.folder) return Promise.resolve({ worktree: false, folder: null });
    const key = JSON.stringify(params);
    if (this.workspaceReading?.key !== key) {
      const request = this.kernel.call('kernel.sessions.workspaceOptions', params)
        .then(({ worktree, folder: full }) => ({ worktree, folder: full ?? null }), () => ({ worktree: false, folder: null }));
      this.workspaceReading = { key, request };
    }
    return this.workspaceReading.request;
  }

  drawCreating(form) {
    const submission = this.submissions.pending(START);
    const pending = submission !== null;
    for (const field of form.querySelectorAll('input, select, textarea')) field.disabled = pending;
    const { harness, place } = form.elements;
    for (const card of form.querySelectorAll('[name="harness"]')) card.disabled = pending || !card.value;
    showWorkspaceTrust(form, pending ? submission.trustWorkspace : workspaceTrustFor(this.harnesses, harness.value));
    this.plain.drawForm(form);
    this.folders.draw();
    const button = form.querySelector('[type="submit"]');
    button.textContent = pending ? 'Retry start' : 'Start session';
    button.disabled = this.creating || this.submissions.active(START) ||
      (!pending && (!harness.value || !place.value));
    form.querySelector('.dismiss-retry').hidden = !this.submissions.uncertain(START);
  }

  loadModels(form) {
    this.drawCreating(form);
    return isPlainChoice(form) ? null : this.models.load();
  }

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

function showError(form, text, head = null) {
  const error = form.querySelector(':scope > .error');
  error.hidden = text === null;
  const heading = error.querySelector('.error-head');
  if (heading !== null) {
    heading.hidden = head === null || text === null;
    heading.textContent = text === null ? '' : head ?? '';
  }
  (error.querySelector('.error-text') ?? error).textContent = text ?? '';
}
