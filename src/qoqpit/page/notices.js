// This device's notifications when a session starts waiting for the person (notice-rules.js),
// through what the browser itself gives: the Notification API, shown through the page's
// service worker (notice-worker.js) where there is one, as a telephone's browser needs. They
// are off until the person turns them on in Settings, Notifications, for this device, which
// is when the browser asks for its permission; the reasons are chosen there too. A wait is
// told once, by one page of the device, and only while no page of the device shows its
// session; the notification goes when the wait ends or a page shows the session, and a tap
// on it opens the session. Each page tells the device's others which session it shows while
// it is in view (a `BroadcastChannel`).

import { REASONS, Waits, firstTelling, keepChoice, noticeWords, readChoice } from './notice-rules.js';

export const NOTICES_PAGE = 'notifications';
const WORKER = 'notice-worker.js';
const CHANNEL = 'qoqpit.shown';
const TAG = 'qoqpit-wait:';
const LOCK = 'qoqpit.notices';
const ICON = 'app-icon-192.png';
const UNAVAILABLE = 'This browser cannot show notifications for this page. They need a secure address: https, or this computer itself.';
const BLOCKED = 'Notifications are blocked for this page in the browser\'s settings. Allow them there, then turn this on again.';

export class Notices {
  // `open(id)` shows the session `id`, as a tap on its notification asks.
  constructor({ storage, settings, open, scope = window }) {
    Object.assign(this, { storage, settings, open, scope });
    this.choice = readChoice(storage);
    this.waits = new Waits();
    this.live = new Set();
    this.shown = null;
    this.pageId = Math.random().toString(36).slice(2);
    this.others = new Map();
    this.plain = new Map();
    this.note = null;
    this.worker = null;
    const Channel = scope.BroadcastChannel;
    this.channel = Channel ? new Channel(CHANNEL) : null;
    this.channel?.addEventListener('message', (event) => this.heard(event.data ?? {}));
    this.channel?.postMessage({ ask: true });
    document.addEventListener('visibilitychange', () => this.tell());
    scope.addEventListener('pagehide', () => this.channel?.postMessage({ page: this.pageId, session: null }));
    scope.navigator.serviceWorker?.addEventListener('message', (event) => {
      if (typeof event.data?.open === 'string') this.open(event.data.open);
    });
    if (this.choice.on && this.permission() === 'granted') this.registration();
  }

  page() {
    return { id: NOTICES_PAGE, label: 'Notifications', icon: 'alarm', render: (body) => this.render(body) };
  }

  available() {
    return Boolean(this.scope.isSecureContext && this.scope.Notification);
  }

  permission() {
    return this.available() ? this.scope.Notification.permission : 'denied';
  }

  // The session this page shows, or null, after each drawing of the main area.
  showing(id) {
    if (id === this.shown) return;
    this.shown = id;
    this.tell();
  }

  // The sessions as the sidebar last drew them, after each change: the waits that began are
  // told, those that ended withdrawn.
  observe(sessions) {
    const { started, ended } = this.waits.observe(sessions.filter((each) => !each.plain));
    for (const wait of ended) {
      this.live.delete(wait.key);
      this.withdraw(wait.id, wait.key);
    }
    for (const wait of started) {
      this.live.add(wait.key);
      if (this.wanted(wait.kind) && !this.showsAnywhere(wait.id)) this.tellOnce(wait);
    }
  }

  // Tell the wait unless another page of the device told it already: the device's pages
  // take turns to look (`navigator.locks`, where the browser has it).
  tellOnce(wait) {
    const look = () => (firstTelling(this.storage, wait.key) ? this.notify(wait) : null);
    const locks = this.scope.navigator.locks;
    if (locks) locks.request(LOCK, look).catch(() => {});
    else look();
  }

  wanted(kind) {
    return this.choice.on && this.choice[kind] === true && this.permission() === 'granted';
  }

  inView() {
    return document.visibilityState === 'visible';
  }

  showsAnywhere(id) {
    return (this.inView() && this.shown === id) || [...this.others.values()].includes(id);
  }

  // Tell the device's other pages which session this one shows while in view; one shown
  // here needs its notification no more.
  tell() {
    const session = this.inView() ? this.shown : null;
    this.channel?.postMessage({ page: this.pageId, session });
    if (session !== null) this.withdraw(session);
  }

  heard(message) {
    if (message.ask) {
      this.tell();
      return;
    }
    if (typeof message.page !== 'string') return;
    if (typeof message.session === 'string') {
      this.others.set(message.page, message.session);
      this.withdraw(message.session);
    } else this.others.delete(message.page);
  }

