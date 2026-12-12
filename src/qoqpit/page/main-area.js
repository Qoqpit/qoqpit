// The main area: the session's card, lit while the person works in it, under a quiet head naming the chosen session with the dot
// of its state, its mark, which opens Switch agent (session-switch.js), its state in words, or a pill when its agent is not signed in, and its wake (session-wake.js), where a
// click on the name renames it (session-name.js), with its sleep (session-sleep.js) and its views as the cockpit's one button with
// their menu, and the room for them;
// focus mode (focus-mode.js) follows its drawing. A view names the sections of the
// workspace it shows: the terminal (terminal.js) when the session's harness declares one or a terminal was opened beside it, as
// tabs (terminal-tabs.js), the chat (chat.js), or both, which a telephone, showing one thing at a time, does not offer; more
// come with `addView`. A plain terminal (plain-terminals.js) has its
// terminal alone: no chat. A sidebar tab's screen (screens.js) is shown in place of the session while its tab is chosen.

import { duration } from './chat-activity.js';
import { icon } from './icons.js';
import { Menu } from './menu.js';
import { markOf, markWords, sessionMark } from './session-mark.js';
import { NameField } from './session-name.js';
import { Sleeps } from './session-sleep.js';
import { Wakes } from './session-wake.js';
import { ariaKeys, hint, keysText } from './shortcut-keys.js';
import { errorText, FROM_CONVERSATION, stateLabel } from './sidebar.js';
import { NARROW } from './sidebar-frame.js';
import { hasTerminal } from './terminal.js';

const VIEWS_KEY = 'qoqpit.views';
const FALLBACKS = ['chat'];
const SECOND = 1000;

export function heading(session) {
  return session === null ? 'Choose a session' : session.name;
}

// The name's tooltip: that a click renames it, and whether Qoqpit took it from the
// conversation.
export function headingTitle(session) {
  return session?.namedBy === 'conversation' ? `${FROM_CONVERSATION}\nRename` : 'Rename';
}

// What the session's head menu says of its worktree: the branch, and once the session ended
// whether the worktree was kept and why.
export function worktreeDetails(session) {
  const tree = session?.worktree;
  if (!tree) return '';
  const branch = `Branch ${tree.branch}`;
  if (session.state !== 'ended' || !tree.reason) return branch;
  if (tree.removed) return `${branch} · ${tree.reason}`;
  return `${branch} · Worktree kept at ${tree.path} because ${tree.reason}`;
}

