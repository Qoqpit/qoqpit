// The person's order of the sessions in the sidebar and the named groups they put sessions
// in, both the kernel's (kernel.sessionGroups.*), so the same on every open page. A session
// or a group is moved by dragging it, where its landing is marked before the drop, and with
// Alt+↑ and Alt+↓ on its focused row or head; a session dropped on another makes a group of
// the two, named first. A group is a tinted card that folds, showing while folded the most
// urgent state of its sessions and how many wait for the person; it is renamed in place,
// moved and dissolved, and starts a new session in itself. A right click, the menu key, or
// on a telephone the row's button, opens the actions of a row, of a group or of the list;
// a session's are also its head's (head-menu.js), with its Properties
// (session-properties.js), and F2 on its row renames it.
// The rows are the sidebar's (sidebar.js), a plain terminal's among them
// (plain-terminals.js); the logic is in session-groups-model.js.

import { icon } from './icons.js';
import { ListDrag } from './list-drag.js';
import { Fields, element, groupHead, iconButton } from './list-groups.js';
import { Menu, nameField } from './menu.js';
import { arrange, flat, groupOf, keyOf, landing, shown, step, urgentState, withDraft } from './session-groups-model.js';
import { resumeOf } from './session-resume.js';
import { errorText, stateLabel } from './sidebar.js';

const PLACE = 'kernel.sessionGroups.place';

// The page's address that opens on the session `id` (sidebar.js reads it).
export function windowAddress(id) {
  return `${location.pathname}?session=${encodeURIComponent(id)}`;
}

// Where in a row or head the pointer is, from 0 at its top to 1 at its bottom.
function fraction(node, event) {
  const { top, height } = node.getBoundingClientRect();
  return height ? (event.clientY - top) / height : 0;
}

export class SessionGroups {
  // `files` is the Files panel, which Show files opens, and `properties` the session's
  // Properties (session-properties.js).
  constructor({ kernel, root, sidebar, files = null, properties = null }) {
    Object.assign(this, { kernel, root, sidebar, files, properties });
    this.units = [];
    this.arranged = [];
    this.draft = null;
    this.naming = null;
    this.fields = new Fields();
    this.menu = new Menu(document.body);
    this.container = root.querySelector('#sessions');
    this.form = root.querySelector('#create-form');
    this.error = element('p', 'error session-error');
    this.error.setAttribute('role', 'alert');
    this.error.hidden = true;
    this.container.before(this.error);
    this.drag = new ListDrag({
      rows: this.container,
      target: (event, dragged) => this.target(event, dragged),
      drop: (landed) => this.drop(landed),
      redraw: () => sidebar.draw(),
      menu: this.menu,
    });
    sidebar.list.order = (sessions) => flat(arrange(this.units, sessions));
    sidebar.groups = this;
    const add = root.querySelector('#new-group');
    add.append(icon('group'));
    add.addEventListener('click', () => this.newGroup());
    root.querySelector('#new-session').addEventListener('click', () => this.join(null));
    this.container.addEventListener('contextmenu', (event) => this.contextMenu(event));
    this.container.addEventListener('keydown', (event) => this.key(event));
    kernel.on('kernel.sessionGroups.changed', ({ units }) => this.keep(units));
    kernel.onReady(() => this.load());
  }

  async load() {
    try {
      this.keep((await this.kernel.call('kernel.sessionGroups.list')).units);
    } catch {
      // The connection dropped; the next one reads again.
    }
  }

  keep(units) {
    this.units = units;
    this.sidebar.draw();
  }

  // The sessions whose rows show, in the list's order: the places the keys go to.
  get shown() {
    return shown(this.arranged);
  }

  // Draw the list into the sidebar's container: `row(session, place)` draws a session's
  // row, numbered among the rows shown, and `empty()` what an empty list says.
  fill(sessions, row, empty) {
    if (this.drag.owes()) return;
    this.arranged = arrange(this.units, sessions);
    let place = 0;
    const next = (session) => this.decorate(row(session, place++), session);
    this.fields.keep(this.container, () => {
      const units = withDraft(this.arranged, this.draft);
      const nodes = units.map((unit) => (unit.group ? this.group(unit, next) : next(unit.session)));
      this.container.replaceChildren(...(nodes.length ? nodes : [empty()]));
    });
  }

