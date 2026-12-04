// The main area: the bar naming the chosen session, with the choice of its views, and the
// room for them. A view names the sections of the workspace it shows: the chat (chat.js),
// the terminal (terminal.js) when the session's harness declares one, or both; more come
// with `addView`.

import { hasTerminal } from './terminal.js';

const VIEWS_KEY = 'qoqpit.views';
const FALLBACKS = ['both', 'chat'];

export function heading(session) {
  return session === null ? 'Choose a session' : session.name;
}

// The view chosen for each session in this browser, by the session's id.
export function readViews(storage) {
  try {
    const views = JSON.parse(storage.getItem(VIEWS_KEY) ?? '{}');
    return views !== null && typeof views === 'object' && !Array.isArray(views) ? views : {};
  } catch {
    return {};
  }
}

export function keepView(storage, id, view) {
  storage.setItem(VIEWS_KEY, JSON.stringify({ ...readViews(storage), [id]: view }));
}

// The view a session is shown in, among the ids of those `available` to it: the one chosen
// for it while it is available, else both side by side, else the chat.
export function viewOf(views, session, available) {
  const kept = session === null ? undefined : views[session.id];
  return [kept, ...FALLBACKS].find((id) => available.includes(id)) ?? available[0];
}

export class MainArea {
  constructor({ root, storage, chat, terminal }) {
    this.title = root.querySelector('#title');
    this.chatRoom = root.querySelector('#chat');
    this.workspace = root.querySelector('#workspace');
    this.switch = root.querySelector('#views');
    this.storage = storage;
    this.chat = chat;
    this.terminal = terminal;
    this.session = null;
    this.harnesses = [];
    this.room = root.querySelector('#terminal');
    this.views = [
      { id: 'chat', label: 'Chat', available: () => true, sections: [this.chatRoom] },
      { id: 'terminal', label: 'Terminal', available: hasTerminal, sections: [this.room] },
      { id: 'both', label: 'Both', available: hasTerminal, sections: [this.chatRoom, this.room] },
    ];
  }

  // Offer one more view: `available(session, harnesses)` says whether the session has it,
  // and `sections` are the workspace's sections it shows.
  addView(view) {
    this.views.push(view);
    this.draw();
  }

  // Show `session`, or none for null; `harnesses` are the kernel's, with what each can do.
  show(session, harnesses = []) {
    this.session = session;
    this.harnesses = harnesses;
    this.title.textContent = heading(session);
    this.draw();
  }

  choose(id) {
    keepView(this.storage, this.session.id, id);
    this.draw();
  }

  draw() {
    const available = this.views.filter((view) => view.available(this.session, this.harnesses));
    const id = viewOf(readViews(this.storage), this.session, available.map((view) => view.id));
    const shown = available.find((view) => view.id === id).sections;
    for (const section of new Set(this.views.flatMap((view) => view.sections))) {
      section.hidden = !shown.includes(section);
    }
    this.workspace.dataset.view = id;
    this.drawSwitch(available.length > 1 ? available : [], id);
    const terminal = hasTerminal(this.session, this.harnesses) ? this.session : null;
    this.terminal.show(terminal, shown.includes(this.room));
    this.chat.show(this.session);
  }

  drawSwitch(views, current) {
    this.switch.hidden = views.length === 0;
    this.switch.replaceChildren(...views.map((view) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = view.label;
      button.setAttribute('role', 'radio');
      button.setAttribute('aria-checked', String(view.id === current));
      button.addEventListener('click', () => this.choose(view.id));
      return button;
    }));
  }
}
