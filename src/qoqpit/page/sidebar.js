// The sidebar: the kernel's sessions, kept current by their events, the chosen one, and
// creating and ending a session. The functions above `Sidebar` hold its logic and know
// nothing of the page; `Sidebar` draws them.

import { Submissions, pageStorage } from './api.js';
import { icon } from './icons.js';
import { FolderPicker } from './folder-picker.js';
import { modelName } from './model-name.js';
import { applyPlaceWorkspace, fill, fillHarnesses, newSession, placeChoices, SessionPreparation, showWorkspaceTrust, workspaceTrustFor } from './session-preparation.js';

export { newSession, placeChoices };

export const TOPICS = ['kernel.sessions.changed', 'kernel.sessions.removed'];
const CHOSEN = 'qoqpit.session';
const START = 'kernel.sessions.create';

const STATES = {
  starting: 'Starting',
  working: 'Working',
  idle: 'Idle',
  waiting: 'Waiting for you',
  interrupted: 'Interrupted',
  unknown: 'Unknown',
  ended: 'Ended',
};
const WAITING_FOR = { question: 'Waiting for an answer', permission: 'Waiting for permission' };

// The sessions as the kernel last told them. A reading of the whole list replaces them the
// moment it arrives: it comes over the same connection as the events, after every event
// published before it was read, so an event that arrives later is newer and applies on top.
export class SessionList {
  constructor() {
    this.sessions = new Map();
  }

  replace(sessions) {
    this.sessions = new Map(sessions.map((session) => [session.id, session]));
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

  // The oldest first, as the kernel lists them.
  ordered() {
    return [...this.sessions.values()].sort(
      (a, b) => a.created.localeCompare(b.created) || a.id.localeCompare(b.id),
    );
  }
}

export function stateLabel(session) {
  if (session.state === 'waiting' && session.waitingFor in WAITING_FOR) {
    return WAITING_FOR[session.waitingFor];
  }
  return STATES[session.state] ?? session.state;
}

// What a row shows: the session's name, its harness and place by their names when the
// kernel gave them, its state, and the model of its newest reply, or the one asked for
// before the first, as a person says it.
export function describe(session, names) {
  return {
    name: session.name,
    harness: names.harnesses.get(session.harness) ?? session.harness,
    place: names.places.get(session.place) ?? session.place,
    state: session.state,
    stateLabel: stateLabel(session),
    reason: session.reason ?? null,
    model: modelName(session.answered ?? session.model),
    warning: session.warning ?? null,
    ended: session.state === 'ended',
  };
}

// The row's tooltip: its state with the reason, and the warning of a model that answered
// in place of the one asked for.
export function rowTitle(shown) {
  const state = shown.reason ? `${shown.stateLabel}: ${shown.reason}` : shown.stateLabel;
  return shown.warning ? `${state}\n${shown.warning}` : state;
}

// The session to show: the one chosen before, while it is listed.
export function chosen(stored, list) {
  return stored !== null && list.get(stored) !== null ? stored : null;
}

// The models offered for a new session, one group per model source of the harness: its
// default model, which the kernel's settings choose, then each of its models. A source
// that cannot be used is disabled with its reason. The default source's default model
// is the one chosen first.
export function modelChoices({ sources, default: preferred }) {
  const groups = sources.map((source) => ({
    label: source.usable ? source.name : `${source.name} (${source.reason})`,
    disabled: !source.usable,
    choices: [
      { value: JSON.stringify({ source: source.id }), label: 'Default model' },
      ...source.models.map((model) => ({
        value: JSON.stringify({ source: source.id, model: model.id }),
        label: model.name,
      })),
    ],
  }));
  const usable = groups.filter((group) => !group.disabled);
  const first = groups[sources.findIndex((source) => source.id === preferred)];
  const group = first && !first.disabled ? first : usable[0];
  return { groups, chosen: group?.choices[0].value ?? null };
}

export function errorText(error) {
  return error.reason ? `${error.message}: ${error.reason}` : error.message;
}

export class Sidebar {
  // `onChoose` learns of the session to show on every drawing; `onPick` only when the
  // person, or a screen on their behalf, picks one.
  constructor({ kernel, root, storage, submissions = new Submissions(kernel, pageStorage(() => storage)), onChoose, onPick = () => {} }) {
    this.kernel = kernel;
    this.submissions = submissions;
    this.root = root;
    this.storage = storage;
    this.onChoose = onChoose;
    this.onPick = onPick;
    this.list = new SessionList();
    this.names = { harnesses: new Map(), places: new Map() };
    this.choice = storage.getItem(CHOSEN);
    this.loaded = false;
    this.synced = false;
    this.container = root.querySelector('#sessions');
    kernel.on('kernel.sessions.changed', (session) => this.changed(() => this.list.change(session)));
    kernel.on('kernel.sessions.removed', ({ id }) => this.changed(() => this.list.remove(id)));
    kernel.onReady(({ reload }) => (reload || !this.synced) && this.load());
    this.setUpCreating();
    this.setUpEnding();
  }

