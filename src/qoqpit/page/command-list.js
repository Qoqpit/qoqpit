// The list over the message field of what fits the word typed at the cursor, when that word
// starts with a sign: after `/` the commands and skills the session's agent takes, as its
// harness tells them (`kernel.sessions.commands`), after `$` the skills of an agent that
// takes skills after it, and after `#` the other sessions, whose name it puts into the text
// as the agents' messages name a session (`qoqpit-message send`). It floats above the field,
// over the chat, so that nothing in the chat changes its height. ↑ and ↓ move, Tab fills,
// Enter fills a highlighted row and otherwise sends, Esc closes it and keeps the text; a
// session is highlighted only once the arrows choose one. The functions above
// `CommandList` hold its logic and know nothing of the page.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { sessionMark } from './session-mark.js';
import { describe } from './session-row.js';

// How long the commands read for a session are used before they are read again.
export const FRESH = 30000;
const MOST_COMMANDS = 50;
const MOST_SESSIONS = 8;
const SECTIONS = { command: 'Commands', skill: 'Skills' };
export const MENU_TAG = 'Terminal menu';

// The word at the cursor that starts with a sign at the start of the text or after a space:
// its sign, what is typed after it up to the cursor, and where the word starts and ends;
// null when there is none, or text is selected.
export function wordAt(value, start, end) {
  if (start !== end) return null;
  const found = /(^|\s)([/#$])(\S*)$/.exec(value.slice(0, start));
  if (found === null) return null;
  const rest = /^\S*/.exec(value.slice(start))[0];
  return { sign: found[2], query: found[3], start: start - found[3].length - 1, end: start + rest.length };
}

// How well `name` fits `query`: from its start, from the start of its part after a plugin's
// colon (or of one of its words), anywhere in it, or not at all (3).
function fit(name, query, words) {
  const n = name.toLowerCase();
  if (n.startsWith(query)) return 0;
  if (words(n).some((word) => word.startsWith(query))) return 1;
  return n.includes(query) ? 2 : 3;
}

// The commands and skills that fit `query` after `sign`: after `$` only those taken after
// it; the commands before the skills, each the best fit first, then by name.
export function commandMatches(commands, query, sign) {
  const q = query.toLowerCase();
  const pool = sign === '$' ? commands.filter((each) => each.sign === '$') : commands;
  const afterColon = (name) => [name.slice(name.indexOf(':') + 1)];
  return pool.map((each) => [fit(each.name, q, afterColon), each])
    .filter(([rank]) => rank < 3)
    .sort(([a, one], [b, other]) => Number(one.kind === 'skill') - Number(other.kind === 'skill') || a - b || one.name.localeCompare(other.name))
    .slice(0, MOST_COMMANDS)
    .map(([, each]) => each);
}

// The sessions that fit `query`, in the order given, the best fit first.
export function mentionMatches(sessions, query) {
  const q = query.toLowerCase();
  const words = (name) => name.match(/[\p{L}\p{N}]+/gu) ?? [];
  return sessions.map((session) => [fit(session.name, q, words), session])
    .filter(([rank]) => rank < 3)
    .sort(([a], [b]) => a - b)
    .slice(0, MOST_SESSIONS)
    .map(([, session]) => session);
}

// The sessions a message can name: those not ended, but this one.
export function peersOf(sessions, own) {
  return sessions.filter((session) => session.id !== own && session.state !== 'ended');
}

// What choosing `session` puts into the text: its name in double quotes, as an agent's
// `qoqpit-message send` takes it, or its id where another session has the same name or the
// name holds a double quote; then a space.
export function mentionText(session, peers) {
  const same = peers.filter((each) => each.name === session.name).length;
  return same === 1 && !session.name.includes('"') ? `"${session.name}" ` : `${session.id} `;
}

// What a command or skill row puts into the text: its sign, its name and a space.
export const commandText = (command) => `${command.sign}${command.name} `;

// The text with the `word` replaced by `text`, and where the cursor goes: after it.
export function filled(value, word, text) {
  const before = value.slice(0, word.start);
  return { value: before + text + value.slice(word.end).replace(/^ /, ''), caret: before.length + text.length };
}

// The tag at the end of a command's row: that it opens a menu in the terminal, else that it
// is the agent's own, the plugin it came from, or a skill.
export function tagOf(command) {
  if (command.menu) return MENU_TAG;
  if (command.builtIn) return 'built-in';
  return command.plugin ?? command.kind;
}

// The rows in sections: Commands and Skills, or Sessions; empty sections left out.
export function sectionsOf(rows, sign) {
  if (sign === '#') return rows.length ? [{ head: 'Sessions', rows }] : [];
  return Object.entries(SECTIONS)
    .map(([kind, head]) => ({ head, rows: rows.filter((row) => row.kind === kind) }))
    .filter((section) => section.rows.length);
}

// A session's line in the list: its agent, its kind and its state, in words.
export function sessionLine(shown) {
  return [shown.harness, shown.mark.kind, shown.stateLabel].filter((part) => part).join(' · ');
}

export class CommandList {
  // `chat` is the chat (chat.js) with its message field; `sessions()` gives the sessions in
  // the person's order, `names()` the names of harnesses, places and kinds (sidebar.js).
  constructor({ kernel, chat, sessions = () => [], names = () => ({ harnesses: new Map(), places: new Map() }) }) {
    this.kernel = kernel;
    this.chat = chat;
    this.sessions = sessions;
    this.names = names;
    this.read = new Map();
    this.word = null;
    this.rows = [];
    this.pick = -1;
    this.dismissed = null;
    this.box = chat.box;
    this.node = element('div', 'suggest');
    this.node.id = 'command-list';
    this.node.hidden = true;
    this.node.setAttribute('role', 'listbox');
    this.node.addEventListener('pointerdown', (event) => event.preventDefault());
    this.status = element('p', 'visually-hidden');
    this.status.setAttribute('role', 'status');
    chat.compose.append(this.node, this.status);
    this.box.setAttribute('aria-autocomplete', 'list');
    this.box.setAttribute('aria-controls', this.node.id);
    for (const type of ['input', 'focus', 'keyup', 'pointerup']) this.box.addEventListener(type, () => this.update());
    this.box.addEventListener('blur', () => this.close());
    // Taken before the field's own keys, so that a key the list uses never sends or stops.
    chat.compose.addEventListener('keydown', (event) => this.key(event), true);
  }

  // The commands read for the session `id`, read again in the background once old.
  commandsOf(id) {
    const known = this.read.get(id);
    if (known === undefined || (!known.reading && Date.now() - known.at > FRESH)) this.readCommands(id, known);
    return known?.commands ?? [];
  }

  async readCommands(id, known) {
    const entry = { at: Date.now(), commands: known?.commands ?? [], reading: true };
    this.read.set(id, entry);
    try {
      ({ commands: entry.commands } = await this.kernel.call('kernel.sessions.commands', { id }));
    } catch {
      // The commands read before stay; the next word asks again.
      entry.at = 0;
    } finally {
      entry.reading = false;
    }
    const focused = this.box.ownerDocument.activeElement === this.box;
    if (focused && this.chat.session?.id === id) this.update();
  }

  // The word at the cursor and what fits it, drawn again.
  update() {
    const session = this.chat.session;
    const focused = this.box.ownerDocument.activeElement === this.box;
    let word = session && focused && !this.box.disabled ? wordAt(this.box.value, this.box.selectionStart, this.box.selectionEnd) : null;
    const commands = word && word.sign !== '#' ? this.commandsOf(session.id) : [];
    if (word?.sign === '$' && !commands.some((each) => each.sign === '$')) word = null;
    if (word === null) {
      this.dismissed = null;
      return this.close();
    }
    const key = `${session.id} ${word.start} ${word.sign}`;
    if (this.dismissed !== null && this.dismissed !== key) this.dismissed = null;
    const same = this.word?.key === key;
    this.word = { ...word, key, session };
    const peers = word.sign === '#' ? peersOf(this.sessions(), session.id) : [];
    this.peers = peers;
    const rows = this.dismissed === key ? [] : word.sign === '#' ? mentionMatches(peers, word.query) : commandMatches(commands, word.query, word.sign);
    const least = word.sign === '#' ? -1 : 0;
    const kept = same ? rows.indexOf(this.rows[this.pick]) : -1;
    this.rows = rows;
    this.pick = kept >= 0 ? kept : least;
    this.draw();
  }

  close() {
    this.word = null;
    this.rows = [];
    this.pick = -1;
    this.draw();
  }

  draw() {
    const { rows, word } = this;
    const opened = rows.length > 0;
    const was = !this.node.hidden;
    this.node.hidden = !opened;
    if (!opened) {
      this.node.replaceChildren();
      this.box.removeAttribute('aria-activedescendant');
      if (was) this.status.textContent = '';
      return;
    }
    const mention = word.sign === '#';
    this.node.setAttribute('aria-label', mention ? 'Sessions' : 'Commands and skills');
    let index = 0;
    const groups = sectionsOf(rows, word.sign).map((section, at) => {
      const head = element('div', 'suggest-head', section.head);
      head.id = `command-list-head-${at}`;
      const group = element('div', 'suggest-group');
      group.setAttribute('role', 'group');
      group.setAttribute('aria-labelledby', head.id);
      group.append(head, ...section.rows.map((row) => this.row(row, index++, mention)));
      return group;
    });
    this.node.replaceChildren(...groups, keysLine());
    const chosen = this.pick >= 0 ? this.node.querySelector(`#command-list-${this.pick}`) : null;
    if (chosen === null) this.box.removeAttribute('aria-activedescendant');
    else {
      this.box.setAttribute('aria-activedescendant', chosen.id);
      within(this.node, chosen);
    }
    const said = mention ? `${rows.length} sessions fit` : `${rows.length} commands and skills fit`;
    if (this.status.textContent !== said) this.status.textContent = said;
  }

  row(item, index, mention) {
    const row = element('div', 'suggest-row');
    row.id = `command-list-${index}`;
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', String(index === this.pick));
    row.addEventListener('click', () => this.choose(item));
    if (mention) {
      const shown = describe(item, this.names());
      const dot = element('span', 'dot');
      dot.dataset.state = item.state;
      const line = sessionLine(shown);
      row.title = line;
      row.append(dot, sessionMark(shown.mark), element('span', 'name', item.name), element('span', 'desc', line));
      return row;
    }
    const tag = tagOf(item);
    const end = element('span', `tag${item.menu ? ' opens-menu' : ''}`);
    if (item.menu) end.append(icon('terminal'));
    end.append(tag);
    row.title = item.description;
    row.append(element('span', 'cmd', item.sign + item.name), element('span', 'desc', item.description), end);
    return row;
  }

  // Put the row's text in place of the word, the cursor after it, as typed.
  choose(item) {
    const word = this.word;
    if (word === null) return;
    const text = word.sign === '#' ? mentionText(item, this.peers) : commandText(item);
    const { value, caret } = filled(this.box.value, word, text);
    this.box.value = value;
    this.box.setSelectionRange(caret, caret);
    this.box.focus();
    this.box.dispatchEvent(new Event('input', { bubbles: true }));
  }

  key(event) {
    if (event.target !== this.box || event.isComposing || event.keyCode === 229) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    this.update();
    const { rows, word } = this;
    if (rows.length === 0) return;
    const enter = event.code === 'Enter' || event.code === 'NumpadEnter' || (event.code === '' && event.key === 'Enter');
    if ((event.code === 'ArrowDown' || event.code === 'ArrowUp') && !event.shiftKey) {
      const down = event.code === 'ArrowDown';
      this.pick = this.pick < 0 ? (down ? 0 : rows.length - 1) : (this.pick + (down ? 1 : rows.length - 1)) % rows.length;
      this.draw();
    } else if (event.code === 'Escape' && !event.shiftKey) {
      this.dismissed = word.key;
      this.update();
    } else if (event.code === 'Tab' && !event.shiftKey) {
      this.choose(rows[Math.max(0, this.pick)]);
    } else if (enter && !event.shiftKey && this.pick >= 0 && !this.typedWhole(rows[this.pick])) {
      this.choose(rows[this.pick]);
    } else {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  }

  // Whether the word already is the highlighted command, so that Enter sends it.
  typedWhole(item) {
    const typed = this.box.value.slice(this.word.start, this.word.end);
    return this.word.sign !== '#' && typed === item.sign + item.name;
  }
}

// The keys under the list, for a person with a keyboard.
function keysLine() {
  const line = element('div', 'suggest-keys');
  line.setAttribute('aria-hidden', 'true');
  const cap = (text) => element('kbd', '', text);
  line.append(cap('↑'), cap('↓'), 'choose ·', cap('Tab'), 'or', cap('↵'), 'insert ·', cap('Esc'), 'close');
  return line;
}

// Scroll the list so that `row` shows, without moving anything around it.
function within(list, row) {
  const top = row.offsetTop;
  if (top < list.scrollTop) list.scrollTop = top;
  else if (top + row.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTop = top + row.offsetHeight - list.clientHeight;
}
