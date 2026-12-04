// The page's side of the plugins' screens. Each screen runs in a sandboxed frame with no
// origin of its own: it cannot read or restyle the page, and its faults stay in it. It
// reaches the kernel only by its client module, whose requests the page passes on to the
// public API over a channel given to that frame alone, and it may ask the page for the
// few things in REQUESTS. The functions above `ScreenFrame` hold the rules and know
// nothing of the page.

export const REQUESTS = ['selectSession', 'openNote', 'showMessage'];
export const LIMITS = {
  inFlight: 32, // requests of one frame waiting for their answer
  name: 200, // characters of a method, topic or id
  topics: 20, // topics in one subscription
  text: 300, // characters of a short message
  tick: 1000, // milliseconds between the page's checks of its screens
  ping: 5000, // milliseconds between the questions whether a screen still answers
  answer: 10000, // milliseconds a screen has to answer before it is stopped
};
export const REFUSED = -32004;
const KERNEL_ONLY = new Set(['kernel.subscribe', 'kernel.unsubscribe']);

export function newToken(random = (bytes) => crypto.getRandomValues(bytes)) {
  return [...random(new Uint8Array(16))].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

// The frame's address: the screen's entry, with the token its client shows the page.
export function frameAddress(screen, token) {
  return `${screen.address}#qoqpit-${token}`;
}

function name(value) {
  return typeof value === 'string' && value !== '' && value.length <= LIMITS.name;
}

function plainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// Why the page does not pass a frame's message on, or null when it does.
export function refusal(message) {
  if (!plainObject(message) || !Number.isSafeInteger(message.id)) return 'Not a request';
  if (message.type === 'call') {
    if (!name(message.method)) return 'No method';
    if (KERNEL_ONLY.has(message.method)) return `${message.method} is the page's; use on(topic)`;
    if (message.params !== undefined && !plainObject(message.params)) return 'Params are not an object';
    return null;
  }
  if (message.type === 'subscribe') {
    const { topics } = message;
    const valid = Array.isArray(topics) && topics.length > 0 && topics.length <= LIMITS.topics;
    return valid && topics.every(name) ? null : 'No topics';
  }
  if (message.type === 'request') return requestRefusal(message.name, message.params);
  return 'Unknown request';
}

export function requestRefusal(request, params) {
  if (!REQUESTS.includes(request)) return `The page does not ${request}`;
  if (!plainObject(params)) return 'Params are not an object';
  if (request === 'showMessage') {
    const { text } = params;
    return typeof text === 'string' && text.trim() !== '' && text.length <= LIMITS.text
      ? null
      : `A message is text of at most ${LIMITS.text} characters`;
  }
  return name(params.id) ? null : 'No id';
}

export function refused(reason) {
  return { code: REFUSED, message: 'Refused by the page', data: { reason } };
}

// The error a request's answer throws to refuse it, with the reason the screen is told.
export function refusalError(reason) {
  return Object.assign(new Error('Refused by the page'), refused(reason));
}

// The names of the page's tokens: the custom properties its `:root` rules declare.
export function tokenNames(sheets) {
  const names = new Set();
  for (const sheet of sheets) {
    for (const rule of sheet.cssRules) {
      if (!rule.selectorText?.startsWith(':root')) continue;
      for (const property of rule.style) if (property.startsWith('--')) names.add(property);
    }
  }
  return [...names].sort();
}

// The theme a screen is given: its name and every token's current value.
export function themeOf(root, names, style) {
  const tokens = Object.fromEntries(names.map((token) => [token, style.getPropertyValue(token).trim()]));
  return { name: root.dataset.theme === 'dark' ? 'dark' : 'light', tokens };
}

// One screen in its frame. A frame that does not connect, or stops answering, is taken
// away, which stops it, and the screen can be loaded again.
export class ScreenFrame {
  constructor(host, screen) {
    this.host = host;
    this.screen = screen;
    this.port = null;
    this.waiting = 0;
    this.topics = new Set();
    this.ping = null;
    this.connecting = null;
    this.element = document.createElement('div');
    this.element.className = 'screen-frame';
    this.load();
  }

  load() {
    this.close();
    this.token = newToken();
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.referrerPolicy = 'no-referrer';
    frame.title = this.screen.title;
    frame.src = frameAddress(this.screen, this.token);
    this.frame = frame;
    this.element.replaceChildren(frame);
  }

  close() {
    this.port?.close();
    this.port = null;
    this.ping = null;
    this.connecting = null;
    this.topics.clear();
  }

  hello(source, token) {
    if (token !== this.token || source !== this.frame?.contentWindow) return;
    this.close();
    const channel = new MessageChannel();
    this.port = channel.port1;
    this.port.onmessage = ({ data }) => this.received(data);
    const { session, theme } = this.host;
    source.postMessage({ qoqpit: 'welcome', session, theme }, '*', [channel.port2]);
  }

  post(message) {
    this.port?.postMessage(message);
  }

  received(message) {
    if (message?.type === 'pong') {
      if (message.ping === this.ping?.number) this.ping.answered = true;
      return;
    }
    const reason = refusal(message);
    if (reason !== null) {
      if (Number.isSafeInteger(message?.id)) this.post({ type: 'reply', id: message.id, error: refused(reason) });
      return;
    }
    if (this.waiting >= LIMITS.inFlight) {
      this.post({ type: 'reply', id: message.id, error: refused('Too many requests at once') });
      return;
    }
    this.answer(message);
  }

  async answer(message) {
    const port = this.port;
    this.waiting += 1;
    let reply;
    try {
      reply = { result: (await this.host.handle(this, message)) ?? null };
    } catch (error) {
      reply = { error: { code: error.code ?? REFUSED, message: error.message, data: error.data ?? null } };
    } finally {
      this.waiting -= 1;
    }
    if (port === this.port) this.post({ type: 'reply', id: message.id, ...reply });
  }

  // Why the screen is to be stopped, or null: it did not connect to the page within
  // LIMITS.answer of the first check, or let a question whether it still answers, asked
  // at most every LIMITS.ping, go unanswered for LIMITS.answer.
  check(now) {
    if (this.frame === null) return null;
    if (this.port === null) {
      this.connecting ??= now;
      return now - this.connecting >= LIMITS.answer ? 'connect' : null;
    }
    if (this.ping?.answered === false) return now - this.ping.at >= LIMITS.answer ? 'answer' : null;
    if (this.ping !== null && now - this.ping.at < LIMITS.ping) return null;
    const number = (this.ping?.number ?? 0) + 1;
    this.ping = { number, at: now, answered: false };
    this.post({ type: 'ping', ping: number });
    return null;
  }

  stop(reason) {
    this.close();
    this.frame = null;
    const note = document.createElement('div');
    note.className = 'screen-stopped';
    const text = document.createElement('p');
    text.textContent = reason === 'connect'
      ? `${this.screen.title} did not connect to the page and was closed.`
      : `${this.screen.title} stopped responding and was closed.`;
    const again = document.createElement('button');
    again.type = 'button';
    again.textContent = 'Load it again';
    again.addEventListener('click', () => this.load());
    note.append(text, again);
    this.element.replaceChildren(note);
  }
}

// Every frame of the page, the channel to the kernel and to the page's own parts.
// `requests` holds the page's answer to each of REQUESTS it can make: a function of the
// params and the screen that asked, which throws to refuse.
export class ScreenHost {
  constructor({ kernel, requests, root = document.documentElement, window = globalThis, now = () => Date.now() }) {
    this.kernel = kernel;
    this.requests = requests;
    this.root = root;
    this.window = window;
    this.now = now;
    this.frames = new Set();
    this.listening = new Set();
    this.session = null;
    this.names = tokenNames(window.document.styleSheets);
    this.theme = this.readTheme();
    window.addEventListener('message', (event) => this.message(event));
    kernel.onReady(() => this.post({ type: 'ready' }));
    new MutationObserver(() => this.themeChanged()).observe(root, { attributeFilter: ['data-theme', 'data-text-size'] });
  }

  frame(screen) {
    const frame = new ScreenFrame(this, screen);
    this.frames.add(frame);
    return frame;
  }

  remove(frame) {
    frame.close();
    frame.element.remove();
    this.frames.delete(frame);
  }

  message({ source, data }) {
    if (data?.qoqpit !== 'hello' || source === null) return;
    for (const frame of this.frames) frame.hello(source, data.token);
  }

  post(message) {
    for (const frame of this.frames) frame.post(message);
  }

  setSession(session) {
    if (JSON.stringify(session) === JSON.stringify(this.session)) return;
    this.session = session;
    this.post({ type: 'context', session });
  }

  readTheme() {
    if (this.names.length === 0) this.names = tokenNames(this.window.document.styleSheets);
    return themeOf(this.root, this.names, this.window.getComputedStyle(this.root));
  }

  themeChanged() {
    this.theme = this.readTheme();
    this.post({ type: 'context', theme: this.theme });
  }

  // Stop every frame that did not connect or left the last check unanswered; skipped,
  // with the time counted anew, while the page is hidden and the browser holds back its
  // frames.
  check() {
    if (this.window.document.hidden) {
      for (const frame of this.frames) [frame.ping, frame.connecting] = [null, null];
      return;
    }
    for (const frame of this.frames) {
      const reason = frame.check(this.now());
      if (reason !== null) frame.stop(reason);
    }
  }

  handle(frame, message) {
    if (message.type === 'call') return this.kernel.call(message.method, message.params ?? {});
    if (message.type === 'subscribe') return this.subscribe(frame, message.topics);
    const answer = this.requests[message.name];
    if (answer === undefined) throw refusalError(`This page cannot ${message.name} yet`);
    return answer(message.params, frame.screen);
  }

  async subscribe(frame, topics) {
    await this.kernel.subscribe(topics);
    for (const topic of topics) {
      frame.topics.add(topic);
      if (this.listening.has(topic)) continue;
      this.listening.add(topic);
      this.kernel.on(topic, (payload) => {
        for (const each of this.frames) if (each.topics.has(topic)) each.post({ type: 'event', topic, payload });
      });
    }
  }
}
