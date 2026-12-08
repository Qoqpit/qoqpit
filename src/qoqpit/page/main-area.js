// The main area: the bar naming the chosen session with its mark, its model, its wake (session-wake.js) and its sleep (session-sleep.js),
// where a click on the name renames it (session-name.js), with the choice of its views, and the room for them. A view names the sections of the workspace it shows: the chat (chat.js),
// the terminal (terminal.js) when the session's harness declares one or a terminal was opened beside it, as tabs (terminal-tabs.js), or both; more come
// with `addView`. A plain terminal (plain-terminals.js) has its terminal alone: no chat. A sidebar tab's screen (screens.js) is shown in place of the session
// while its tab is chosen.

import { modelLine } from './model-name.js';
import { markOf, markWords, sessionMark } from './session-mark.js';
import { NameField } from './session-name.js';
import { Sleeps } from './session-sleep.js';
import { Wakes } from './session-wake.js';
import { hint } from './shortcut-keys.js';
import { errorText, FROM_CONVERSATION } from './sidebar.js';
import { hasTerminal } from './terminal.js';

const VIEWS_KEY = 'qoqpit.views';
const FALLBACKS = ['both', 'chat'];

export function heading(session) {
  return session === null ? 'Choose a session' : session.name;
}

// The name's tooltip: that a click renames it, and whether Qoqpit took it from the
// conversation.
export function headingTitle(session) {
  return session?.namedBy === 'conversation' ? `${FROM_CONVERSATION}\nRename` : 'Rename';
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
  constructor({ kernel, root, storage, chat, terminal, sleeps = new Sleeps({ kernel, describe: errorText }) }) {
    this.title = root.querySelector('#title');
    this.mark = root.querySelector('#session-mark');
    this.naming = new NameField({ kernel, redraw: () => this.draw(), describe: errorText });
    this.title.addEventListener('click', () => this.rename());
    this.title.addEventListener('keydown', (event) => {
      if (event.code === 'Enter' || event.code === 'F2') this.rename();
    });
    this.model = root.querySelector('#session-model');
    this.wake = root.querySelector('#session-wake');
    this.wakes = new Wakes({ kernel, redraw: () => this.draw(), describe: errorText });
    this.sleepMark = root.querySelector('#session-sleep-mark');
    this.sleepControl = root.querySelector('#session-sleep');
    this.sleeps = sleeps;
    sleeps.onChange(() => this.draw());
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
    this.names = null;
    this.tab = null;
    this.current = null;
    this.room = root.querySelector('#terminal');
    this.views = [
      { id: 'chat', label: 'Chat', available: (session) => !session?.plain, sections: [this.chatRoom] },
      { id: 'terminal', label: 'Terminal', available: (session, harnesses) => this.hasTerminal(session, harnesses), sections: [this.room] },
      { id: 'both', label: 'Both', available: (session, harnesses) => !session?.plain && this.hasTerminal(session, harnesses), sections: [this.chatRoom, this.room] },
    ];
  }

  // Whether the session has a terminal to show: its agent's, or with tabs (terminal-tabs.js)
  // one opened beside it.
  hasTerminal(session, harnesses) {
    return this.terminal.has?.(session, harnesses) ?? hasTerminal(session, harnesses);
  }

  // Show the terminal of the session `id`: in the view kept for it when that shows it, as
  // both side by side do when none was kept, else in the terminal view.
  showTerminal(id) {
    const kept = readViews(this.storage)[id];
    if (kept === undefined || this.views.find((view) => view.id === kept)?.sections.includes(this.room)) return;
    keepView(this.storage, id, 'terminal');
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

  // Show `session`, or none for null; `harnesses` are the kernel's, with what each can do,
  // and `names` the sidebar's, from which its mark is drawn (session-mark.js).
  show(session, harnesses = [], names = null) {
    this.session = session;
    this.harnesses = harnesses;
    this.names = names;
    this.draw();
  }

  // Show a sidebar tab's screen, { title }, in place of the session; null shows the
  // session again. A tab's `closed()`, when it has one, is called once another takes its
  // place.
  showTab(tab) {
    const before = this.tab;
    this.tab = tab;
    if (before !== tab) before?.closed?.();
    this.draw();
  }

  rename() {
    if (this.tab === null && this.session !== null) this.naming.open(this.session);
  }

  choose(id) {
    keepView(this.storage, this.session.id, id);
    this.draw();
  }

  draw() {
    const tab = this.tab !== null;
    this.naming.keep(() => this.drawTitle(tab));
    this.drawMark(tab || this.session === null || this.names === null ? null : markOf(this.session, this.names));
    this.drawModel(tab ? null : modelLine(this.session));
    this.wakes.drawButton(this.wake, tab || this.session?.plain ? null : this.session);
    this.sleeps.drawMark(this.sleepMark, tab ? null : this.session);
    this.sleeps.drawControl(this.sleepControl, tab ? null : this.session);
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
    const terminal = this.hasTerminal(this.session, this.harnesses) ? this.session : null;
    const capabilities = this.harnesses.find((harness) => harness.id === this.session?.harness)?.capabilities;
    this.terminal.show(terminal, !tab && view.sections.includes(this.room), this.harnesses);
    this.chat.show(this.session?.plain ? null : this.session, !tab && view.sections.includes(this.chatRoom), capabilities);
    const current = tab ? null : view;
    if (current !== this.current) current?.shown?.();
    this.current = current;
  }

  // The name, or the field renaming it; the field goes, keeping nothing, once its session is
  // no longer the one shown.
  drawTitle(tab) {
    const named = !tab && this.session !== null;
    if (this.naming.id !== (named ? this.session.id : null)) this.naming.id = null;
    const renaming = this.naming.id !== null;
    this.title.textContent = tab ? this.tab.title : heading(this.session);
    this.title.hidden = renaming;
    this.title.tabIndex = named ? 0 : -1;
    this.title.title = named ? headingTitle(this.session) : '';
    if (renaming) this.title.after(this.naming.input);
    else this.naming.input.remove();
  }

  // The session's mark, the same as its row's, before its name.
  drawMark(mark) {
    this.mark.hidden = mark === null;
    this.mark.replaceChildren(...(mark === null ? [] : [sessionMark(mark)]));
    this.mark.setAttribute('aria-label', mark === null ? '' : markWords(mark).join(', '));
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
      hint(button, view.label, view.id);
      button.setAttribute('role', 'radio');
      button.setAttribute('aria-checked', String(view.id === current));
      button.addEventListener('click', () => this.choose(view.id));
      return button;
    }));
  }
}
