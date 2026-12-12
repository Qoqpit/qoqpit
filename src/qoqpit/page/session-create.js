// The New session window: in its main part only the agent, the folder to work in, the
// kind of agent and the name, which starts with the kind's when both are given; the model,
// effort, place,
// permissions, auto-compact, worktree and PRoot are folded under Advanced, whose summary
// line names what the session will start with. Every field opens with Settings → Default
// sessions (the `kernel.sessions.*` settings and `kernel.sessionDefaults.list`); a change
// in the window applies to this session only. The folder offers the folders of the latest
// sessions, the last one filled in, and Browse. The functions above `SessionCreation` hold
// its logic and know nothing of the page.

import { FolderPicker } from './folder-picker.js';
import { icon } from './icons.js';
import { Menu } from './menu.js';
import { ModelField } from './model-field.js';
import { showFolderHelp, sessionName } from './new-session-form.js';
import { isPlainChoice } from './plain-terminals.js';
import { applyPlaceWorkspace, fill, fillHarnesses, newSession, placeChoices, SessionPreparation, showWorkspaceTrust, workspaceTrustFor } from './session-preparation.js';
import { StartFields } from './start-fields.js';

export const START = 'kernel.sessions.create';
const START_FAILED = 'Could not start the session.';
const RECENT = 6;

// The settings the window opens with, by the field they fill.
export const WINDOW_SETTINGS = {
  harness: 'kernel.sessions.harness',
  place: 'kernel.sessions.place',
  folder: 'kernel.sessions.folder',
  worktree: 'kernel.sessions.worktree',
  proot: 'kernel.sessions.proot',
};

// The folders of the latest sessions, the newest first, each once.
export function recentFolders(sessions, count = RECENT) {
  const newest = [...sessions].filter((session) => session.folder)
    .sort((a, b) => (b.created ?? '').localeCompare(a.created ?? ''));
  return [...new Set(newest.map((session) => session.folder))].slice(0, count);
}

// The folder the window opens with: the default of Settings, else the last session's.
export function startFolder(kept, recent) {
  return kept || recent[0] || '';
}

// The values of the window's settings in `store`, each its default while it is unread.
export function windowValues(store) {
  const value = (key, fallback) => store?.get(key)?.value ?? fallback;
  return {
    harness: value(WINDOW_SETTINGS.harness, ''),
    place: value(WINDOW_SETTINGS.place, ''),
    folder: value(WINDOW_SETTINGS.folder, ''),
    worktree: value(WINDOW_SETTINGS.worktree, 'repository'),
    proot: value(WINDOW_SETTINGS.proot, false) === true,
  };
}

