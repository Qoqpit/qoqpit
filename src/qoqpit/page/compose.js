// The message field: one card, the quotes the person comments on (quotes.js) above its
// text, and a row of controls under it: Attach (not offered yet), the length of the
// answers asked for, the voice's buttons (voice-view.js puts them in), and at its end the
// model chip (model-menu.js), Stop while the agent works and Send, grey while the box is
// empty. Under the card, where the session works: its computer, its folder and its branch.
// Every part keeps its size from the first drawing, so that the chat above keeps following
// its newest message.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { Menu } from './menu.js';
import { ModelChip } from './model-menu.js';
import { quotedMessage } from './quote-draft.js';
import { QuoteField } from './quotes.js';

const LENGTHS_KEY = 'qoqpit.lengths';
// The note asking for an answer of at most `limit` characters, the Ona cockpit's words.
const lengthNote = (label, limit) =>
  `[Answer length: ${label} (${limit} characters). Qoqpit added this note; the person did not type it. ` +
  `It limits only the text of your final reply to the message above: at most ${limit} characters, ` +
  'counting spaces. Do the work itself in full (investigate, edit, run commands, write files) as the ' +
  'task needs; code and file contents you write are never shortened to fit. Write the reply in the ' +
  'language of the conversation, in plain words: short sentences, everyday words, no preamble, ' +
  'filler or hedging. Do not point to line numbers, step or record IDs or file:line as if the reader ' +
  'remembered them; say what the thing is. Spell out an acronym the first time, or leave it out. ' +
  'Name a file only when needed, and say what it is for. Keep the conclusion, the key facts and any ' +
  'decision the person still has to make; cut repetition, background and caveats that do not change ' +
  'the answer. If it truly cannot fit, keep the essential part and end with a short clause on what ' +
  'was left out. Give just the reply, with no remark about this limit.]';
// The answer lengths offered; a length other than Normal goes to the agent as the note after
// the person's words (`kernel.sessions.send`'s `instruction`), which the chat never shows.
export const LENGTHS = {
  normal: { label: 'Normal', about: 'As long as the agent finds useful', instruction: null },
  short: { label: 'Short', about: 'A few sentences; details on request', instruction: lengthNote('Short', 800) },
};
export const LENGTH_APPLIES = 'Applies to your next messages in this session.';

// The answer length chosen for each session in this browser, by the session's id.
export function readLengths(storage) {
  try {
    const lengths = JSON.parse(storage.getItem(LENGTHS_KEY) ?? '{}');
    return lengths !== null && typeof lengths === 'object' && !Array.isArray(lengths) ? lengths : {};
  } catch {
    return {};
  }
}

export function lengthOf(storage, id) {
  const length = readLengths(storage)[id];
  return Object.hasOwn(LENGTHS, length) ? length : 'normal';
}

export function keepLength(storage, id, length) {
  const lengths = readLengths(storage);
  if (length === 'normal') delete lengths[id];
  else lengths[id] = length;
  try {
    storage.setItem(LENGTHS_KEY, JSON.stringify(lengths));
  } catch {
    // Kept for this drawing only; the next message asks for the length shown.
  }
}

// A folder as people read it: the home folder as `~`.
export function homeShort(folder) {
  return folder.replace(/^\/(?:home|Users)\/[^/]+(?=\/|$)/, '~').replace(/^\/root(?=\/|$)/, '~');
}

// Where a session works, as the line under the card says it: its computer by name, its
// folder and the branch of its worktree, each null where it is not known.
export function workplace(session, placeName) {
  return {
    place: placeName ?? session.place ?? null,
    folder: session.folder ? homeShort(session.folder) : null,
    branch: session.worktree?.branch ?? null,
  };
}