  decorate(row, session) {
    const main = row.querySelector('button.row-main');
    row.draggable = main !== null;
    if (main !== null) main.dataset.focus = 'open';
    this.drag.follow(row, { session: session.id });
    return row;
  }

  group({ group, sessions }, next) {
    const draft = group.id === '';
    const part = element('div', 'session-group');
    part.dataset.group = group.id;
    const urgent = group.open ? null : urgentState(sessions);
    const waiting = sessions.filter((session) => session.state === 'waiting').length;
    const head = groupHead({
      kind: 'session',
      group,
      count: sessions.length,
      field: draft || this.naming === group.id ? this.groupName(group) : null,
      fold: () => draft || this.act('kernel.sessionGroups.change', { id: group.id, open: !group.open }),
      rename: () => this.rename(group.id),
      state: urgent && (urgent === 'waiting'
        ? { state: urgent, count: waiting, label: waiting === 1 ? '1 session waits for you' : `${waiting} sessions wait for you` }
        : { state: urgent, label: stateLabel(sessions.find((session) => session.state === urgent)) }),
      folder: true,
      actions: draft ? [] : [
        iconButton('plus', `New session in ${group.name}`, () => this.join(group, true)),
        iconButton('rename', `Rename ${group.name}`, () => this.rename(group.id)),
        iconButton('close', `Ungroup ${group.name}; its sessions stay`, () => this.dissolve(group)),
      ],
    });
    if (!draft) this.drag.follow(head, { group: group.id });
    part.append(head);
    if (group.open) {
      const body = element('div', 'group-body');
      body.append(...(sessions.length ? sessions.map(next) : [element('p', 'empty', 'No sessions. Drag one here.')]));
      part.append(body);
    }
    return part;
  }

  groupName(group) {
    const draft = group.id === '';
    return this.fields.field(draft ? 'draft' : `group:${group.id}`, () => nameField({
      value: group.name,
      label: draft ? 'Name of the new group' : `New name for ${group.name}`,
      limit: 80,
      done: (name) => (draft ? this.makeGroup(name) : this.renameGroup(group, name)),
    }));
  }

  rename(id) {
    this.naming = id;
    this.fields.clear();
    this.sidebar.draw();
    const input = this.container.querySelector('.group-head input.rename');
    input?.focus();
    input?.select();
  }

  // A new group, its name asked at once in place of the unit `before` (at the top without
  // it), with the sessions given; it is made only once its name is kept, so that Escape
  // leaves nothing.
  newGroup(sessions = [], before = null) {
    this.draft = { sessions, before };
    this.rename(null);
  }

  makeGroup(name) {
    const { draft } = this;
    this.draft = null;
    this.fields.clear();
    if (name === null) return this.sidebar.draw();
    const before = draft.before ?? (this.arranged.length ? keyOf(this.arranged[0]) : null);
    return this.act('kernel.sessionGroups.create', { name: name || 'New group', sessions: draft.sessions, before });
  }

  renameGroup(group, name) {
    this.naming = null;
    this.fields.clear();
    if (!name || name === group.name) return this.sidebar.draw();
    return this.act('kernel.sessionGroups.change', { id: group.id, name });
  }

  dissolve(group) {
    return this.act('kernel.sessionGroups.dissolve', { id: group.id });
  }

  // The New session form, starting the session in `group`, or in none.
  join(group, open = false) {
    const { elements } = this.form;
    const note = this.form.querySelector('.start-group');
    elements.group.value = group?.id ?? '';
    note.textContent = group ? `The session will join “${group.name}”.` : '';
    note.hidden = group === null;
    if (open) this.sidebar.openCreating(this.sidebar.createDialog, this.form);
  }

