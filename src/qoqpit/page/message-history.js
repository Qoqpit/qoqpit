// The person's earlier messages to the chosen session, walked through in the message box
// with ↑ and ↓: ↑ in an empty box or on its first line puts the previous message in, ↓ on
// its last line comes forward, and past the newest the box gets back what was being typed.
// They are the person's own messages of the conversation the chat reads from the kernel,
// older parts read as the walk reaches them. A recalled message is no draft: the draft
// changes only when the person types or sends.

import { PAGE_SIZE } from './chat-model.js';

// The person's messages of a conversation, the oldest first: those it holds, then those
// the agent has yet to take; a message sent again right after itself counts once.
export function personMessages(events, waiting) {
  const texts = [...events, ...waiting]
    .filter((event) => event.kind === 'message' && event.sender.kind === 'person')
    .map((event) => event.text);
  return texts.filter((text, at) => text.trim() !== '' && text !== texts[at - 1]);
}

// Which way a key walks, by the physical key: none with a modifier, while an input method
// is composing, or once another part, such as a list open over the box, took the key.
export function historyKey(event) {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return null;
  if (event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return null;
  return { ArrowUp: 'up', ArrowDown: 'down' }[event.code] ?? null;
}

// How many messages back a key leads from `back` (0: what was being typed), or null when
// it moves the cursor as usual: ↑ off the first line, ↓ off the last or outside a walk.
export function walkTo(key, { value, start, end }, back) {
  if (start !== end) return null;
  if (key === 'up') return value.slice(0, start).includes('\n') ? null : back + 1;
  return back === 0 || value.slice(end).includes('\n') ? null : back - 1;
}

// The walk in the chat's box. Its keys are taken on the box's form, after the box's own
// handlers, so that a key one of them took is left alone. A walk ends when the box shows
// anything but the message it put in: typed over, sent, or another session's draft.
export class MessageHistory {
  constructor(chat) {
    this.chat = chat;
    this.walk = null;
    this.older = { conversation: null, events: [], more: false };
    this.reading = false;
    chat.compose.addEventListener('keydown', (event) => this.key(event));
  }

  key(event) {
    const { box, session } = this.chat;
    const key = historyKey(event);
    if (key === null || session === null || event.target !== box) return;
    const walk = this.walk?.session === session.id && this.walk.shown === box.value ? this.walk : null;
    const field = { value: box.value, start: box.selectionStart, end: box.selectionEnd };
    const back = walkTo(key, field, walk?.back ?? 0);
    if (back === null) return;
    const read = this.read();
    if (back <= read.list.length) {
      event.preventDefault();
      this.go(key, walk, back, read.list);
    } else if (read.more) {
      event.preventDefault();
      this.further(walk, back);
    }
  }

  go(key, walk, back, list) {
    const { box, session } = this.chat;
    const draft = walk?.draft ?? box.value;
    const text = back === 0 ? draft : list[list.length - back] ?? draft;
    this.walk = back === 0 ? null : { session: session.id, back, draft, shown: text };
    box.value = text;
    const cursor = key === 'up' ? 0 : text.length;
    box.setSelectionRange(cursor, cursor);
  }

  // The conversation as far as the chat and the walk have read it: the older events the
  // walk read, in front of those the chat holds, and whether there are older still.
  read() {
    const { conversation } = this.chat;
    if (this.older.conversation !== conversation) this.older = { conversation, events: [], more: false };
    const older = this.older.events.filter((event) => !conversation.ids.has(event.id));
    const events = [...older, ...conversation.events];
    const more = older.length > 0 ? this.older.more : conversation.more;
    return { events, more, list: personMessages(events, conversation.waiting) };
  }

  // Read older parts of the conversation until it holds the message `back` messages back,
  // then show it, unless the session, its conversation or the box changed meanwhile.
  async further(walk, back) {
    if (this.reading) return;
    this.reading = true;
    const { chat } = this;
    const { session, box } = chat;
    const value = box.value;
    let read = this.read();
    const { older } = this;
    const unchanged = () =>
      chat.session?.id === session.id && chat.conversation === older.conversation && box.value === value;
    try {
      while (read.list.length < back && read.more && read.events.length > 0) {
        const params = { id: session.id, limit: PAGE_SIZE, before: read.events[0].id };
        const page = await chat.kernel.call('kernel.sessions.chat', params);
        if (!unchanged() || page.events.length === 0) return;
        older.events = [...page.events, ...older.events];
        older.more = page.more;
        read = this.read();
      }
      if (read.list.length >= back && unchanged()) this.go('up', walk, back, read.list);
    } catch {
      // Not read: the box stays as it is, and the next key tries again.
    } finally {
      this.reading = false;
    }
  }
}