export class Composer {
  // `placeOf(id)` gives a computer's name by its id; `chat` is the chat (chat.js), which
  // keeps the drafts and the quotes, takes the keys and sends.
  constructor({ kernel, storage, placeOf = () => null, chat }) {
    this.storage = storage;
    this.placeOf = placeOf;
    this.session = null;
    this.canSend = false;
    this.compose = element('form', 'chat-compose');
    this.box = element('textarea', 'chat-text');
    this.box.rows = 1;
    this.box.setAttribute('aria-label', 'Message');
    this.box.addEventListener('input', () => chat.session && chat.drafts.set(chat.session.id, this.box.value));
    this.box.addEventListener('keydown', (event) => chat.key(event));
    const attach = button('icon compose-attach', 'Attaching files is not offered yet', icon('plus'));
    attach.disabled = true;
    this.length = button('chip chip-length', 'Answer length', icon('length'), element('span', 'chip-label'));
    this.length.setAttribute('aria-haspopup', 'menu');
    this.length.setAttribute('aria-expanded', 'false');
    this.length.addEventListener('click', () => this.openLengths());
    this.tools = element('div', 'compose-tools');
    this.tools.append(attach, this.length);
    this.model = new ModelChip({ kernel });
    this.stop = button('stop', 'Stop the agent', icon('stop'));
    this.stop.title = 'Stop the agent (Esc)';
    this.stop.addEventListener('click', () => chat.stopTurn());
    this.send = button('send', 'Send', icon('send'));
    this.send.type = 'submit';
    const row = element('div', 'compose-row');
    row.append(this.tools, this.model.button, this.stop, this.send);
    this.draft = chat.quotes;
    // Quotes added or removed keep the chat at its newest message while it follows it.
    this.quotes = new QuoteField({ draft: chat.quotes, box: this.box, changed: () => {
      this.drawPlaceholder();
      chat.restore();
    } });
    this.compose.append(this.quotes.root, this.box, row);
    this.compose.addEventListener('submit', (event) => {
      event.preventDefault();
      chat.sendMessage();
    });
    this.context = element('div', 'compose-context');
    this.place = fact('place');
    this.folder = fact('folder');
    this.branch = fact('branch');
    this.context.append(this.place.root, this.folder.root, this.branch.root);
    this.lengths = new Menu();
    this.lengths.node.classList.add('length-menu');
  }

  // The session shown, with what its state allows (chat-model.js's `stateLine`) and its
  // harness's capabilities.
  show(session, { canSend, canStop }, capabilities) {
    if (session.id !== this.session?.id) this.lengths.close(false);
    this.session = session;
    this.canSend = canSend;
    this.box.disabled = !canSend;
    this.quotes.show(session, canSend);
    this.drawPlaceholder();
    this.send.disabled = !canSend;
    this.stop.hidden = !canStop;
    this.length.disabled = !canSend;
    if (!canSend) this.lengths.close(false);
    this.drawLength();
    this.model.show(session, capabilities);
    const where = workplace(session, this.placeOf(session.place));
    this.place.show(where.place);
    this.folder.show(where.folder, session.folder);
    this.branch.show(where.branch);
  }

  drawPlaceholder() {
    const { session } = this;
    if (session === null) return;
    const quoted = this.draft.has(session.id);
    if (!this.canSend) this.box.placeholder = 'This session has ended';
    else this.box.placeholder = quoted ? 'Add a message, or send the comments' : `Message ${session.name}`;
  }

  // The message for session `id`: its quotes with their comments, then the words typed.
  text(id) {
    return quotedMessage(this.draft.get(id), this.box.value);
  }

  // What `kernel.sessions.send` gets for the person's `text` to the session `id`: with the
  // instruction of the answer length chosen for it, when that has one.
  message(id, text) {
    const { instruction } = LENGTHS[lengthOf(this.storage, id)];
    return instruction === null ? { id, text } : { id, text, instruction };
  }

  drawLength() {
    const { label } = LENGTHS[lengthOf(this.storage, this.session.id)];
    this.length.querySelector('.chip-label').textContent = label;
    this.length.setAttribute('aria-label', `Answer length: ${label}`);
  }

  openLengths() {
    const { id } = this.session;
    const chosen = lengthOf(this.storage, id);
    const choose = (length) => {
      keepLength(this.storage, id, length);
      if (id === this.session?.id) this.drawLength();
    };
    const rows = Object.entries(LENGTHS).map(([length, { label, about }]) => (
      { label, description: about, current: length === chosen, action: () => choose(length) }
    ));
    const items = [{ heading: 'Answer length' }, ...rows, { text: LENGTH_APPLIES }];
    this.lengths.show({ anchor: this.length, label: 'Answer length', items, above: true });
  }
}

function button(className, label, ...content) {
  const node = element('button', className);
  node.type = 'button';
  node.title = label;
  node.setAttribute('aria-label', label);
  node.append(...content);
  return node;
}

// A fact of the line under the card: its icon and its words, gone while it has none.
function fact(name) {
  const root = element('span', `compose-${name}`);
  const words = element('span', 'compose-words');
  root.append(icon(name), words);
  const show = (text, title = text) => {
    root.hidden = !text;
    words.textContent = text ?? '';
    root.title = title ?? '';
  };
  return { root, show };
}
