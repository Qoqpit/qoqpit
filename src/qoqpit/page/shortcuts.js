// The keyboard shortcuts at work: the keys of shortcut-keys.js acting on the page's parts,
// the places shown by the session names while their key is held, the session alone
// without the sidebar, the terminal alone, Open a file… of the Files panel, focus mode,
// and the Keyboard shortcuts page of the settings, which lists every key as the keyboard
// in use shows it.

import { icon } from './icons.js';
import { keepView } from './main-area.js';
import {
  SHORTCUTS,
  actsIn,
  hint,
  isMac,
  keyParts,
  lastAnswer,
  nextView,
  placeHeld,
  placeModifier,
  readLayout,
  shortcutOf,
  useKeyboard,
} from './shortcut-keys.js';

const FIELDS = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';
const VIEWS = ['chat', 'terminal', 'both', 'note'];
const MODIFIERS = ['Alt', 'Control', 'Meta', 'Shift'];

export class Shortcuts {
  // The parts the keys act on: the sidebar, the main area with its chat and terminal, the
  // Files panel, the voice, the settings window and focus mode (focus-mode.js).
  constructor({ root, sidebar, frame, main, chat, files, voice, settings, focus }) {
    this.root = root;
    this.files = files;
    this.frame = frame;
    this.focus = focus;
    this.sidebar = sidebar;
    this.main = main;
    this.chat = chat;
    this.voice = voice;
    this.settings = settings;
    this.full = null;
    this.readBefore = null;
    this.build();
    frame.onChange(() => this.label());
    window.addEventListener('keydown', (event) => this.key(event), true);
    window.addEventListener('keyup', (event) => this.showPlaces(placeHeld(event) && !placeModifier(event)), true);
    window.addEventListener('blur', () => this.showPlaces(false));
    document.addEventListener('visibilitychange', () => this.showPlaces(false));
    readLayout().then((map) => map && this.relabel(map));
  }

  build() {
    this.sideButton = iconButton('sidebar', () => this.toggleAlone());
    this.sideButton.classList.add('sidebar-toggle');
    this.fullButton = iconButton('collapse', () => this.toggleFull());
    this.fullButton.classList.add('terminal-leave');
    this.main.room.append(this.fullButton);
    this.label();
  }

  // The tooltips of the controls with a key, drawn again once the layout is known.
  label() {
    hint(this.root.querySelector('#new-session'), 'New session', 'create');
    hint(this.root.querySelector('#open-settings'), 'Settings', 'settings');
    hint(this.chat.box, 'Message', 'box');
    const { collapsed } = this.frame;
    // Why: the button stays where the sidebar was, at the end of its top while it is shown and
    // at the start of the session's head while it is not.
    const focused = document.activeElement === this.sideButton;
    if (collapsed) this.root.querySelector('.bar').prepend(this.sideButton);
    else this.root.querySelector('.side-top').append(this.sideButton);
    if (focused) this.sideButton.focus();
    const side = collapsed ? 'Show the sidebar' : 'Hide the sidebar';
    hint(this.sideButton, side, 'alone');
    this.sideButton.setAttribute('aria-label', side);
    this.sideButton.setAttribute('aria-pressed', String(collapsed));
    hint(this.fullButton, 'Show everything again', 'full');
    this.fullButton.setAttribute('aria-label', 'Show everything again');
  }

  relabel(map) {
    useKeyboard(isMac(), map);
    this.label();
    this.sidebar.draw();
    this.main.draw();
    this.files.search.label();
    this.voice.draw();
  }

  // Where a key was pressed: the message field, the terminal, another field, the settings
  // window, another window, or the page.
  where(target) {
    const dialog = document.querySelector('dialog[open]');
    const field = Boolean(target.closest?.(FIELDS));
    if (dialog !== null) return dialog === this.settings.dialog && !field ? 'settings' : 'window';
    if (target === this.chat.box) return 'box';
    if (target.closest?.('.xterm')) return 'terminal';
    return field ? 'field' : 'page';
  }

  key(event) {
    // Why: the voice stops reading at any key, the modifier of the reading key's too, so
    // what was read before it was pressed is kept here.
    if (MODIFIERS.includes(event.key)) this.readBefore = this.voice.reader.key;
    this.showPlaces(placeModifier(event) || (this.root.dataset.places === 'shown' && placeHeld(event)));
    const shortcut = shortcutOf(event);
    if (shortcut === null || !actsIn(shortcut, this.where(event.target))) return;
    // Why: Option or Alt with a digit types a character where no tabs are shown.
    if (shortcut.id === 'tab' && !this.tabs(shortcut.place)) return;
    event.preventDefault();
    event.stopPropagation();
    if (!event.repeat || shortcut.id === 'place') this.act(shortcut);
  }

  showPlaces(shown) {
    if (shown) this.root.dataset.places = 'shown';
    else delete this.root.dataset.places;
  }

