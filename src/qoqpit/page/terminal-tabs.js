// A session's terminals as tabs in its terminal view: the agent's terminal first, then each
// plain terminal opened beside the session (plain-terminals.js), in the kernel's order, and
// a button that opens another. Each tab has a terminal view of its own (terminal.js), which
// keeps its screen, size and scroll and goes on watching while another tab is shown; the
// agent's tab carries the chat's icon and has no close button, a plain terminal's the
// terminal's, and a tab whose terminal printed since it was last shown carries a dot. The tab
// chosen is kept per session in this browser (`qoqpit.terminalTabs`); the tabs, their names
// and their order are the kernel's. The row is drawn while it has more than one tab or offers
// another; a plain terminal by itself has none. The functions above `TerminalTabs` hold its
// logic and know nothing of the page.

import { icon } from './icons.js';
import { offersBeside } from './plain-terminals.js';
import { NameField } from './session-name.js';
import { keyLabel } from './shortcut-keys.js';
import { errorText } from './sidebar.js';
import { OUTPUT, TerminalView, hasTerminal } from './terminal.js';

const TABS_KEY = 'qoqpit.terminalTabs';
const START = 'kernel.plainTerminals.start';
const END = 'kernel.plainTerminals.end';
const MOVES = { ArrowLeft: -1, ArrowRight: 1 };

// The tabs of `session`: { id, name, agent, entry }, where `entry` is what its terminal view
// shows. A plain terminal by itself is its one tab; `entries` are the sidebar's sessions and
// plain terminals.
export function tabsOf(session, entries, harnesses) {
  if (session === null) return [];
  if (session.plain) return [{ id: session.id, name: session.name, agent: false, entry: session }];
  const own = hasTerminal(session, harnesses) ? [{ id: session.id, name: session.name, agent: true, entry: session }] : [];
  const beside = entries
    .filter((entry) => entry.plain && entry.beside === session.id)
    .sort((a, b) => a.created.localeCompare(b.created) || a.id.localeCompare(b.id))
    .map((entry) => ({ id: entry.id, name: entry.name, agent: false, entry }));
  return [...own, ...beside];
}

// The tab chosen for each session in this browser, by the session's id.
export function readChosen(storage) {
  try {
    const kept = JSON.parse(storage.getItem(TABS_KEY) ?? '{}');
    return kept !== null && typeof kept === 'object' && !Array.isArray(kept) ? kept : {};
  } catch {
    return {};
  }
}

export function keepChosen(storage, session, tab) {
  storage.setItem(TABS_KEY, JSON.stringify({ ...readChosen(storage), [session]: tab }));
}

// The tab shown: the one kept while it is there, else the first.
export function chosenTab(tabs, kept) {
  return tabs.some((tab) => tab.id === kept) ? kept : tabs[0]?.id ?? null;
}

// The tab `step` places from `current`, round at either end.
export function tabAfter(tabs, current, step) {
  if (tabs.length === 0) return null;
  const at = tabs.findIndex((tab) => tab.id === current);
  return tabs[(at + step + tabs.length) % tabs.length].id;
}

// What closing a plain terminal says first, from `kernel.plainTerminals.busy`, or null when
// nothing runs in its shell and it closes at once.
export function closeQuestion(busy) {
  if (busy.busy === false) return null;
  if (busy.busy === null || busy.programs.length === 0) return 'Whether something still runs in it cannot be told.';
  const names = busy.programs;
  const listed = names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;
  return `${listed} still ${names.length === 1 ? 'runs' : 'run'} in it.`;
}

