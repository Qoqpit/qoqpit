import { PLAIN_CHOICE, PLAIN_LABEL } from './plain-terminals.js';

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
// their reason.
export function placeChoices(places) {
  const ordinaryFirst = [...places].sort((a, b) => Number(!!a.worktreeOnly) - Number(!!b.worktreeOnly));
  return ordinaryFirst.map((place) => ({
    value: place.id,
    label: place.reachable ? place.name : `${place.name} (${place.reason ?? 'unreachable'})`,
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

// The harnesses, then a plain terminal, which needs none: while the harnesses are read, the
// field waits for them, and with none it offers the plain terminal alone.
export function fillHarnesses(select, harnesses, selected = '') {
  const loading = harnesses === undefined;
  const choices = (harnesses ?? []).map((h) => ({ value: h.id, label: h.name }));
  fill(select, loading ? [{ value: '', label: 'Loading harnesses…' }] : [
    ...(choices.length ? choices : [{ value: '', label: 'No harnesses available', disabled: true }]),
    { value: PLAIN_CHOICE, label: PLAIN_LABEL },
  ]);
  if (choices.some((choice) => choice.value === selected) || (!loading && selected === PLAIN_CHOICE)) select.value = selected;
  if (loading) select.setAttribute('aria-busy', 'true');
  else select.removeAttribute('aria-busy');
}
