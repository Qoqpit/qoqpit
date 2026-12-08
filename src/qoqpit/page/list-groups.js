// What the lists with groups share, the notes' (note-list.js) and the sessions'
// (session-groups.js): a group's head with its fold, name, count and actions, the field a
// name is written in kept while the list is drawn again, and where a dragged or stepped
// item or group lands in an order.

import { icon } from './icons.js';

export function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function iconButton(name, label, action) {
  const control = element('button', 'icon');
  control.type = 'button';
  control.title = label;
  control.setAttribute('aria-label', label);
  control.append(icon(name));
  control.addEventListener('click', (event) => {
    event.stopPropagation();
    action(control);
  });
  return control;
}

// A group's head, for a list whose groups are `${kind}-group`: the fold, a folder with
// `folder`, the name (or the field it is written in), the count, a dot of the state given
// while folded with the number of its sessions in that state when given, and the actions,
// shown on hover and focus. A double click on the name renames the group.
export function groupHead({ kind, group, count, field = null, fold, rename, actions = [], state = null, folder = false }) {
  const head = element('div', `group-head ${kind}-group-head`);
  head.draggable = field === null && group.id !== '';
  const folding = iconButton('fold', `${group.open ? 'Fold' : 'Unfold'} ${group.name}`, fold);
  folding.dataset.focus = 'fold';
  folding.setAttribute('aria-expanded', String(group.open));
  const name = field ?? element('span', `group-name ${kind}-group-name`, group.name);
  if (field === null) {
    name.title = `${group.name}\nDouble-click to rename`;
    name.addEventListener('dblclick', rename);
  }
  head.append(folding);
  if (folder) {
    const picture = icon('folder');
    picture.classList.add('folder');
    head.append(picture);
  }
  head.append(name, element('span', 'count', String(count || '')));
  if (state !== null) {
    const dot = element('span', 'dot group-state');
    dot.dataset.state = state.state;
    dot.title = state.label;
    head.append(dot, element('span', 'visually-hidden', state.label));
    if (state.count) {
      const many = element('span', 'group-state-count', String(state.count));
      many.setAttribute('aria-hidden', 'true');
      many.title = state.label;
      head.append(many);
    }
  }
  if (field === null && actions.length) {
    const box = element('span', 'row-actions');
    box.append(...actions);
    head.append(box);
  }
  return head;
}

// The field a name is written in, the same one while the list is drawn again, and the focus
// kept on the same control of the same item or group across a drawing.
export class Fields {
  constructor() {
    this.editing = null;
  }

  field(key, made) {
    if (this.editing?.key !== key) this.editing = { key, input: made() };
    return this.editing.input;
  }

  clear() {
    this.editing = null;
  }

  keep(rows, draw) {
    const focus = rows.contains(document.activeElement) ? document.activeElement : null;
    const owner = focus?.closest('[data-id], [data-group]');
    const name = this.editing?.input;
    const { selectionStart, selectionEnd } = name ?? {};
    draw();
    if (name && focus === name && name.isConnected) {
      name.focus();
      name.setSelectionRange(selectionStart, selectionEnd);
    } else if (owner && focus.dataset.focus) {
      const key = owner.dataset.id ? `[data-id="${CSS.escape(owner.dataset.id)}"]` : `[data-group="${CSS.escape(owner.dataset.group)}"]`;
      rows.querySelector(`${key} [data-focus="${focus.dataset.focus}"]`)?.focus({ preventScroll: true });
    }
  }
}

// Where `id` lands in `order`: before `over`, or after it when `below`, or after the last
// when `over` is null; as the `before` the kernel's move and place take, or null where it
// would stay where it is.
export function placed(id, order, over, below) {
  if (over === id || (over !== null && !order.includes(over))) return null;
  const rest = order.filter((each) => each !== id);
  const before = over === null ? null : rest[rest.indexOf(over) + (below ? 1 : 0)] ?? null;
  const at = order.indexOf(id);
  return at >= 0 && (order[at + 1] ?? null) === before ? null : { before };
}

// The `before` that moves `id` one place up (-1) or down (1) in `order`, or null at an end.
export function stepped(id, order, by) {
  const at = order.indexOf(id);
  if (at < 0 || at + by < 0 || at + by >= order.length) return null;
  return { before: by < 0 ? order[at - 1] : order[at + 2] ?? null };
}
