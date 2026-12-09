// The menu at the end of the session's head (`#session-menu`), always shown: first the views, which the quiet head shows only
// under the pointer or the focus, and on a telephone the notes and Focus mode, which its head has no room for; then a new note (note-new.js), a terminal
// opened beside it (plain-terminals.js), its side chat (side-chat.js), a fork (fork.js) and its
// worktree in words; then the actions of its row's menu (session-groups.js), renaming in the head,
// with Switch agent after Rename (session-switch.js). A session whose harness approves its requests
// by itself offers its switch for that (session-approvals.js). The model and effort are the message
// field's (model-menu.js).

import { icon } from './icons.js';
import { worktreeDetails } from './main-area.js';
import { Menu } from './menu.js';
import { NARROW } from './sidebar-frame.js';

export class HeadMenu {
  // `main` is the main area, `plain` the sidebar's plain terminals, `newNote` the New note
  // dialog and `notes` the notes' view, whose buttons in the head the telephone's menu offers;
  // `actions(session, rename)` gives the row menu's items, `sideChat` the side chat's
  // (side-chat.js), `fork` the fork's (fork.js) and `approvals` the switch for approving a
  // session's requests (session-approvals.js).
  constructor({ root, main, plain, newNote, notes, actions = () => [], sideChat = null, fork = null, approvals = null }) {
    Object.assign(this, { main, plain, newNote, notes, actions, sideChat, fork, approvals });
    this.button = root.querySelector('#session-menu');
    this.focusButton = root.querySelector('#focus-mode');
    this.button.append(icon('more'));
    this.menu = new Menu(document.body);
    this.narrow = matchMedia(NARROW);
    this.button.addEventListener('click', () => this.open());
  }

  open() {
    const { session } = this.main;
    if (session === null || this.main.tab !== null) return;
    const actions = this.actions(session, () => this.main.rename());
    const switching = this.main.switcher?.menuItem(session, this.button) ?? null;
    if (switching !== null) actions.splice(actions.findIndex((item) => item.label === 'Rename') + 1, 0, switching);
    const parts = [this.views(session), ...(this.narrow.matches ? this.crowded() : []), this.own(session), actions];
    const items = parts.filter((part) => part.length).flatMap((part, at) => (at ? [{ line: true }, ...part] : part));
    this.menu.show({ anchor: this.button, label: `More for ${session.name}`, items });
  }

  // The views the session is offered, the one shown checked.
  views(session) {
    const views = this.main.offered(session);
    const shown = this.main.workspace.dataset.view;
    if (views.length < 2) return [];
    return [{ heading: 'View' }, ...views.map((view) => ({ label: view.label, icon: view.icon ?? 'screen', current: view.id === shown, action: () => this.main.choose(view.id) }))];
  }

  // What a telephone's head leaves out besides the views: the notes and Attach a note, Focus mode.
  crowded() {
    const parts = [];
    if (!this.notes.bar.hidden) {
      const shown = this.main.workspace.dataset.view;
      const tabs = [...this.notes.tabs.querySelectorAll('.note-tab')];
      parts.push([
        { heading: 'Notes' },
        ...tabs.map((tab) => ({ label: tab.title, icon: 'notes', current: shown === 'note' && tab.getAttribute('aria-current') === 'true', action: () => tab.click() })),
        { label: 'Attach a note…', icon: 'attach-note', action: () => this.notes.attachButton.click() },
      ]);
    }
    const focus = this.focusButton;
    if (focus !== null && !focus.hidden) parts.push([{ label: 'Focus mode', icon: 'focus', action: () => focus.click() }]);
    return parts;
  }

  // The session's own: a new note, a terminal beside it, its worktree.
  own(session) {
    if (session.plain) return [];
    const items = [{ label: 'New note…', icon: 'notes', action: () => this.newNote.show() }];
    if (this.plain.session?.id === session.id) {
      items.push({ label: 'Open a terminal in this session\'s folder', icon: 'terminal', action: () => this.plain.openBeside() });
    }
    items.push(...(this.sideChat?.items(session) ?? []), ...(this.fork?.items(session) ?? []));
    items.push(...(this.approvals?.items(session) ?? []));
    const tree = worktreeDetails(session);
    if (tree) items.push({ text: tree });
    return items;
  }
}
