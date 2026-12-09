// The page's only way to the kernel: its public API, JSON-RPC 2.0 over the WebSocket,
// which also carries the events. When the kernel cannot be reached the client says so
// and connects again by itself, catching up through the events' sequence numbers.

export const UNREACHABLE = -1;
export const INPUT_UNCERTAIN = -32005;
const INTERNAL_ERROR = -32603;
const DELAYS = [250, 500, 1000, 2000];
const DEVICE = 'qoqpit.device';

export class RpcError extends Error {
  constructor(code, message, data) {
    super(message);
    this.code = code;
    this.data = data;
  }

  get reason() {
    return this.data?.reason ?? null;
  }
}

// The browser's storage, read anew each time so that other tabs' writes are seen, or
// where it cannot be read or written, this page's own: a value whose write did not reach
// the browser's storage is kept for the page, so that it works without storage.
export function pageStorage(open = () => window.localStorage) {
  const unsaved = new Map();
  let shared = null;
  try {
    shared = open();
  } catch {
    // Storage is off; the page keeps its values to itself.
  }
  const keep = (key, value, write) => {
    try {
      write(shared);
      unsaved.delete(key);
    } catch {
      unsaved.set(key, value);
    }
  };
  return {
    getItem: (key) => {
      if (unsaved.has(key)) return unsaved.get(key);
      try {
        return shared.getItem(key);
      } catch {
        return null;
      }
    },
    setItem: (key, value) => keep(key, String(value), (storage) => storage.setItem(key, value)),
    removeItem: (key) => keep(key, null, (storage) => storage.removeItem(key)),
  };
}

// A confirmed action keeps its parameters and key in this tab while its reply may be
// missing. A retry sends that same action, even if a form or draft has since changed.
export class Submissions {
  constructor(kernel, storage) {
    this.kernel = kernel;
    this.storage = storage;
    this.running = new Map();
  }

  saved(scope) {
    try {
      const saved = JSON.parse(this.storage.getItem(`qoqpit.submission.${scope}`) ?? 'null');
      return Array.isArray(saved) ? saved : saved === null ? [] : [saved];
    } catch {
      return [];
    }
  }

  pending(scope) {
    return this.saved(scope)[0]?.params ?? null;
  }

  next(scope) {
    const [saved] = this.saved(scope);
    return saved?.unstarted ? saved.params : null;
  }

  active(scope) {
    return this.running.has(scope);
  }

  uncertain(scope) {
    return this.saved(scope)[0]?.uncertain ?? false;
  }

  dismiss(scope) {
    if (!this.active(scope) && this.uncertain(scope)) this.updateHead(scope, null);
  }

  append(scope, params) {
    const submission = { params, key: randomId(), unstarted: true };
    this.keep(scope, [...this.saved(scope), submission]);
  }

  keep(scope, saved) {
    const key = `qoqpit.submission.${scope}`;
    if (saved.length === 0) this.storage.removeItem(key);
    else this.storage.setItem(key, JSON.stringify(saved.length === 1 ? saved[0] : saved));
  }

  // A reply settles only the first submission. Keep any sends made while it was in flight.
  updateHead(scope, submission) {
    const [, ...rest] = this.saved(scope);
    this.keep(scope, submission === null ? rest : [submission, ...rest]);
  }

  async run(scope, method, params) {
    const [saved, ...rest] = this.saved(scope);
    if (saved && params !== null && JSON.stringify(saved.params) !== JSON.stringify(params)) {
      throw new Error('Retry the previous submission before making another one.');
    }
    if (this.active(scope)) return this.running.get(scope);
    const submission = { ...(saved ?? { params, key: randomId() }), unstarted: false };
    this.keep(scope, [submission, ...rest]);
    const reply = this.call(scope, method, submission).finally(() => this.running.delete(scope));
    this.running.set(scope, reply);
    return reply;
  }

  async call(scope, method, submission) {
    try {
      const result = await this.kernel.call(method, { ...submission.params, operationKey: submission.key });
      if (method === 'kernel.sessions.create' && (result.startPending ?? (result.state === 'starting'))) {
        throw new RpcError(UNREACHABLE, 'The session is still starting. Try the same start again shortly.');
      }
      this.updateHead(scope, null);
      return result;
    } catch (error) {
      if (error.data?.operation === 'uncertain') this.updateHead(scope, { ...submission, uncertain: true });
      else if (error.code !== UNREACHABLE && error.code !== INTERNAL_ERROR) this.updateHead(scope, null);
      throw error;
    }
  }
}