  // Read the sessions and the names of the harnesses and places, each applied as soon as
  // its answer comes: the list's answer is followed by the events published after it, so
  // it has to be in place before them. Until all three are read, every new connection
  // reads them again, even one that caught up through the events.
  async load() {
    this.synced = false;
    const reading = [
      this.kernel.call('kernel.sessions.list').then(({ sessions }) => {
        this.loaded = true;
        this.changed(() => this.list.replace(sessions));
      }),
      this.kernel.call('kernel.harnesses.list').then(({ harnesses }) => {
        this.harnesses = harnesses;
        this.changed(() => { this.names.harnesses = new Map(harnesses.map((h) => [h.id, h.name])); });
        this.refreshOpenHarnesses();
      }),
      this.loadPlaces(),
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
    this.container.replaceChildren(
      ...(sessions.length
        ? sessions.map((session) => this.row(session, session.id === current))
        : [this.emptyNote()]),
    );
    if (this.loaded) this.onChoose(current === null ? null : this.list.get(current));
  }

  emptyNote() {
    const note = document.createElement('p');
    note.className = 'empty';
    note.textContent = this.loaded ? 'No sessions yet' : 'Loading…';
    return note;
  }

  row(session, isCurrent) {
    const shown = describe(session, this.names);
    const row = element('div', 'row');
    row.dataset.id = session.id;
    row.classList.toggle('ended', shown.ended);
    if (isCurrent) row.setAttribute('aria-current', 'true');
    const main = element('button', 'row-main');
    main.type = 'button';
    main.title = rowTitle(shown);
    main.addEventListener('click', () => this.choose(session.id));
    const dot = element('span', 'dot');
    dot.dataset.state = shown.state;
    const state = element('span', 'state', shown.stateLabel);
    state.dataset.state = shown.state;
    const facts = element('span', 'row-facts');
    facts.append(state, element('span', 'harness', shown.harness), element('span', 'place', shown.place));
    if (shown.model !== null) {
      const model = element('span', 'model', shown.model);
      model.classList.toggle('warning', shown.warning !== null);
      facts.append(model);
    }
    main.append(dot, element('span', 'row-name', shown.name), facts);
    row.append(main, this.actions(session, shown));
    return row;
  }

  actions(session, shown) {
    const actions = element('span', 'row-actions');
    const action = shown.ended
      ? iconButton('remove', `Remove ${shown.name}`, () => this.remove(session))
      : iconButton('stop', `End ${shown.name}`, () => this.askToEnd(session));
    action.classList.add('danger');
    actions.append(action);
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
    button.append(icon('plus'));
    button.addEventListener('click', () => this.openCreating(dialog, form));
    form.querySelector('.cancel').addEventListener('click', () => dialog.close());
    form.querySelector('.dismiss-retry').addEventListener('click', () => {
      this.submissions.dismiss(START);
      this.drawCreating(form);
    });
    for (const name of ['harness', 'place']) {
      form.elements[name].addEventListener('change', () => this.loadModels(form));
    }
    const readWorkspace = () => {
      clearTimeout(this.workspaceTimer);
      this.workspaceReading = null;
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
      }, (session) => { if (session) this.choose(session.id); });
    } finally {
      this.creating = false;
      this.preparation.done('start', current);
      this.drawCreating(form);
    }
  }

  checkCreating() {
    return this.preparation.check();
  }