// The session's state in words beside its name, with how long it has worked while it works.
export function stateWords(session, now) {
  const words = stateLabel(session);
  const since = Date.parse(session.since);
  return session.state === 'working' && !Number.isNaN(since) ? `${words} · ${duration(now - since)}` : words;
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
// for it while it is available, else the chat, else the first, such as a plain terminal's.
export function viewOf(views, session, available) {
  const kept = session === null ? undefined : views[session.id];
  return [kept, ...FALLBACKS].find((id) => available.includes(id)) ?? available[0];
}

export class MainArea {
  constructor({ kernel, root, storage, chat, terminal, sleeps = new Sleeps({ kernel, describe: errorText }), switcher = null }) {
    this.title = root.querySelector('#title');
    this.mark = root.querySelector('#session-mark');
    this.naming = new NameField({ kernel, redraw: () => this.draw(), describe: errorText });
    this.title.addEventListener('click', () => this.rename());
    this.title.addEventListener('keydown', (event) => {
      if (event.code === 'Enter' || event.code === 'F2') this.rename();
    });
    this.dot = root.querySelector('#session-dot');
    this.asks = root.querySelector('#session-asks');
    this.stateText = root.querySelector('#session-state');
    this.stateTimer = null;
    this.wake = root.querySelector('#session-wake');
    this.wakes = new Wakes({ kernel, redraw: () => this.draw(), describe: errorText });
    this.sleepMark = root.querySelector('#session-sleep-mark');
    this.sleepControl = root.querySelector('#session-sleep');
    this.sleeps = sleeps;
    sleeps.onChange(() => this.draw());
    this.switcher = switcher;
    this.menuButton = root.querySelector('#session-menu');
    this.card = root.querySelector('.main');
    // Why: the card is lit while the person works in it, as the cockpit's pane is, and stays
    // so while one of its menus or dialogs has the focus.
    const follow = (event) => {
      if (!event.target.closest?.('dialog, .menu')) this.card.classList.toggle('focused', this.card.contains(event.target));
    };
    root.addEventListener('pointerdown', follow, true);
    root.addEventListener('focusin', follow);
    this.chatRoom = root.querySelector('#chat');
    this.workspace = root.querySelector('#workspace');
    this.switch = root.querySelector('#views');
    this.viewButton = document.createElement('button');
    this.viewButton.type = 'button';
    this.viewButton.className = 'icon view-button';
    this.viewButton.setAttribute('aria-haspopup', 'menu');
    this.viewButton.setAttribute('aria-expanded', 'false');
    this.viewButton.addEventListener('click', () => this.openViews());
    this.switch.append(this.viewButton);
    this.viewMenu = new Menu();
    this.viewMenu.node.classList.add('view-menu');
    this.shownViews = [];
    this.screen = root.querySelector('#screen');
    this.storage = storage;
    this.chat = chat;
    chat.openTerminal = () => this.openTerminal();
    this.terminal = terminal;
    this.session = null;
    this.harnesses = [];
    this.names = null;
    this.tab = null;
    this.current = null;
    this.handlers = [];
    this.choosers = [];
    this.room = root.querySelector('#terminal');
    this.narrow = matchMedia(NARROW);
    this.narrow.addEventListener('change', () => this.draw());
    this.views = [
      { id: 'terminal', label: 'Terminal', icon: 'terminal', available: (session, harnesses) => this.hasTerminal(session, harnesses), sections: [this.room] },
      { id: 'chat', label: 'Chat', icon: 'chat', available: (session) => !session?.plain, sections: [this.chatRoom] },
      { id: 'both', label: 'Chat and terminal', icon: 'split', wide: true, available: (session, harnesses) => !session?.plain && this.hasTerminal(session, harnesses), sections: [this.chatRoom, this.room] },
    ];
  }

  // Whether the session has a terminal to show: its agent's, or with tabs (terminal-tabs.js)
  // one opened beside it.
  hasTerminal(session, harnesses) {
    return this.terminal.has?.(session, harnesses) ?? hasTerminal(session, harnesses);
  }

  // Show the terminal of the session `id`: in the view kept for it when that shows it, beside
  // the chat when none was kept, else in the terminal view.
  showTerminal(id) {
    const kept = readViews(this.storage)[id];
    if (this.views.find((view) => view.id === kept)?.sections.includes(this.room)) return;
    keepView(this.storage, id, kept === undefined ? 'both' : 'terminal');
  }

  // Show the shown session's terminal beside its chat, or alone in a narrow window.
  openTerminal() {
    if (this.session === null) return;
    const offered = this.offered(this.session).map((view) => view.id);
    const view = offered.includes('both') ? 'both' : 'terminal';
    if (!offered.includes(view)) return;
    keepView(this.storage, this.session.id, view);
    this.draw();
  }

  // The views `session` is offered now: those it has, and in a narrow window only those
  // that are not `wide`, two sections side by side.
  offered(session) {
    return this.views.filter((view) => view.available(session, this.harnesses) && !(view.wide && this.narrow.matches));
  }

  // Offer one more view: `available(session, harnesses)` says whether the session has it,
  // `sections` are the workspace's sections it shows, `icon` names its button's icon in
  // icons.js, and `shown()`, when given, is called each time it becomes the view shown.
  addView(view) {
    this.views.push(view);
    this.draw();
  }

  // `handler` is called after each drawing.
  onChange(handler) {
    this.handlers.push(handler);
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

  // `handler` is called with each view chosen, by the person or by a move of the page.
  onChoose(handler) {
    this.choosers.push(handler);
  }

  choose(id) {
    keepView(this.storage, this.session.id, id);
    this.draw();
    for (const handler of this.choosers) handler(id);
  }

  draw() {
    const tab = this.tab !== null;
    this.naming.keep(() => this.drawTitle(tab));
    const mark = tab || this.session === null || this.names === null ? null : markOf(this.session, this.names);
    this.drawMark(mark);
    this.drawDot(tab || this.session?.plain ? null : this.session);
    this.drawState(tab || this.session?.plain ? null : this.session);
    this.wakes.drawButton(this.wake, tab || this.session?.plain ? null : this.session);
    this.sleeps.drawMark(this.sleepMark, tab ? null : this.session);
    this.sleeps.drawControl(this.sleepControl, tab ? null : this.session);
    this.switcher?.draw(tab ? null : this.session, mark);
    this.menuButton.hidden = tab || this.session === null;
    this.screen.hidden = !tab;
    this.workspace.hidden = tab;
    const available = this.offered(this.session);
    const id = viewOf(readViews(this.storage), this.session, available.map((view) => view.id));
    const view = available.find((each) => each.id === id);
    for (const section of new Set(this.views.flatMap((each) => each.sections))) {
      section.hidden = !view.sections.includes(section);
    }
    this.workspace.dataset.view = id;
    this.drawSwitch(!tab && available.length > 1 ? available : [], id);
    const terminal = this.hasTerminal(this.session, this.harnesses) ? this.session : null;
    const harness = this.harnesses.find((each) => each.id === this.session?.harness);
    this.terminal.show(terminal, !tab && view.sections.includes(this.room), this.harnesses);
    this.chat.terminalShown = !tab && view.sections.includes(this.room);
    this.chat.show(this.session?.plain ? null : this.session, !tab && view.sections.includes(this.chatRoom), harness?.capabilities, harness?.name);
    const current = tab ? null : view;
    if (current !== this.current) current?.shown?.();
    this.current = current;
    for (const handler of this.handlers) handler();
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

  // The dot of the session's state before its mark, its state in words, with its reason, for
  // its tooltip and hidden from a screen reader, which reads the words after the name; a
  // sleeping session shows Zzz in its place (session-sleep.js).
  drawDot(session) {
    this.dot.hidden = session === null || session.state === 'sleeping';
    if (this.dot.hidden) return;
    this.dot.dataset.state = session.state;
    const label = stateLabel(session);
    this.dot.title = session.reason ? `${label}: ${session.reason}` : label;
  }

  // The state in words after the name, told again each second while the session works; a
  // screen reader reads it, and not the dot. A session whose agent is not signed in says so
  // there as a pill instead, which stays in sight in the quiet head, with where to sign in for
  // its tooltip.
  drawState(session) {
    const signedOut = session?.state === 'waiting' && session.waitingFor === 'login';
    this.asks.hidden = !signedOut;
    this.asks.textContent = signedOut ? stateLabel(session) : '';
    this.asks.title = signedOut ? session.reason ?? '' : '';
    this.stateText.hidden = session === null || signedOut;
    this.stateText.textContent = session === null || signedOut ? '' : stateWords(session, Date.now());
    const ticking = session?.state === 'working';
    if (ticking && this.stateTimer === null) this.stateTimer = setInterval(() => this.drawState(this.tab !== null || this.session?.plain ? null : this.session), SECOND);
    if (!ticking && this.stateTimer !== null) {
      clearInterval(this.stateTimer);
      this.stateTimer = null;
    }
  }

  // The views as the cockpit's one button, with the icon of the view shown, its name and key
  // in the tooltip, which opens their menu.
  drawSwitch(views, current) {
    this.shownViews = views;
    this.switch.hidden = views.length === 0;
    if (views.length === 0) {
      this.viewMenu.close(false);
      return;
    }
    const view = views.find((each) => each.id === current);
    const button = this.viewButton;
    if (button.dataset.view !== view.id) button.replaceChildren(icon(view.icon ?? 'screen'), icon('chev-down'));
    button.dataset.view = view.id;
    button.setAttribute('aria-label', `View: ${view.label}`);
    hint(button, `${view.label} view`, view.id);
    button.title += '. Click to choose another';
    if (this.viewMenu.open) this.viewMenu.update(this.viewItems());
  }

  // The menu under the button, ending where it ends, as the cockpit's: each view with its
  // icon, name and key, the one shown checked and taking the focus.
  openViews() {
    const items = this.viewItems();
    this.viewMenu.show({ anchor: this.viewButton, label: 'View', items, end: true, focus: 'current' });
  }

  viewItems() {
    const shown = this.workspace.dataset.view;
    return this.shownViews.map((view) => ({
      label: view.label,
      icon: view.icon ?? 'screen',
      key: keysText(view.id) || null,
      keys: ariaKeys(view.id) || null,
      current: view.id === shown,
      action: () => this.choose(view.id),
    }));
  }
}