export class TerminalTabs {
  // `entries()` are the sidebar's sessions and plain terminals, `places()` the kernel's
  // places, `plain` the sidebar's plain terminals (plain-terminals.js), which ask before an
  // end and say what failed, and `copyOnDrag()` whether dragging copies (terminal-mouse.js).
  constructor({ kernel, root, storage, entries, places, plain, copyOnDrag }) {
    this.kernel = kernel;
    this.copyOnDrag = copyOnDrag;
    this.root = root;
    this.storage = storage;
    this.entries = entries;
    this.places = places;
    this.plain = plain;
    this.session = null;
    this.visible = false;
    this.harnesses = [];
    this.tabs = [];
    this.current = null;
    this.views = new Map();
    this.marked = new Set();
    this.naming = new NameField({ kernel, redraw: () => this.drawRow(), describe: errorText });
    this.row = element('div', 'terminal-tabs');
    this.row.setAttribute('role', 'tablist');
    this.row.setAttribute('aria-label', 'Terminals');
    this.list = element('div', 'terminal-tab-list');
    this.adder = element('button', 'terminal-tab-new');
    this.adder.type = 'button';
    this.adder.title = 'New terminal in this session\'s folder';
    this.adder.setAttribute('aria-label', this.adder.title);
    this.adder.append(icon('plus'));
    this.adder.addEventListener('click', () => this.openBeside());
    this.row.append(this.list, this.adder);
    this.panes = element('div', 'terminal-panes');
    root.append(this.row, this.panes);
    kernel.onNotification(OUTPUT, (output) => this.each((view) => view.output(output)));
    kernel.on('kernel.terminals.changed', (change) => this.each((view) => view.changed(change)));
    kernel.onReady(() => this.each((view) => view.watch()));
    kernel.onStatus((status) => status === 'unreachable' && this.each((view) => view.lost()));
  }

  each(act) {
    for (const { view } of this.views.values()) act(view);
  }

  // The shown tab's terminal, for the keys that give it the keyboard.
  get term() {
    return this.views.get(this.current)?.view.term ?? null;
  }

  // Whether `session` has a terminal to show: its agent's or one beside it.
  has(session, harnesses) {
    return session !== null && tabsOf(session, this.entries(), harnesses).length > 0;
  }

  // Show the terminals of `session`, or none for null, while `visible`.
  show(session, visible, harnesses = []) {
    if (session?.id !== this.session?.id) this.naming.id = null;
    this.session = session;
    this.visible = visible;
    this.harnesses = harnesses;
    this.tabs = session === null ? [] : tabsOf(session, this.entries(), harnesses);
    this.current = session === null ? null : chosenTab(this.tabs, readChosen(this.storage)[session.id]);
    const ids = new Set(this.tabs.map((tab) => tab.id));
    for (const [id, { view, pane }] of this.views) {
      if (ids.has(id)) continue;
      view.dispose();
      pane.remove();
      this.views.delete(id);
      this.marked.delete(id);
    }
    for (const tab of this.tabs) this.paneOf(tab);
    for (const tab of this.tabs) {
      const { view, pane } = this.views.get(tab.id);
      const displayed = tab.id === this.current;
      pane.hidden = !displayed;
      view.show(tab.entry, visible, visible && displayed);
    }
    if (visible) this.marked.delete(this.current);
    this.drawRow();
  }

  paneOf(tab) {
    if (this.views.has(tab.id)) return;
    const pane = element('div', 'terminal-pane');
    pane.id = `terminal-pane-${tab.id}`;
    pane.setAttribute('role', 'tabpanel');
    this.panes.append(pane);
    const printed = () => this.printed(tab.id);
    this.views.set(tab.id, { view: new TerminalView({ kernel: this.kernel, root: pane, events: false, printed, copyOnDrag: this.copyOnDrag }), pane });
  }

  printed(id) {
    if (id === this.current && this.visible) return;
    if (this.marked.has(id)) return;
    this.marked.add(id);
    this.drawRow();
  }

  // Show the tab `id` of the session shown, and give its terminal the keyboard when `focus`.
  choose(id, focus = false) {
    if (this.session === null || !this.tabs.some((tab) => tab.id === id)) return;
    keepChosen(this.storage, this.session.id, id);
    this.show(this.session, this.visible, this.harnesses);
    if (focus) this.term?.focus();
  }

  // The tab at `place` among the tabs, from a key; false when there is no such tab to show.
  choosePlace(place) {
    const tab = this.tabs[place - 1];
    if (!this.visible || this.tabs.length < 2 || tab === undefined) return false;
    this.choose(tab.id, true);
    return true;
  }

  // Show the tab `id` of `session` when it is next drawn, as for a new plain terminal.
  select(session, id) {
    keepChosen(this.storage, session, id);
  }

  async openBeside() {
    if (this.adder.disabled || this.session === null) return;
    const session = this.session;
    this.adder.disabled = true;
    try {
      const info = await this.kernel.call(START, { beside: session.id });
      this.plain.opened(info, true);
    } catch (error) {
      this.plain.say(`The terminal did not open: ${error.reason ?? error.message}`);
    } finally {
      this.adder.disabled = false;
    }
  }

