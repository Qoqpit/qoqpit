// The main area: the bar naming the chosen session and its model, with the choice of its
// views, and the room for them. A view names the sections of the workspace it shows: the chat (chat.js),
// the terminal (terminal.js) when the session's harness declares one, or both; more come
// with `addView`. A sidebar tab's screen (screens.js) is shown in place of the session
// while its tab is chosen.

import { modelLine } from './model-name.js';
import { hasTerminal } from './terminal.js';

const VIEWS_KEY = 'qoqpit.views';
const FALLBACKS = ['both', 'chat'];

export function heading(session) {
  return session === null ? 'Choose a session' : session.name;
}

function worktreeDetails(session) {
  const tree = session?.worktree;
  if (!tree) return '';
  const branch = `Branch ${tree.branch}`;
  if (session.state !== 'ended' || !tree.reason) return branch;
  if (tree.removed) return `${branch} · ${tree.reason}`;
  return `${branch} · Worktree kept at ${tree.path} because ${tree.reason}`;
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
    this.model = root.querySelector('#session-model');
    this.worktree = root.querySelector('#worktree-details');
    this.chatRoom = root.querySelector('#chat');
    this.workspace = root.querySelector('#workspace');
    this.switch = root.querySelector('#views');
    this.screen = root.querySelector('#screen');
    this.storage = storage;
    this.chat = chat;
    this.terminal = terminal;
    this.session = null;
    this.harnesses = [];
    this.tab = null;
    this.current = null;
    this.room = root.querySelector('#terminal');
    this.views = [
      { id: 'chat', label: 'Chat', available: () => true, sections: [this.chatRoom] },
      { id: 'terminal', label: 'Terminal', available: hasTerminal, sections: [this.room] },
      { id: 'both', label: 'Both', available: hasTerminal, sections: [this.chatRoom, this.room] },
    ];
  }

  // Offer one more view: `available(session, harnesses)` says whether the session has it,
  // `sections` are the workspace's sections it shows, and `shown()`, when given, is called
  // each time it becomes the view shown.
  addView(view) {
    this.views.push(view);
    this.draw();
  }

  removeView(id) {
    this.views = this.views.filter((view) => view.id !== id);
    this.draw();
  }

  // Show `session`, or none for null; `harnesses` are the kernel's, with what each can do.
  show(session, harnesses = []) {
    this.session = session;
    this.harnesses = harnesses;
    this.draw();
  }

  // Show a sidebar tab's screen, { title }, in place of the session; null shows the
  // session again.
  showTab(tab) {
    this.tab = tab;
    this.draw();
  }

  choose(id) {
    keepView(this.storage, this.session.id, id);
    this.draw();
  }

  draw() {
    const tab = this.tab !== null;
    this.title.textContent = tab ? this.tab.title : heading(this.session);
    this.drawModel(tab ? null : modelLine(this.session));
    this.worktree.textContent = tab ? '' : worktreeDetails(this.session);
    this.worktree.hidden = !this.worktree.textContent;
    this.screen.hidden = !tab;
    this.workspace.hidden = tab;
    const available = this.views.filter((view) => view.available(this.session, this.harnesses));
    const id = viewOf(readViews(this.storage), this.session, available.map((view) => view.id));
    const view = available.find((each) => each.id === id);
    for (const section of new Set(this.views.flatMap((each) => each.sections))) {
      section.hidden = !view.sections.includes(section);
    }
    this.workspace.dataset.view = id;
    this.drawSwitch(!tab && available.length > 1 ? available : [], id);
    const terminal = hasTerminal(this.session, this.harnesses) ? this.session : null;
    const capabilities = this.harnesses.find((harness) => harness.id === this.session?.harness)?.capabilities;
    this.terminal.show(terminal, !tab && view.sections.includes(this.room));
    this.chat.show(this.session, !tab && view.sections.includes(this.chatRoom), capabilities);
    const current = tab ? null : view;
    if (current !== this.current) current?.shown?.();
    this.current = current;
  }

  // The session's model and effort, as quiet text beside its name.
  drawModel(line) {
    this.model.hidden = line === null;
    this.model.textContent = line?.text ?? '';
    this.model.title = line?.title ?? '';
    this.model.classList.toggle('warning', Boolean(line?.warning));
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