  act({ id, place }) {
    if (id === 'place') this.goTo(place);
    else if (VIEWS.includes(id)) this.view(id);
    else if (id === 'next') this.view(nextView(this.views(), this.main.workspace.dataset.view));
    else if (id === 'box') this.toBox();
    else if (id === 'files') this.findFile();
    else if (id === 'alone') this.toggleAlone();
    else if (id === 'full') this.toggleFull();
    else if (id === 'focus') this.focus.toggle();
    else if (id === 'create') this.root.querySelector('#new-session').click();
    else if (id === 'settings') this.toggleSettings(this.settings.shown);
    else if (id === 'shortcuts') this.toggleSettings('shortcuts');
    else if (id === 'talk') this.talk();
    else if (id === 'read') this.read();
    else if (id !== 'tab') this.dictate();
  }

  // Whether the terminal view shows tabs, with one at `place`, which is then shown.
  tabs(place) {
    return this.shown() && Boolean(this.main.terminal.choosePlace?.(place));
  }

  goTo(place) {
    const session = (this.sidebar.groups.shown ?? this.sidebar.list.ordered())[place - 1];
    if (session === undefined) return;
    this.leaveFull();
    this.sidebar.choose(session.id);
  }

  shown() {
    return this.main.tab === null && this.main.session !== null;
  }

  // The ids of the views the shown session has.
  views() {
    const { session, harnesses } = this.main;
    return this.main.views.filter((view) => view.available(session, harnesses)).map((view) => view.id);
  }

  view(id) {
    if (!this.shown() || !this.views().includes(id)) return;
    this.leaveFull();
    this.main.choose(id);
  }

  // Make sure the chat is on the screen, with the chat view where the view shown has none.
  withChat() {
    if (!this.shown()) return false;
    if (!this.main.current?.sections.includes(this.main.chatRoom)) this.view('chat');
    return true;
  }

  toBox() {
    if (this.withChat()) this.chat.box.focus();
  }

  findFile() {
    if (!this.shown()) return;
    this.leaveFull();
    this.files.find();
  }

  // The sidebar collapsed or back, kept for this browser (sidebar-frame.js); in focus mode,
  // the page as it was before it.
  toggleAlone() {
    if (this.focus.on) this.focus.leave();
    else this.frame.toggle();
  }

  // The terminal alone, full: the terminal view without the sidebar and the bar, until the
  // key again, or another view or session, shows everything as it was.
  toggleFull() {
    if (this.full !== null) {
      this.leaveFull();
      return;
    }
    if (!this.shown() || !this.views().includes('terminal')) return;
    this.full = { id: this.main.session.id, view: this.main.workspace.dataset.view };
    document.body.classList.add('terminal-alone');
    this.main.choose('terminal');
    this.main.terminal.term?.focus();
  }

  leaveFull() {
    if (this.full === null) return;
    const { id, view } = this.full;
    this.full = null;
    document.body.classList.remove('terminal-alone');
    keepView(this.main.storage, id, view);
    this.main.draw();
  }

  toggleSettings(page) {
    if (this.settings.dialog.open && this.settings.shown === page) this.settings.dialog.close();
    else this.settings.open(page);
  }

  talk() {
    const { voice } = this;
    const { read, listen } = voice.offers();
    if (voice.talk.on) voice.toggleTalk();
    else if (read && listen && this.withChat()) voice.toggleTalk();
  }

  read() {
    const { voice } = this;
    if (!voice.offers().read || voice.talk.on || !this.shown()) return;
    const reading = voice.reader.key ?? this.readBefore;
    this.readBefore = null;
    if (reading !== null) {
      voice.reader.stop();
      return;
    }
    const answer = lastAnswer(this.chat.conversation.events);
    if (answer !== null) voice.toggleReading(answer);
  }

  dictate() {
    const { voice } = this;
    if (voice.dictation !== null) voice.toggleDictation();
    else if (voice.offers().listen && !voice.talk.on && this.withChat()) {
      voice.toggleDictation();
      this.chat.box.focus();
    }
  }

}

export function shortcutPage() {
  return { id: 'shortcuts', label: 'Keyboard shortcuts', icon: 'keyboard', render };
}

// The Keyboard shortcuts page: only a list, drawn from the table the keys act by.
function render(body) {
  const system = isMac() ? 'a Mac' : 'Windows and Linux';
  body.append(element('p', 'set-about shortcut-intro', `The keys of ${system}, as this keyboard shows them. They cannot be changed.`));
  for (const group of SHORTCUTS) {
    const section = element('section', 'shortcut-group');
    section.append(element('h4', 'set-section shortcut-title', group.title));
    if (group.note) section.append(element('p', 'set-section-about shortcut-note', group.note));
    const card = element('div', 'set-card');
    card.append(...group.entries.map((entry) => row(entry)));
    section.append(card);
    body.append(section);
  }
}

function row(entry) {
  const line = element('div', 'set-row shortcut-row');
  const text = element('div', 'set-text');
  text.append(element('span', 'set-label', entry.label));
  if (entry.note) text.append(element('p', '', entry.note));
  const keys = element('div', 'shortcut-keys set-keys');
  entry.keys.forEach((spec, index) => {
    if (index > 0) keys.append(element('span', 'shortcut-or', 'or'));
    keys.append(...keyParts(spec).map((part) => element('kbd', '', part)));
  });
  line.append(text, keys);
  return line;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(name, onClick) {
  const node = element('button', 'icon');
  node.type = 'button';
  node.append(icon(name));
  node.addEventListener('click', onClick);
  return node;
}