  async openCreating(dialog, form) {
    const select = form.elements.place;
    const opening = (this.opening ?? 0) + 1;
    this.opening = opening;
    this.workspaceChosen = false;
    this.workspaceReading = null;
    form.elements.workspace.value = 'folder';
    this.preparation.reset();
    fillHarnesses(form.elements.harness, this.harnesses);
    fill(select, placeChoices(this.places ?? []));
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
    const current = select.value;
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
    fillHarnesses(form.elements.harness, this.harnesses, selected);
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
    const request = this.workspaceFor({ place: place.value, folder: folder.value, pickedFolder: this.folders.selection() });
    const reading = this.workspaceReading;
    const current = this.preparation.watch('workspace', dialog, place.value);
    try {
      const worktree = await request;
      if (!this.workspaceChosen && this.workspaceReading === reading && !applyPlaceWorkspace(this.places, form)) {
        workspace.value = worktree ? 'worktree' : 'folder';
      }
    } finally {
      this.preparation.done('workspace', current);
    }
  }

  workspaceFor({ place, folder, pickedFolder }) {
    const params = { place, folder: pickedFolder ?? folder.trim() };
    if (!place || !params.folder) return Promise.resolve(false);
    const key = JSON.stringify(params);
    if (this.workspaceReading?.key !== key) {
      const request = this.kernel.call('kernel.sessions.workspaceOptions', params)
        .then(({ worktree }) => worktree, () => false);
      this.workspaceReading = { key, request };
    }
    return this.workspaceReading.request;
  }

  drawCreating(form) {
    const submission = this.submissions.pending(START);
    const pending = submission !== null;
    for (const field of form.querySelectorAll('input, select')) field.disabled = pending;
    const { harness, place } = form.elements;
    harness.disabled = pending || !harness.value;
    showWorkspaceTrust(form, pending ? submission.trustWorkspace : workspaceTrustFor(this.harnesses, harness.value));
    this.folders.draw();
    const button = form.querySelector('[type="submit"]');
    button.textContent = pending ? 'Retry start' : 'Start';
    button.disabled = this.creating || this.submissions.active(START) ||
      (!pending && (!harness.value || !place.value));
    form.querySelector('.dismiss-retry').hidden = !this.submissions.uncertain(START);
  }

  // Read the model sources of the chosen harness in the chosen place. A reading that
  // fails, or that a newer one overtook, leaves the field as it is, empty at first.
  async loadModels(form) {
    this.drawCreating(form);
    const select = form.elements.model;
    const { harness, place } = form.elements;
    const reading = (this.modelReading ?? 0) + 1;
    this.modelReading = reading;
    select.replaceChildren();
    if (!harness.value || !place.value) return;
    try {
      const list = await this.kernel.call('kernel.modelSources.list',
        { harness: harness.value, place: place.value });
      if (reading === this.modelReading) fillGroups(select, modelChoices(list));
    } catch {
      // Without the list the kernel's settings choose the source and the model.
    }
  }

  setUpEnding() {
    const dialog = document.getElementById('end-dialog');
    const form = dialog.querySelector('form');
    form.querySelector('.cancel').addEventListener('click', () => dialog.close());
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const id = this.ending;
      await this.submit(dialog, form, () => this.kernel.call('kernel.sessions.end', { id }), () => {});
    });
  }

  askToEnd(session) {
    const dialog = document.getElementById('end-dialog');
    this.ending = session.id;
    dialog.querySelector('#end-title').textContent = `End ${session.name}?`;
    dialog.querySelector('.note-text').textContent =
      'Its agent is stopped. The session stays in the list, ended, until it is removed.';
    showError(dialog.querySelector('form'), null);
    dialog.showModal();
  }

  async submit(dialog, form, request, done) {
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
      const result = await request();
      if (result !== null) dialog.close();
      done(result);
    } catch (error) {
      showError(form, errorText(error));
    } finally {
      button.disabled = false;
    }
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

function fillGroups(select, { groups, chosen: first }) {
  select.replaceChildren(
    ...groups.map(({ label, disabled, choices }) => {
      const group = document.createElement('optgroup');
      group.label = label;
      group.disabled = disabled;
      group.append(...choices.map(({ value, label: text }) => new Option(text, value)));
      return group;
    }),
  );
  if (first !== null) select.value = first;
}

function showError(form, text) {
  const error = form.querySelector(':scope > .error');
  error.hidden = text === null;
  error.textContent = text ?? '';
}
