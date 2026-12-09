// Quotes on the page: Comment, the action of the bar over selected text that quotes the
// passage above the message field (selection-actions.js), the quotes there, each one line
// shortened with its remove button and its own comment line under it, and a person's
// message that carries quotes, drawn as quotes with comments. The quotes are kept and sent
// by quote-draft.js. Each quote above the field has its height from its first drawing.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { messageParts, quoteDraft } from './quote-draft.js';

// Comment, registered as `comment`: the selected text as a quote of the draft of its
// session, with the cursor in its comment line. `canComment(selection, session)` says
// whether that session's message field takes a message now. A selection from elsewhere
// than the chat, as from a note (note-selection.js), may carry `from`, the words naming
// where it comes from, for the quote's source; `quote`, the text to quote in place of its
// words; and `reveal()`, which brings the message field into sight first.
export function commentAction({ draft = quoteDraft, canComment }) {
  return {
    label: 'Comment',
    icon: 'chat',
    hint: 'Quote it above the message field and comment on it',
    available: (selection, session) => selection !== null && canComment(selection, session),
    run(selection) {
      selection.reveal?.();
      draft.add(selection.session, selection.quote ?? selection.text, selection.from ?? null);
    },
  };
}

// The words of a person's message into `body`: as they are, or as its quotes, each with
// the comment after it, when it carries any.
export function drawMessageText(body, text) {
  const parts = messageParts(text);
  if (parts === null) {
    body.textContent = text;
    return;
  }
  body.classList.add('quoted');
  body.replaceChildren(...parts.map((part) => {
    if (part.quote === undefined) return element('p', 'msg-said', part.text);
    const quote = element('blockquote', 'msg-quote');
    if (part.source) quote.append(element('span', 'msg-quote-from', `From ${part.source}`));
    quote.append(element('span', 'msg-quote-text', part.quote));
    return quote;
  }));
}

export class QuoteField {
  // `draft` is the quotes (quote-draft.js); `box` is the message field's text, where Enter
  // in the last comment goes; `changed(count)` is told after the quotes are drawn again.
  constructor({ draft = quoteDraft, box, changed = () => {} }) {
    this.draft = draft;
    this.box = box;
    this.changed = changed;
    this.session = null;
    this.enabled = true;
    this.root = element('div', 'compose-quotes');
    this.root.hidden = true;
    draft.onChange((change) => this.heard(change));
  }

  // The session shown, and whether its message field takes a message now.
  show(session, enabled) {
    if (session.id === this.session?.id && enabled === this.enabled) return;
    this.session = session;
    this.enabled = enabled;
    this.draw();
  }

  heard({ session, focus, removed, typed }) {
    if (session !== this.session?.id || typed !== undefined) return;
    const inside = this.root.contains(document.activeElement);
    this.draw();
    if (focus !== undefined) this.comments()[focus]?.focus();
    else if (removed !== undefined && inside) (this.comments()[removed] ?? this.box).focus();
  }

  comments() {
    return [...this.root.querySelectorAll('.compose-quote-comment')];
  }

  draw() {
    const quotes = this.session === null ? [] : this.draft.get(this.session.id);
    this.root.replaceChildren(...quotes.map((quote, at) => this.quote(quote, at)));
    this.root.hidden = quotes.length === 0;
    this.changed(quotes.length);
  }

  quote({ text, comment, source }, at) {
    const { id } = this.session;
    const node = element('div', 'compose-quote');
    if (source) {
      const from = element('div', 'compose-quote-from');
      from.append(icon('notes'), element('span', '', `From ${source}`));
      node.append(from);
    }
    const line = element('div', 'compose-quote-line');
    const words = element('span', 'compose-quote-text', text);
    words.title = text;
    const remove = element('button', 'icon compose-quote-remove');
    remove.type = 'button';
    remove.title = 'Remove the quote';
    remove.setAttribute('aria-label', 'Remove the quote');
    remove.append(icon('close'));
    remove.disabled = !this.enabled;
    remove.addEventListener('click', () => this.draft.remove(id, at));
    line.append(words, remove);
    const field = element('textarea', 'compose-quote-comment');
    field.rows = 1;
    field.value = comment;
    field.placeholder = 'Add a comment';
    field.setAttribute('aria-label', 'Comment on the quote above');
    field.disabled = !this.enabled;
    field.addEventListener('input', () => this.draft.comment(id, at, field.value));
    field.addEventListener('keydown', (event) => this.key(event, at));
    node.append(line, field);
    return node;
  }

  // Enter goes on to the next comment, then to the message field, as in the Ona cockpit;
  // Shift+Enter starts a new line.
  key(event, at) {
    const enter = event.code === 'Enter' || event.code === 'NumpadEnter';
    if (!enter || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    (this.comments()[at + 1] ?? this.box).focus();
  }
}