// A random id of `length` bytes in hex, for operation keys and device ids.
export function randomId(length = 16) {
  return [...crypto.getRandomValues(new Uint8Array(length))].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

// This browser's id for its device settings, made once and kept in `storage`.
export function deviceId(storage) {
  let id = storage.getItem(DEVICE);
  if (id === null) {
    id = randomId(12);
    storage.setItem(DEVICE, id);
  }
  return id;
}

export function apiAddress(location) {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${location.host}/api/v1/ws`;
}

export class KernelClient {
  // `topics` are subscribed on every connection, with `device` when given, so that the
  // events meant for this device arrive too. `open` makes a WebSocket and `later` runs a
  // function after a delay; tests give their own.
  constructor({ url, topics, device = null, open = (address) => new WebSocket(address), later = (run, delay) => setTimeout(run, delay), delays = DELAYS }) {
    this.url = url;
    this.topics = topics;
    this.device = device;
    this.open = open;
    this.later = later;
    this.delays = delays;
    this.socket = null;
    this.status = 'connecting';
    this.sequence = null;
    this.run = null;
    this.attempt = 0;
    this.extra = new Set();
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    this.notificationHandlers = new Map();
    this.readyHandlers = [];
    this.statusHandlers = [];
  }

  // Events of `topic` go to `handler` with their payload.
  on(topic, handler) {
    if (!this.handlers.has(topic)) this.handlers.set(topic, []);
    this.handlers.get(topic).push(handler);
  }

  // Notifications of `method`, a stream that is not an event, such as a terminal's
  // output, go to `handler` with their params. They are not replayed after a new
  // connection: what asked for them asks again in its `onReady`.
  onNotification(method, handler) {
    if (!this.notificationHandlers.has(method)) this.notificationHandlers.set(method, []);
    this.notificationHandlers.get(method).push(handler);
  }

  // After every subscription, `handler` learns whether the client has to read the
  // current state again (`reload`): on the first connection, after a restart of the
  // kernel, and when the events missed are no longer kept. Otherwise they were replayed.
  onReady(handler) {
    this.readyHandlers.push(handler);
  }

  // `handler` learns the connection's status: connecting, connected or unreachable.
  onStatus(handler) {
    this.statusHandlers.push(handler);
  }

  start() {
    this.connect();
  }

  // Subscribe to `topics` besides the client's own, now and on every connection, for
  // parts that come and go, such as the plugins' screens. Their missed events are not
  // replayed: the ready handlers tell the parts to read again. Rejects with the kernel's
  // reason, such as an unknown topic, and then keeps none of them.
  async subscribe(topics) {
    const added = topics.filter((topic) => !this.topics.includes(topic) && !this.extra.has(topic));
    if (added.length === 0) return;
    if (this.status === 'connected') await this.call('kernel.subscribe', { topics: added });
    for (const topic of added) this.extra.add(topic);
  }

  call(method, params = {}) {
    if (this.socket === null || this.status !== 'connected') {
      return Promise.reject(new RpcError(UNREACHABLE, 'The kernel cannot be reached'));
    }
    const id = this.nextId++;
    const reply = new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
    try {
      this.socket.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }));
    } catch {
      const pending = this.pending.get(id);
      this.pending.delete(id);
      pending.reject(new RpcError(UNREACHABLE, 'The kernel cannot be reached'));
    }
    return reply;
  }

  connect() {
    const socket = this.open(this.url);
    this.socket = socket;
    socket.onopen = () => this.opened(socket);
    socket.onmessage = (message) => this.received(socket, message.data);
    socket.onclose = () => this.closed(socket);
  }

  async opened(socket) {
    if (socket !== this.socket) return;
    this.attempt = 0;
    this.setStatus('connected');
    const params = { topics: this.topics };
    if (this.device !== null) params.device = this.device;
    if (this.sequence !== null) Object.assign(params, { after: this.sequence, run: this.run });
    let subscription;
    try {
      subscription = await this.call('kernel.subscribe', params);
    } catch {
      return;
    }
    const reload = this.sequence === null || subscription.reload;
    this.run = subscription.run;
    if (reload) this.sequence = subscription.sequence;
    await this.subscribeExtra();
    for (const handler of this.readyHandlers) handler({ reload });
  }

  // The extra topics on a new connection; those the kernel no longer knows are dropped.
  async subscribeExtra() {
    while (this.extra.size > 0) {
      try {
        await this.call('kernel.subscribe', { topics: [...this.extra] });
        return;
      } catch (error) {
        const known = this.extra.size;
        for (const topic of error.data?.topics ?? []) this.extra.delete(topic);
        if (this.extra.size === known) return;
      }
    }
  }

  received(socket, text) {
    if (socket !== this.socket) return;
    const message = JSON.parse(text);
    if (message.method === 'kernel.event') {
      this.event(message.params);
      return;
    }
    if (message.method !== undefined) {
      for (const handler of this.notificationHandlers.get(message.method) ?? []) handler(message.params);
      return;
    }
    const waiting = this.pending.get(message.id);
    if (waiting === undefined) return;
    this.pending.delete(message.id);
    if ('error' in message) {
      const { code, message: text, data } = message.error;
      waiting.reject(new RpcError(code, text, data));
    } else {
      waiting.resolve(message.result);
    }
  }

  event({ topic, sequence, payload }) {
    if (this.sequence !== null && sequence <= this.sequence) return;
    this.sequence = sequence;
    for (const handler of this.handlers.get(topic) ?? []) handler(payload);
  }

  closed(socket) {
    if (socket !== this.socket) return;
    this.socket = null;
    const failure = new RpcError(UNREACHABLE, 'The kernel cannot be reached');
    for (const waiting of this.pending.values()) waiting.reject(failure);
    this.pending.clear();
    this.setStatus('unreachable');
    const delay = this.delays[Math.min(this.attempt, this.delays.length - 1)];
    this.attempt += 1;
    this.later(() => this.connect(), delay);
  }

  setStatus(status) {
    if (status === this.status) return;
    this.status = status;
    for (const handler of this.statusHandlers) handler(status);
  }
}
