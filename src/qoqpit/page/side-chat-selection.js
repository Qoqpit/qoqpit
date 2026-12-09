// Side chat in the bar over text selected in the chat: it opens the session's side chat
// (side-chat.js) with the passage quoted at the start of its message box. It is registered
// in the register of the bar's actions, `selectionActions` (selection-actions.js), when the
// page has one: `offerSideChat` registers nothing in a bar without `register`.

// The passage as a quote: each line after "> ", with "From <source>:" above when it comes
// from a note; the bar's own `quoteBlock` (quote-draft.js) is used where the page has it.
export function quoted(text, source = null) {
  const lines = text.replace(/\s+$/, '').split('\n').map((line) => (line ? `> ${line}` : '>'));
  return [...(source ? [`From ${source}:`] : []), ...lines].join('\n');
}

// The action for `sideChat`, the side chat's panel: offered for a passage of the session
// shown whose harness can copy a conversation; `quote(text, source)` writes the quote.
export function sideChatAction(sideChat, quote = quoted) {
  return {
    label: 'Side chat',
    icon: 'chat',
    hint: 'Open a side chat with this passage quoted',
    available: (selection, session) => session !== null && selection.session === session.id &&
      session.state !== 'ended' && sideChat.harnesses.includes(session.harness),
    run: async (selection) => {
      const session = sideChat.session;
      if (session === null || session.id !== selection.session) return { said: 'Choose the session first', refused: true };
      const source = selection.source === 'note' ? 'the note' : null;
      await sideChat.quote(session, quote(selection.text, source));
      return null;
    },
  };
}

// Register Side chat in `registry`, the bar's register, when it has `register`; gives the
// function that takes it away again, or null.
export function offerSideChat(registry, sideChat, quote = quoted) {
  if (typeof registry?.register !== 'function') return null;
  return registry.register('side-chat', sideChatAction(sideChat, quote));
}
