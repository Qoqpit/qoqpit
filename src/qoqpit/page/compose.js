// The message field: one card, the quotes the person comments on (quotes.js) and the files
// attached (attachments.js) above its text, and a row of controls under it in the Ona
// cockpit's order: the plus and its menu (compose-plus.js), the voice's buttons (voice-view.js
// puts them in `voiceTools`), the length of the answers asked for as an icon
// (answer-length.js), and at its end the model chip (model-menu.js), Stop while the agent works
// and Send, grey while the box is empty. Under the card, where the session works: its
// computer, its folder and its branch. Every part keeps its size from the first drawing, so
// that the chat above keeps following its newest message.

import { LengthChip } from './answer-length.js';
import { AttachmentField } from './attachments.js';
import { element } from './chat-elements.js';
import { PlusMenu } from './compose-plus.js';
import { icon } from './icons.js';
import { ModelChip } from './model-menu.js';
import { quotedMessage } from './quote-draft.js';
import { QuoteField } from './quotes.js';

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
  // keeps the drafts and the quotes, takes the keys, sends and shows the question the agent
  // waits on; `settings` gives the default answer length; `storage` keeps the files
  // attached. `offers(session)` gives the plus's rows after Attach a file, none until it is
  // set.
  constructor({ kernel, settings = null, placeOf = () => null, chat, storage = null }) {
    this.placeOf = placeOf;
    this.question = () => chat.questions?.placeholder ?? null;
    this.session = null;
    this.canSend = false;
    this.compose = element('form', 'chat-compose');
    this.box = element('textarea', 'chat-text');
    this.box.rows = 1;
    this.box.setAttribute('aria-label', 'Message');
    this.box.addEventListener('input', () => chat.session && chat.drafts.set(chat.session.id, this.box.value));
    this.box.addEventListener('keydown', (event) => chat.key(event));
    this.attachments = new AttachmentField({ kernel, storage, box: this.box, changed: () => {
      this.drawPlaceholder();
      if (chat.session) chat.restore();
    } });
    this.length = new LengthChip({ kernel, settings });
    this.offers = () => [];
    this.plus = new PlusMenu({
      button: this.attachments.button,
      attach: () => this.attachments.choose(),
      limit: () => this.attachments.limitWords(),
      offers: () => (this.session === null ? [] : this.offers(this.session)),
    });
    this.tools = element('div', 'compose-tools');
    this.voiceTools = element('span', 'compose-voice');
    this.tools.append(this.attachments.button, this.voiceTools, this.length.button);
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
    this.compose.append(this.quotes.root, this.attachments.root, this.box, row);
    this.compose.addEventListener('submit', (event) => {
      event.preventDefault();
      chat.sendMessage();
    });
    this.context = element('div', 'compose-context');
    this.place = fact('place');
    this.folder = fact('folder');
    this.branch = fact('branch');
    this.context.append(this.place.root, this.folder.root, this.branch.root);
  }

  // The session shown, with what its state allows (chat-model.js's `stateLine`) and its
  // harness's capabilities.
  show(session, { canSend, canStop }, capabilities) {
    if (session.id !== this.session?.id || !canSend) this.plus.close();
    this.session = session;
    this.canSend = canSend;
    this.box.disabled = !canSend;
    this.quotes.show(session, canSend);
    this.attachments.show(session, canSend);
    this.drawPlaceholder();
    this.send.disabled = !canSend;
    this.stop.hidden = !canStop;
    this.length.show(session, canSend);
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
    const files = this.attachments?.hasWaiting(session.id);
    const asked = this.question();
    if (!this.canSend) this.box.placeholder = 'This session has ended';
    else if (asked) this.box.placeholder = asked;
    else if (files) this.box.placeholder = 'Add a message, or send the files';
    else this.box.placeholder = quoted ? 'Add a message, or send the comments' : `Message ${session.name}`;
  }

  // The message for session `id`: its quotes with their comments, then the words typed.
  text(id) {
    return quotedMessage(this.draft.get(id), this.box.value);
  }

  // What `kernel.sessions.send` gets for the person's `text` to the session `id`: with the
  // answer length chosen for it, when that asks for one, and the files attached.
  message(id, text) {
    const files = this.attachments.ready(id) ?? [];
    const message = this.length.message(id, text);
    return files.length > 0 ? { ...message, files } : message;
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