  async act(method, params) {
    this.sidebar.draw();
    this.showError('');
    try {
      await this.kernel.call(method, params);
    } catch (error) {
      this.showError(errorText(error));
    }
  }

  showError(text) {
    this.error.textContent = text;
    this.error.hidden = !text;
  }

  drop(landed) {
    if (landed.make) this.newGroup(landed.make.sessions, landed.make.before);
    else this.act(landed.method, landed.params);
  }

  // Where a drag lands under the pointer: on a session in no group, above or below it near
  // its edges and a new group of the two in its middle; in a group, above or below its
  // session, or into it on its head (above it on the head's top part); a group goes above
  // or below; anywhere else in the list, after the last.
  target(event, dragged) {
    const part = event.target.closest('.session-group');
    const row = event.target.closest('.row');
    const head = event.target.closest('.group-head');
    const side = (node, ref, kind, below) => ({ kind: below ? 'below' : kind, ref, node, mark: below ? 'below' : 'above' });
    let found;
    if (part?.dataset.group === '') return null;
    if (part && dragged.group !== undefined) found = side(part, part.dataset.group, 'above', fraction(part, event) >= 0.5);
    else if (part && row) {
      const below = fraction(row, event) >= 0.5;
      found = { kind: 'join', group: part.dataset.group, ref: row.dataset.id, below, node: row, mark: below ? 'below' : 'above' };
    } else if (part) {
      const top = head !== null && fraction(head, event) < 0.3;
      found = top ? side(part, part.dataset.group, 'above', false) : { kind: 'join', group: part.dataset.group, node: part.querySelector('.group-head'), mark: 'into' };
    } else if (row) {
      const at = fraction(row, event);
      const middle = dragged.group === undefined && at >= 0.25 && at <= 0.75;
      found = middle ? { kind: 'make', ref: row.dataset.id, node: row, mark: 'into' } : side(row, row.dataset.id, 'above', at >= 0.5);
    } else found = { kind: 'end', node: this.container, mark: 'below' };
    const landed = landing(dragged, this.arranged, found);
    return landed && { landing: landed, node: found.node, mark: found.mark };
  }

  key(event) {
    if (event.target.matches('input')) return;
    const owner = event.target.closest('.row, .group-head');
    const group = owner?.matches('.group-head') ? owner.parentElement.dataset.group : null;
    if (owner === null || group === '') return;
    if (event.code === 'F2' && group === null) {
      event.preventDefault();
      return this.sidebar.naming.open(this.sidebar.list.get(owner.dataset.id));
    }
    const moving = event.altKey && (event.code === 'ArrowUp' || event.code === 'ArrowDown');
    if (!moving && event.code !== 'ContextMenu' && !(event.shiftKey && event.code === 'F10')) return;
    event.preventDefault();
    if (!moving) return this.openMenu(owner, null);
    const moved = step(group === null ? { session: owner.dataset.id } : { group }, this.arranged, event.code === 'ArrowUp' ? -1 : 1);
    return moved && this.act(moved.method, moved.params);
  }

  contextMenu(event) {
    if (event.target.closest('input')) return;
    event.preventDefault();
    const at = event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : null;
    this.openMenu(event.target.closest('.row, .group-head'), at);
  }

  // The menu of a session's row, of a group's head, or of the list.
  openMenu(owner, at) {
    const group = owner?.matches('.group-head') ? this.groupNamed(owner.parentElement.dataset.group) : null;
    const session = owner?.matches('.row') ? this.sidebar.list.get(owner.dataset.id) : null;
    if (session !== null) this.sessionMenu(session, owner.querySelector('.row-main'), at);
    else if (group !== null) this.groupMenu(group, owner.querySelector('[data-focus="fold"]'), at);
    else if (owner === null) {
      this.menu.show({
        anchor: this.container,
        at,
        label: 'Sessions',
        items: [
          { label: 'New session', icon: 'plus', action: () => this.root.querySelector('#new-session').click() },
          { label: 'New group', icon: 'group', action: () => this.newGroup() },
        ],
      });
    }
  }

