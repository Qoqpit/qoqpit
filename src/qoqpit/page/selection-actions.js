// The one register of the actions for selected text: the bar over a selection in the chat
// (chat-selection.js) and in a note (note-selection.js) shows what is registered here. A part
// adds its action with one call, `selectionActions.register(id, action)`; the bar places it
// by ACTION_ORDER and shows it while its `available(selection, session)` says it can work.
// Side chat and Talk about it are shown before their parts register them, off, with a
// tooltip saying they are coming; registering one turns it on. The functions above
// `SelectionActions` know nothing of the page.

// The place of each action in the bar, the Ona cockpit's order; an id not listed goes last.
export const ACTION_ORDER = ['comment', 'side-chat', 'talk-about', 'read-aloud', 'copy'];

// The actions the bar shows before their part registers them.
export const PLANNED = {
  'side-chat': { label: 'Side chat', icon: 'side-chat', hint: 'Side chat is coming' },
  'talk-about': { label: 'Talk about it', icon: 'mic', hint: 'Talk about it is coming' },
};

function place(id) {
  const at = ACTION_ORDER.indexOf(id);
  return at < 0 ? ACTION_ORDER.length : at;
}

// The actions shown for `selection` in `session`, in their order: each registered action
// (`registered`, a map by id) that can work now, and each planned one not registered yet,
// marked `coming`. An action shown is { id, label, icon, hint, run, coming }.
export function shownActions(registered, selection = null, session = null) {
  const ready = [...registered]
    .filter(([, action]) => action.available?.(selection, session) ?? true)
    .map(([id, action]) => ({ ...action, id, hint: action.hint ?? action.label, coming: false }));
  const coming = Object.entries(PLANNED)
    .filter(([id]) => !registered.has(id))
    .map(([id, planned]) => ({ ...planned, id, run: null, coming: true }));
  return [...ready, ...coming].sort((a, b) => place(a.id) - place(b.id));
}

export class SelectionActions {
  constructor() {
    this.actions = new Map();
    this.listeners = new Set();
  }

  // Add the action `id`, { label, icon, hint, available(selection, session), run(selection) },
  // in place of one of the same id. `selection` is { text, session, source, message, range }:
  // the text as the person sees it, the session's id, 'message' or 'note', the message's id
  // (null in a note) and the range selected; a note's has `from`, `quote` and `reveal` too
  // (note-selection.js). `run` may answer { said, refused }, or a promise
  // of it, to be said in the bar before it goes. The answer takes the action away again.
  register(id, action) {
    this.actions.set(id, action);
    this.changed();
    return () => {
      if (this.actions.get(id) !== action) return;
      this.actions.delete(id);
      this.changed();
    };
  }

  shown(selection, session) {
    return shownActions(this.actions, selection, session);
  }

  // Be told when an action is registered or taken away, to draw an open bar again.
  onChange(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  changed() {
    for (const listener of this.listeners) listener();
  }
}

// The page's one register.
export const selectionActions = new SelectionActions();
