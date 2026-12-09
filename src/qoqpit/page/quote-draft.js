// Quotes of the unsent message: passages a person chose to answer, each with a comment of
// its own, kept per session with the rest of the draft in this browser (`qoqpit.quotes`),
// so that they outlast a change of session and a reload. A message carries them in one
// form, the Ona cockpit's, which every agent reads as quotation: each quote a paragraph of
// lines that start with `>` (with `From <source>:` above it when it comes from elsewhere
// than the chat), its comment the paragraph after it, and what was typed last. The same
// form is read back to draw a person's message as quotes with comments. Nothing here knows
// the page.

const QUOTES = 'qoqpit.quotes';

// A passage as a quote: each of its lines after `> `, an empty line as `>`, so that its
// code keeps every space; with `source`, the words naming where it comes from, in a line
// above it.
export function quoteBlock(text, source = null) {
  const lines = text.split('\n').map((line) => (line === '' ? '>' : `> ${line}`));
  return [...(source ? [`From ${source}:`] : []), ...lines].join('\n');
}

// The message for `quotes`, each { text, comment, source }, and the words `typed` under
// them: every quote before its comment, paragraphs apart; without quotes, `typed` as it
// is. Empty while nothing is typed anywhere, as quotes alone say nothing.
export function quotedMessage(quotes, typed = '') {
  if (quotes.length === 0) return typed;
  const said = typed.trim();
  if (said === '' && quotes.every((quote) => quote.comment.trim() === '')) return '';
  const parts = quotes.flatMap((quote) => [quoteBlock(quote.text, quote.source), quote.comment.trim()]);
  return [...parts, said].filter((part) => part !== '').join('\n\n');
}

function quoted(part) {
  const lines = part.split('\n');
  const from = /^From (.+):$/.exec(lines[0]);
  const rest = from ? lines.slice(1) : lines;
  if (rest.length === 0 || !rest.every((line) => line.startsWith('>'))) return null;
  return { text: rest.map((line) => line.replace(/^> ?/, '')).join('\n'), source: from ? from[1] : null };
}

// The parts of a message as it is drawn: { text } for words, { quote, source } for a
// quote, in their order, or null for a message without quotes, drawn as plain text.
export function messageParts(text) {
  const parts = text.split(/\n{2,}/);
  const read = parts.map((part) => {
    const quote = quoted(part);
    return quote === null ? { text: part } : { quote: quote.text, source: quote.source };
  });
  if (!read.some((part) => part.quote !== undefined)) return null;
  const joined = [];
  for (const part of read) {
    const last = joined.at(-1);
    if (part.text !== undefined && last?.text !== undefined) last.text = `${last.text}\n\n${part.text}`;
    else joined.push(part);
  }
  return joined;
}

// A message read back into a draft, as when it could not go: its quotes, each with the
// words after it as its comment, and the words before the first quote as `typed`.
export function draftOf(text) {
  const parts = messageParts(text);
  if (parts === null) return { quotes: [], typed: text };
  const quotes = [];
  let typed = '';
  for (const part of parts) {
    if (part.quote !== undefined) quotes.push({ text: part.quote, comment: '', source: part.source });
    else if (quotes.length === 0) typed = part.text;
    else quotes.at(-1).comment = part.text;
  }
  return { quotes, typed };
}

function valid(quote) {
  return quote !== null && typeof quote === 'object' && typeof quote.text === 'string';
}

export class QuoteDraft {
  constructor(storage = null) {
    this.use(storage);
    this.listeners = new Set();
  }

  // Keep the quotes in `storage` (api.js's `pageStorage()`); one that refuses keeps them for
  // this drawing only.
  use(storage) {
    this.storage = storage;
    this.memory = new Map();
  }

  stored() {
    try {
      const all = JSON.parse(this.storage?.getItem(QUOTES) ?? '{}');
      return all !== null && typeof all === 'object' && !Array.isArray(all) ? all : {};
    } catch {
      return {};
    }
  }

  // The quotes of session `id`, each { text, comment, source }.
  get(id) {
    const kept = this.memory.has(id) ? this.memory.get(id) : this.stored()[id];
    return Array.isArray(kept)
      ? kept.filter(valid).map((quote) => ({ text: quote.text, comment: String(quote.comment ?? ''), source: quote.source ?? null }))
      : [];
  }

  has(id) {
    return this.get(id).length > 0;
  }

  // The sessions with quotes.
  sessions() {
    return [...new Set([...Object.keys(this.stored()), ...this.memory.keys()])].filter((id) => this.has(id));
  }

  set(id, quotes, change = {}) {
    const all = this.stored();
    if (quotes.length === 0) delete all[id];
    else all[id] = quotes;
    try {
      if (this.storage === null) throw new Error('No storage');
      this.storage.setItem(QUOTES, JSON.stringify(all));
      this.memory.delete(id);
    } catch {
      this.memory.set(id, quotes);
    }
    for (const listener of this.listeners) listener({ session: id, ...change });
  }

  // Quote `text` in the draft of session `id`, after its other quotes, with `source` the
  // words naming where it comes from (`the note Build report`), or null for the chat. A
  // passage quoted already is not quoted twice. The listeners hear which quote it is.
  add(id, text, source = null) {
    const quotes = this.get(id);
    const at = quotes.findIndex((quote) => quote.text === text && quote.source === source);
    if (at >= 0) {
      this.set(id, quotes, { focus: at });
      return at;
    }
    this.set(id, [...quotes, { text, comment: '', source }], { focus: quotes.length });
    return quotes.length;
  }

  remove(id, at) {
    this.set(id, this.get(id).filter((_, index) => index !== at), { removed: at });
  }

  // The comment of quote `at`, as the person types it; the listeners hear `typed`, so that
  // the field typed in is not drawn again.
  comment(id, at, text) {
    const quotes = this.get(id);
    if (quotes[at] === undefined) return;
    quotes[at].comment = text;
    this.set(id, quotes, { typed: at });
  }

  // Quotes back ahead of those there are now, as when the message they went in failed.
  restore(id, quotes) {
    if (quotes.length > 0) this.set(id, [...quotes, ...this.get(id)]);
  }

  clear(id) {
    if (this.has(id)) this.set(id, []);
  }

  // Be told each change, as { session, focus, removed, typed }.
  onChange(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

// The page's quotes; chat.js gives it the page's storage.
export const quoteDraft = new QuoteDraft();