export class SessionCreation {
  constructor({ sidebar, kernel, root, settings = null, openSettings = () => {} }) {
    this.sidebar = sidebar;
    this.kernel = kernel;
    this.settings = settings;
    this.submissions = sidebar.submissions;
    const dialog = root.querySelector('#create-dialog');
    this.dialog = dialog;
    const form = dialog.querySelector('form');
    this.form = form;
    this.folders = new FolderPicker(kernel, dialog, form);
    this.recent = new Menu(dialog);
    this.preparation = new SessionPreparation(kernel, form.querySelector('.creation-progress'));
    const recent = form.querySelector('.folder-recent');
    recent.append(icon('chev-down'));
    recent.addEventListener('click', () => this.showRecent(recent));
    form.querySelector('.open-defaults').addEventListener('click', () => openSettings());
    form.querySelector('.cancel').addEventListener('click', () => dialog.close());
    form.querySelector('.dismiss-retry').addEventListener('click', () => {
      this.submissions.dismiss(START);
      this.draw();
    });
    const defaults = () => this.sessionDefaults ?? Promise.resolve(null);
    this.models = new ModelField(kernel, form, () => sidebar.harnesses, defaults);
    this.start = new StartFields(form, { harnesses: () => sidebar.harnesses, model: () => this.models.chosen(), defaults });
    for (const field of [form.querySelector('.agent-cards'), form.elements.place, form.elements.runInProot]) {
      field.addEventListener('change', () => this.loadModels());
    }
    for (const field of [form.elements.place, form.elements.workspace, form.elements.runInProot]) {
      field.addEventListener('change', () => this.start.show());
    }
    const readWorkspace = () => {
      clearTimeout(this.workspaceTimer);
      this.workspaceReading = null;
      showFolderHelp(form);
      applyPlaceWorkspace(sidebar.places, form);
      this.workspaceTimer = setTimeout(() => this.loadWorkspace(), 200);
    };
    form.elements.folder.addEventListener('input', readWorkspace);
    form.elements.place.addEventListener('change', readWorkspace);
    form.elements.workspace.addEventListener('change', () => { this.workspaceChosen = true; });
    dialog.addEventListener('close', () => clearTimeout(this.workspaceTimer));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      await this.create();
    });
  }

  folderChoices() {
    return recentFolders(this.sidebar.list.sessions.values());
  }

  // The folders of the latest sessions and the default one, under the folder field.
  showRecent(anchor) {
    const kept = windowValues(this.settings).folder;
    const folders = [...new Set([kept, ...this.folderChoices()].filter(Boolean))];
    const current = this.form.elements.folder.value.trim();
    const items = folders.length === 0
      ? [{ text: 'No folders yet. Type a path or browse.' }]
      : folders.map((folder) => ({
          label: folder,
          icon: 'folder',
          description: folder === kept ? 'Default in Settings' : null,
          current: folder === current,
          action: () => {
            const field = this.form.elements.folder;
            field.value = folder;
            field.dispatchEvent(new Event('input', { bubbles: true }));
            field.focus();
          },
        }));
    this.recent.show({ anchor: anchor.closest('.folder-field'), label: 'Recent folders', items, fit: true });
  }

  async create() {
    const { dialog, form, sidebar } = this;
    if (isPlainChoice(form) && !this.submissions.pending(START)) return sidebar.plain.create(dialog, form);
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
          trustWorkspace: workspaceTrustFor(sidebar.harnesses, harness.value),
        }
      : null;
    if (values !== null) {
      const kind = values.kind ? form.querySelector('.kind-select .select-name').textContent : '';
      values.name = sessionName(kind, values.name);
    }
    const current = this.preparation.watch('start', dialog, (pending ?? values).place);
    showError(form, null);
    this.creating = true;
    try {
      await sidebar.submit(dialog, form, async () => {
        if (values !== null && applyPlaceWorkspace(sidebar.places, form)) {
          values.workspace = 'worktree';
        } else if (values !== null && !this.workspaceChosen) {
          values.workspace = await this.workspaceFor(values) ? 'worktree' : 'folder';
        }
        if (!dialog.open || opening !== this.opening) return null;
        return this.submissions.run(START, START, values === null ? null : newSession(values));
      }, (session) => {
        if (!session) return;
        sidebar.started = session.id;
        sidebar.choose(session.id);
      }, START_FAILED);
    } finally {
      this.creating = false;
      this.preparation.done('start', current);
      this.draw();
    }
  }

  check() { return this.preparation.check(); }

  // Open the window with the defaults of Settings, the place `place` chosen when given.
  async open(place = null) {
    const { dialog, form, sidebar } = this;
    const select = form.elements.place;
    const opening = (this.opening ?? 0) + 1;
    this.opening = opening;
    const kept = windowValues(this.settings);
    this.workspaceChosen = kept.worktree === 'never';
    this.workspaceReading = null;
    form.elements.workspace.value = 'folder';
    showFolderHelp(form);
    form.querySelector('details.advanced').open = false;
    this.preparation.reset();
    this.sessionDefaults = this.kernel.call('kernel.sessionDefaults.list').catch(() => null);
    this.start.reset();
    const pending = this.submissions.pending(START);
    fillHarnesses(form.querySelector('.agent-cards'), sidebar.harnesses, kept.harness);
    this.choosePlace(place ?? kept.place);
    if (pending === null && !form.elements.folder.value.trim()) {
      form.elements.folder.value = startFolder(kept.folder, this.folderChoices());
    }
    applyPlaceWorkspace(sidebar.places, form);
    form.elements.runInProot.checked = pending === null ? kept.proot : pending.runInProot === true;
    showError(form, pending ? 'The previous start is awaiting a result. Retry with its original settings.' : null);
    this.draw();
    dialog.showModal();
    this.loadModels();
    select.setAttribute('aria-busy', 'true');
    const refreshed = await sidebar.loadPlaces().then(() => true, () => false);
    if (this.opening !== opening) return;
    select.removeAttribute('aria-busy');
    if (!refreshed || !dialog.open) return;
    const current = select.value || place;
    this.choosePlace(current);
    this.draw();
    if (select.value !== current) this.loadModels();
    this.loadWorkspace();
  }

  // Offer the places again, `wanted` chosen while it can be reached.
  choosePlace(wanted) {
    const select = this.form.elements.place;
    const choices = placeChoices(this.sidebar.places ?? []);
    fill(select, choices);
    if (choices.some((choice) => choice.value === wanted && !choice.disabled)) select.value = wanted;
  }

  refreshHarnesses() {
    if (!this.dialog.open) return;
    const { form } = this;
    const selected = form.elements.harness.value;
    fillHarnesses(form.querySelector('.agent-cards'), this.sidebar.harnesses, selected || windowValues(this.settings).harness);
    this.draw();
    if (form.elements.harness.value !== selected) this.loadModels();
  }

  async loadWorkspace() {
    const { form } = this;
    const { workspace, place, folder } = form.elements;
    if (applyPlaceWorkspace(this.sidebar.places, form) || this.workspaceChosen) return this.start.show();
    if (!place.value || !folder.value.trim()) {
      workspace.value = 'folder';
      return this.start.show();
    }
    const typed = { place: place.value, folder: folder.value, pickedFolder: this.folders.selection() };
    const request = this.workspaceOptions(typed);
    const reading = this.workspaceReading;
    const current = this.preparation.watch('workspace', this.dialog, place.value);
    try {
      const { worktree, folder: full } = await request;
      if (!this.workspaceChosen && this.workspaceReading === reading && !applyPlaceWorkspace(this.sidebar.places, form)) {
        workspace.value = worktree ? 'worktree' : 'folder';
        showFolderHelp(form, typed.pickedFolder ?? typed.folder, full);
        this.start.show();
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

  draw() {
    const { form, sidebar } = this;
    const submission = this.submissions.pending(START);
    const pending = submission !== null;
    for (const field of form.querySelectorAll('input, select, textarea')) field.disabled = pending;
    const { harness, place } = form.elements;
    for (const card of form.querySelectorAll('[name="harness"]')) card.disabled = pending || !card.value;
    showWorkspaceTrust(form, pending ? submission.trustWorkspace : workspaceTrustFor(sidebar.harnesses, harness.value));
    sidebar.plain.drawForm(form);
    this.folders.draw();
    form.querySelector('.folder-recent').disabled = pending;
    const button = form.querySelector('[type="submit"]');
    button.textContent = pending ? 'Retry start' : 'Start session';
    button.disabled = this.creating || this.submissions.active(START) ||
      (!pending && (!harness.value || !place.value));
    form.querySelector('.dismiss-retry').hidden = !this.submissions.uncertain(START);
    this.start.show();
  }

  loadModels() {
    this.draw();
    return isPlainChoice(this.form) ? null : this.models.load();
  }
}

// Say under the title of `form` what went wrong, with `head` above it when given; null
// takes it away.
export function showError(form, text, head = null) {
  const error = form.querySelector(':scope > .error');
  error.hidden = text === null;
  const heading = error.querySelector('.error-head');
  if (heading !== null) {
    heading.hidden = head === null || text === null;
    heading.textContent = text === null ? '' : head ?? '';
  }
  (error.querySelector('.error-text') ?? error).textContent = text ?? '';
}
