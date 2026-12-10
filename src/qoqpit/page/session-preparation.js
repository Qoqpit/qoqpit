import { icon } from './icons.js';
import { PLAIN_CHOICE, PLAIN_LABEL } from './plain-terminals.js';
import { markLetters } from './session-mark.js';

// Form values for starting a session. A browsed path is already the computer's path.
// The new session the form asks for. With the model list read, the form names every
// choice, its "Default" ones being the harness's own; without it, the kernel takes the
// harness's defaults for what the form does not name.
export function newSession({ harness, place, folder, name, model = '', workspace, runInProot, pickedFolder, trustWorkspace, ...start }) {
  const params = { harness, place, folder: pickedFolder ?? folder.trim() };
  if (trustWorkspace) params.trustWorkspace = true;
  if (name.trim() !== '') params.name = name.trim();
  if (model !== '') Object.assign(params, JSON.parse(model), { useDefaults: false });
  for (const field of ['effort', 'permissionMode', 'compact']) if (start[field]) params[field] = start[field];
  if (workspace === 'worktree') params.workspace = workspace;
  if (runInProot === 'on') params.runInProot = true;
  if (start.group) params.group = start.group;
  if (start.kind) params.kind = start.kind;
  return params;
}

export function workspaceTrustFor(harnesses, harness) {
  return harnesses?.find(({ id }) => id === harness)?.capabilities?.workspaceTrustOnStart === true;
}

export function showWorkspaceTrust(form, show) {
  const note = form.querySelector('.workspace-trust');
  const start = form.querySelector('[type="submit"]');
  note.hidden = !show;
  if (show) start.setAttribute('aria-describedby', note.id);
  else start.removeAttribute('aria-describedby');
}

export class SessionPreparation {
  constructor(kernel, status) {
    this.kernel = kernel;
    this.status = status;
    this.requests = new Map();
  }

  reset() {
    this.requests.clear();
    this.show(null);
  }

  watch(kind, dialog, place) {
    const request = { dialog, place, reading: false };
    this.requests.set(kind, request);
    return request;
  }

  current() {
    return this.requests.get('start') ?? this.requests.get('workspace');
  }

  done(kind, request) {
    if (this.requests.get(kind) !== request) return;
    if (this.current() === request) this.show(null);
    this.requests.delete(kind);
  }

  show(reason) {
    this.status.hidden = !reason;
    if (this.status.textContent !== (reason ?? '')) this.status.textContent = reason ?? '';
  }

  async check() {
    const request = this.current();
    if (!request?.dialog.open || request.reading || document.hidden) return;
    request.reading = true;
    try {
      const { places } = await this.kernel.call('kernel.terminals.list');
      if (this.current() === request && request.dialog.open) {
        this.show(places.find((place) => place.id === request.place)?.reason);
      }
    } catch {
      // The create request has its own outcome if the connection is lost.
    } finally {
      request.reading = false;
    }
  }
}

// The places offered for a new session: every place, the unreachable ones disabled with
// their reason, and those that cannot work on this computer saying so.
export function placeChoices(places) {
  const ordinaryFirst = [...places].sort((a, b) => Number(!!a.worktreeOnly) - Number(!!b.worktreeOnly));
  const why = (place) => (place.unavailable ? 'unavailable on this computer' : place.reason ?? 'unreachable');
  return ordinaryFirst.map((place) => ({
    value: place.id,
    label: place.reachable ? place.name : `${place.name} (${why(place)})`,
    disabled: !place.reachable,
  }));
}

export function applyPlaceWorkspace(places, form) {
  const { workspace, place, runInProot } = form.elements;
  const required = places?.some((choice) => choice.id === place.value && choice.worktreeOnly) ?? false;
  workspace.options[0].disabled = required;
  form.querySelector('.proot-option').hidden = required;
  if (required) {
    workspace.value = 'worktree';
    runInProot.checked = false;
  }
  return required;
}

export function fill(select, choices) {
  select.replaceChildren(
    ...choices.map(({ value, label, disabled }) => {
      const option = new Option(label, value);
      option.disabled = Boolean(disabled);
      return option;
    }),
  );
  const first = choices.find((choice) => !choice.disabled);
  if (first) select.value = first.value;
}

// The agents to choose from: the harnesses, each with its mark (its plugin's drawing, else
// the letters of its name), then a plain terminal, which needs none. While the harnesses
// are read, a card waits for them; with none, the plain terminal is offered alone.
export function harnessChoices(harnesses) {
  if (harnesses === undefined) return [{ value: '', label: 'Loading agents…', disabled: true }];
  const choices = harnesses.map((h) => ({ value: h.id, label: h.name, mark: h.mark ?? null }));
  return [
    ...(choices.length ? choices : [{ value: '', label: 'No agents available', disabled: true }]),
    { value: PLAIN_CHOICE, label: PLAIN_LABEL, about: 'A shell, no agent', terminal: true },
  ];
}

// The agents as cards in `cards`, a radio button named `harness` in each: `selected` stays
// chosen while it is offered, else the first offered one is.
export function fillHarnesses(cards, harnesses, selected = '') {
  const choices = harnessChoices(harnesses);
  const offered = choices.filter((choice) => !choice.disabled);
  const chosen = offered.some((choice) => choice.value === selected) ? selected : offered[0]?.value;
  cards.replaceChildren(...choices.map((choice) => agentCard(choice, !choice.disabled && choice.value === chosen)));
  if (harnesses === undefined) cards.setAttribute('aria-busy', 'true');
  else cards.removeAttribute('aria-busy');
}

function agentCard({ value, label, mark = null, about = null, terminal = false, disabled = false }, checked) {
  const card = document.createElement('label');
  card.className = 'agent-card';
  const radio = Object.assign(document.createElement('input'), { type: 'radio', name: 'harness', value, checked, disabled });
  const glyph = document.createElement('span');
  glyph.className = 'agent-glyph';
  glyph.setAttribute('aria-hidden', 'true');
  if (terminal) glyph.append(icon('terminal'));
  else if (mark !== null) glyph.style.maskImage = `url(${JSON.stringify(mark)})`;
  else if (!disabled) glyph.textContent = markLetters(label);
  glyph.classList.toggle('drawn', mark !== null);
  const name = document.createElement('span');
  name.className = 'agent-name';
  name.textContent = label;
  card.append(radio, glyph, name);
  if (about !== null) {
    const line = document.createElement('span');
    line.className = 'agent-about';
    line.textContent = about;
    card.append(line);
  }
  return card;
}
