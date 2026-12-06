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
