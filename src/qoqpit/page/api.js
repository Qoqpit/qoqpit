// The page's only way to the kernel: its public API, JSON-RPC 2.0 over the WebSocket,
// which also carries the events. When the kernel cannot be reached the client says so
// and connects again by itself, catching up through the events' sequence numbers.

export const UNREACHABLE = -1;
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

// This browser's id for its device settings, made once and kept in `storage`.
export function deviceId(storage) {
  let id = storage.getItem(DEVICE);
  if (id === null) {
    id = [...crypto.getRandomValues(new Uint8Array(12))].map((byte) => byte.toString(16).padStart(2, '0')).join('');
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

  call(method, params = {}) {
    if (this.socket === null || this.status !== 'connected') {
      return Promise.reject(new RpcError(UNREACHABLE, 'The kernel cannot be reached'));
    }
    const id = this.nextId++;
    const reply = new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
    this.socket.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }));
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
    for (const handler of this.readyHandlers) handler({ reload });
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