  groupNamed(id) {
    return this.arranged.find((unit) => unit.group?.id === id)?.group ?? null;
  }

  moves(dragged) {
    const up = step(dragged, this.arranged, -1);
    const down = step(dragged, this.arranged, 1);
    return [
      ...(up ? [{ label: 'Move up', icon: 'send', action: () => this.act(up.method, up.params) }] : []),
      ...(down ? [{ label: 'Move down', icon: 'down', action: () => this.act(down.method, down.params) }] : []),
    ];
  }

  sessionMenu(session, anchor, at) {
    this.menu.show({ anchor, at, label: `Actions for ${session.name}`, items: this.sessionItems(session, undefined, anchor) });
  }

  // The name of the group the session `id` is in, or null.
  groupOfSession(id) {
    return groupOf(this.arranged, id)?.name ?? null;
  }

  // The actions of a session, in its row's menu and its head's, where `rename` opens the
  // field and `opener` takes the focus back from Properties; the session is chosen before
  // its files are shown.
  sessionItems(session, rename = () => this.sidebar.naming.open(session), opener = null) {
    const offer = session.plain ? null : resumeOf(session);
    const resumable = offer !== null && offer.refused === null && !this.sidebar.resumes.pending.has(session.id);
    const end = session.plain ? () => this.sidebar.plain.askToEnd(session) : () => this.sidebar.askToEnd(session);
    const files = () => {
      this.sidebar.choose(session.id);
      this.files.toggle(true);
    };
    return [
      { label: 'Rename', icon: 'rename', key: 'F2', action: rename },
      { label: 'Open in a new window', icon: 'external', action: () => window.open(windowAddress(session.id), '_blank', 'noopener') },
      ...(resumable ? [{ label: 'Resume', icon: 'play', action: () => this.sidebar.resumes.resume([session.id]) }] : []),
      ...(session.plain ? [] : this.sidebar.sleeps.menuItems(session)),
      { label: 'Move to a group', icon: 'group', value: groupOf(this.arranged, session.id)?.name ?? null, items: () => this.groupChoices(session) },
      ...this.moves({ session: session.id }),
      ...(session.plain || this.files === null ? [] : [{ label: 'Show files', icon: 'folder', action: files }]),
      { line: true },
      ...(this.properties === null ? [] : [{ label: 'Properties', icon: 'settings', action: () => this.properties.show(session, opener) }, { line: true }]),
      session.state === 'ended'
        ? { label: 'Remove', icon: 'remove', danger: true, action: () => this.sidebar.remove(session) }
        : { label: 'End…', icon: 'close', danger: true, action: end },
    ];
  }

  groupChoices(session) {
    const inGroup = groupOf(this.arranged, session.id);
    const keys = this.arranged.map(keyOf);
    const groups = this.arranged.filter((unit) => unit.group).map((unit) => unit.group);
    const into = (group) => this.act(PLACE, { session: session.id, group: group.id });
    return [
      ...groups.map((group) => ({ label: group.name, current: group.id === inGroup?.id, action: () => group.id === inGroup?.id || into(group) })),
      ...(groups.length ? [{ line: true }] : []),
      { label: 'New group…', action: () => this.newGroup([session.id], inGroup?.id ?? session.id) },
      ...(inGroup ? [{ label: 'No group', action: () => this.act(PLACE, { session: session.id, before: keys[keys.indexOf(inGroup.id) + 1] ?? null }) }] : []),
    ];
  }

  groupMenu(group, anchor, at) {
    this.menu.show({
      anchor,
      at,
      label: `Actions for ${group.name}`,
      items: [
        { label: 'New session in this group', icon: 'plus', action: () => this.join(group, true) },
        { label: 'Rename', icon: 'rename', action: () => this.rename(group.id) },
        ...this.moves({ group: group.id }),
        { label: 'New group', icon: 'group', action: () => this.newGroup([], group.id) },
        { line: true },
        { label: 'Ungroup; its sessions stay', icon: 'folder', action: () => this.dissolve(group) },
      ],
    });
  }
}
