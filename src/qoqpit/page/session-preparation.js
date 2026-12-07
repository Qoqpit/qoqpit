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
