// Stand-ins for the browser's notifications, for the page tests of notices.js: the
// Notification API, whose permission the test sets and whose question it counts, and a
// service worker container whose registration keeps the notifications shown. A test reads
// `window.__notices` and can hide the page (`__notices.hide()`) or tap a notification.
(() => {
  const state = {
    permission: 'default',
    asked: 0,
    shown: [],
    closed: [],
    hidden: false,
    answer: 'granted',
  };
  class StandInNotification extends EventTarget {
    static get permission() { return state.permission; }

    static async requestPermission() {
      state.asked += 1;
      state.permission = state.answer;
      return state.permission;
    }

    constructor(title, options = {}) {
      super();
      Object.assign(this, { title, ...options });
      state.shown.push(this);
    }

    close() {
      state.closed.push(this);
    }
  }
  const registration = {
    async showNotification(title, options = {}) {
      const shown = new StandInNotification(title, options);
      shown.byWorker = true;
    },
    async getNotifications({ tag } = {}) {
      return state.shown.filter((each) => !state.closed.includes(each) && (tag === undefined || each.tag === tag));
    },
  };
  const container = new EventTarget();
  container.registered = [];
  container.register = async (url) => {
    container.registered.push(url);
    return registration;
  };
  container.ready = Promise.resolve(registration);
  window.Notification = StandInNotification;
  Object.defineProperty(navigator, 'serviceWorker', { value: container, configurable: true });
  Object.defineProperty(document, 'visibilityState', { get: () => (state.hidden ? 'hidden' : 'visible'), configurable: true });
  window.__notices = {
    state,
    open: () => state.shown.filter((each) => !state.closed.includes(each)).map((each) => ({ title: each.title, body: each.body, tag: each.tag, session: each.data?.session })),
    hide(hidden = true) {
      state.hidden = hidden;
      document.dispatchEvent(new Event('visibilitychange'));
    },
    tap(index = 0) {
      const shown = state.shown[index];
      container.dispatchEvent(new MessageEvent('message', { data: { open: shown.data.session } }));
    },
  };
})();