  // Close a plain terminal's tab: at once when nothing runs in its shell, else after asking.
  async close(tab) {
    let question;
    try {
      question = closeQuestion(await this.kernel.call('kernel.plainTerminals.busy', { id: tab.id }));
    } catch {
      question = closeQuestion({ busy: null, programs: [] });
    }
    if (question !== null) {
      this.plain.askToEnd(tab.entry, question);
      return;
    }
    try {
      await this.kernel.call(END, { id: tab.id });
    } catch (error) {
      this.plain.say(`${tab.name} did not close: ${errorText(error)}`);
    }
  }

  drawRow() {
    this.adder.hidden = this.session === null || !offersBeside(this.session, this.places());
    const shown = this.tabs.length > 1 || (this.tabs.length > 0 && !this.adder.hidden);
    this.row.hidden = !shown;
    if (!shown) {
      this.naming.id = null;
      this.list.replaceChildren();
      return;
    }
    if (!this.tabs.some((tab) => tab.id === this.naming.id && !tab.agent)) this.naming.id = null;
    this.naming.keep(() => this.list.replaceChildren(...this.tabs.map((tab, index) => this.tabOf(tab, index))));
    // A row wider than its room scrolls; the chosen tab stays in sight.
    if (this.visible) this.list.querySelector('.chosen')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  tabOf(tab, index) {
    const chosen = tab.id === this.current;
    const node = element('div', 'terminal-tab');
    node.dataset.id = tab.id;
    if (chosen) node.classList.add('chosen');
    const renaming = this.naming.id === tab.id;
    const main = element(renaming ? 'div' : 'button', 'terminal-tab-main');
    if (renaming) {
      main.append(this.naming.input);
    } else {
      main.type = 'button';
      main.setAttribute('role', 'tab');
      main.setAttribute('aria-selected', String(chosen));
      main.setAttribute('aria-controls', `terminal-pane-${tab.id}`);
      main.tabIndex = chosen ? 0 : -1;
      main.title = this.tabTitle(tab, index);
      main.addEventListener('click', () => this.choose(tab.id, true));
      main.addEventListener('keydown', (event) => this.key(event, tab));
      if (!tab.agent) main.addEventListener('dblclick', () => this.naming.open(tab.entry));
      main.append(icon(tab.agent ? 'chat' : 'terminal'), element('span', 'terminal-tab-name', tab.name));
    }
    if (this.marked.has(tab.id)) {
      const dot = element('span', 'terminal-tab-printed');
      dot.title = 'Printed since you last looked';
      main.setAttribute('aria-description', 'printed since you last looked');
      main.append(dot);
    }
    node.append(main);
    if (!tab.agent && !renaming) {
      const close = element('button', 'terminal-tab-close');
      close.type = 'button';
      close.tabIndex = -1;
      close.title = `Close ${tab.name}`;
      close.setAttribute('aria-label', close.title);
      close.append(icon('close'));
      close.addEventListener('click', () => this.close(tab));
      node.append(close);
    }
    return node;
  }

  tabTitle(tab, index) {
    const keys = index < 9 ? keyLabel({ mods: 'alt', code: `Digit${index + 1}` }) : '';
    const name = keys ? `${tab.name} (${keys})` : tab.name;
    return tab.agent ? `${name}\nThe agent's terminal` : `${name}\nDouble-click or F2 to rename`;
  }

  // The keys on a focused tab: the arrows, Home and End move between the tabs, F2 renames a
  // plain terminal's and Delete closes it.
  key(event, tab) {
    let id = null;
    if (event.code in MOVES) id = tabAfter(this.tabs, tab.id, MOVES[event.code]);
    else if (event.code === 'Home') id = this.tabs[0].id;
    else if (event.code === 'End') id = this.tabs.at(-1).id;
    else if (event.code === 'F2' && !tab.agent) this.naming.open(tab.entry);
    else if (event.code === 'Delete' && !tab.agent) this.close(tab);
    else return;
    event.preventDefault();
    if (id === null) return;
    this.choose(id);
    this.list.querySelector(`[data-id="${CSS.escape(id)}"] [role="tab"]`)?.focus();
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