  // The page's service worker, registered the first time it is needed; null where the
  // browser has none, which then shows a notification from the page itself.
  async registration() {
    const workers = this.scope.navigator.serviceWorker;
    if (!workers) return null;
    this.worker ??= workers.register(WORKER).then(() => workers.ready, () => null);
    return this.worker;
  }

  // Show the notification of a wait, unless it ended or its session was shown meanwhile;
  // one that ends while it is being shown is taken back.
  async notify({ id, name, kind, key }) {
    const { title, body } = noticeWords(name, kind);
    const options = { body, tag: TAG + id, icon: ICON, data: { session: id, key } };
    const registration = await this.registration();
    if (!this.live.has(key) || this.showsAnywhere(id)) return;
    if (registration !== null) {
      await registration.showNotification(title, options).catch(() => {});
      if (!this.live.has(key) || this.showsAnywhere(id)) this.withdraw(id, key);
      return;
    }
    let shown;
    try {
      shown = new this.scope.Notification(title, options);
    } catch {
      return;
    }
    shown.addEventListener('click', () => {
      this.scope.focus();
      this.open(id);
      shown.close();
    });
    this.plain.get(id)?.close();
    this.plain.set(id, shown);
  }

  // Take back the notification of the session `id`: of its wait `key`, or whichever it has.
  async withdraw(id, key = null) {
    const plain = this.plain.get(id);
    if (plain && (key === null || plain.data?.key === key)) {
      plain.close();
      this.plain.delete(id);
    }
    if (this.worker === null) return;
    const registration = await this.registration();
    const shown = (await registration?.getNotifications({ tag: TAG + id }).catch(() => [])) ?? [];
    for (const each of shown) if (key === null || each.data?.key === key) each.close();
  }

  render(body) {
    const about = element('p', 'set-about', 'Choose what this device tells you about when a session waits for you. Each device keeps its own choice.');
    const main = element('div', 'set-card notice-switch');
    const input = element('input', 'switch');
    input.type = 'checkbox';
    input.id = 'notice-on';
    input.setAttribute('role', 'switch');
    input.checked = this.choice.on && this.permission() === 'granted';
    input.disabled = !this.available();
    input.addEventListener('change', () => this.turn(input));
    const row = settingRow('Notify this device', 'Only when no open page shows the session.', input);
    this.note = element('p', 'set-error', '');
    this.note.setAttribute('role', 'status');
    this.note.hidden = true;
    row.append(this.note);
    main.append(row);
    if (!this.available()) this.say(UNAVAILABLE);
    else if (this.choice.on && this.permission() === 'denied') this.say(BLOCKED);
    const reasons = element('div', 'set-card notice-reasons');
    for (const reason of REASONS) {
      const box = element('input', 'notice-reason');
      box.type = 'checkbox';
      box.checked = this.choice[reason.id];
      box.addEventListener('change', () => this.keep({ [reason.id]: box.checked }));
      const line = settingRow(reason.label, reason.about ?? null, box, 'label');
      reasons.append(line);
    }
    body.append(about, main, element('h4', 'set-section', 'Tell me when'), reasons);
  }

  // Turn notifications on, which asks the browser's permission the first time, or off.
  async turn(input) {
    if (!input.checked) {
      this.keep({ on: false });
      this.say(null);
      return;
    }
    const asked = this.permission() === 'default' ? await this.scope.Notification.requestPermission() : this.permission();
    if (asked !== 'granted') {
      input.checked = false;
      this.keep({ on: false });
      this.say(BLOCKED);
      return;
    }
    this.keep({ on: true });
    this.say(null);
    this.registration();
  }

  keep(change) {
    this.choice = { ...this.choice, ...change };
    keepChoice(this.storage, this.choice);
    this.settings.saved();
  }

  say(text) {
    if (this.note === null) return;
    this.note.hidden = text === null;
    this.note.textContent = text ?? '';
  }
}

// A row of the settings' cards: its label over a muted line, its control at the end; as a
// `label`, a tap anywhere on it works its control.
function settingRow(label, about, control, tag = 'div') {
  const row = element(tag, 'set-row');
  const text = element('div', 'set-text');
  const line = element('div', 'set-label-line');
  const name = element(tag === 'label' ? 'span' : 'label', 'set-label', label);
  if (tag !== 'label') name.htmlFor = control.id;
  line.append(name);
  text.append(line);
  if (about !== null) text.append(element('p', '', about));
  const ctl = element('div', 'set-ctl');
  ctl.append(control);
  row.append(text, ctl);
  return row;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
