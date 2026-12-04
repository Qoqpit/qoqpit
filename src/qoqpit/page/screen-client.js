// The client a plugin's screen imports: its only way to the kernel and to the page.
//
//   import { connect } from '/screen-client.js';
//   const qoqpit = await connect();
//   const { sessions } = await qoqpit.call('kernel.sessions.list');
//
// A screen runs in a sandboxed frame with no origin of its own, so the kernel refuses
// its requests; the page passes them on, over a channel only this frame holds. The
// client also gives the screen the chosen session and the page's theme with its tokens,
// applied to the screen's document, and tells it of their changes.

const TOKEN = /^#qoqpit-([0-9a-f]{32})$/;

export class ScreenError extends Error {
  constructor({ code, message, data }) {
    super(message);
    this.code = code;
    this.data = data;
  }

  get reason() {
    return this.data?.reason ?? null;
  }
}

// The token the page gave this frame in its address, or null.
export function tokenOf(hash) {
  return TOKEN.exec(hash)?.[1] ?? null;
}

// Give `root`, the screen's document element, the page's theme: its name, the colour
// scheme of form controls, and every token as a custom property of the same name.
export function applyTheme(root, theme) {
  root.dataset.theme = theme.name;
  root.style.colorScheme = theme.name;
  for (const [name, value] of Object.entries(theme.tokens)) {
    if (name.startsWith('--')) root.style.setProperty(name, value);
  }
}

export class ScreenClient {
  constructor(port, { session, theme }, root = document.documentElement) {
    this.port = port;
    this.root = root;
    this.session = session;
    this.theme = theme;
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    this.sessionHandlers = [];
    this.themeHandlers = [];
    this.readyHandlers = [];
    port.onmessage = ({ data }) => this.received(data);
    applyTheme(root, theme);
  }

  // Call a method of the public API, as the page would; rejects with a ScreenError.
  call(method, params = {}) {
    return this.send({ type: 'call', method, params });
  }

  // Events of `topic` go to `handler` with their payload; resolves once subscribed.
  async on(topic, handler) {
    if (!this.handlers.has(topic)) {
      await this.send({ type: 'subscribe', topics: [topic] });
      if (!this.handlers.has(topic)) this.handlers.set(topic, []);
    }
    this.handlers.get(topic).push(handler);
  }

  // `handler` learns of the chosen session, a session record or null, when it changes.
  onSession(handler) {
    this.sessionHandlers.push(handler);
  }

  // `handler` learns of the page's theme ({ name, tokens }) when it changes; the client
  // has already applied it.
  onTheme(handler) {
    this.themeHandlers.push(handler);
  }

  // `handler` is called after the page connected to the kernel again: events may have
  // been missed, so read the current state again.
  onReady(handler) {
    this.readyHandlers.push(handler);
  }

  // The requests a screen may make of the page, and no others.
  selectSession(id) {
    return this.send({ type: 'request', name: 'selectSession', params: { id } });
  }

  openNote(id) {
    return this.send({ type: 'request', name: 'openNote', params: { id } });
  }

  showMessage(text) {
    return this.send({ type: 'request', name: 'showMessage', params: { text } });
  }

  send(message) {
    const id = this.nextId++;
    const reply = new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
    this.port.postMessage({ ...message, id });
    return reply;
  }

  received(message) {
    if (message.type === 'reply') this.replied(message);
    else if (message.type === 'event') this.handlers.get(message.topic)?.forEach((h) => h(message.payload));
    else if (message.type === 'ping') this.port.postMessage({ type: 'pong', ping: message.ping });
    else if (message.type === 'ready') this.readyHandlers.forEach((h) => h());
    else if (message.type === 'context') this.context(message);
  }

  replied({ id, result, error }) {
    const waiting = this.pending.get(id);
    if (waiting === undefined) return;
    this.pending.delete(id);
    if (error) waiting.reject(new ScreenError(error));
    else waiting.resolve(result);
  }

  context({ session, theme }) {
    if (session !== undefined) {
      this.session = session;
      this.sessionHandlers.forEach((h) => h(session));
    }
    if (theme !== undefined) {
      this.theme = theme;
      applyTheme(this.root, theme);
      this.themeHandlers.forEach((h) => h(theme));
    }
  }
}

// Connect to the page that shows this screen; rejects when the screen is not shown by
// the page, or the page does not answer in `timeout` milliseconds.
export function connect({ timeout = 10000 } = {}) {
  const token = tokenOf(location.hash);
  if (token === null || window.parent === window) {
    return Promise.reject(new Error('This screen is shown only in the page of Qoqpit'));
  }
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('The page did not answer')), timeout);
    addEventListener('message', function welcome(event) {
      if (event.source !== window.parent || event.data?.qoqpit !== 'welcome' || !event.ports[0]) return;
      removeEventListener('message', welcome);
      clearTimeout(timer);
      resolve(new ScreenClient(event.ports[0], event.data));
    });
    window.parent.postMessage({ qoqpit: 'hello', token }, '*');
  });
}
