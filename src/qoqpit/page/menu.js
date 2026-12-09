// A menu of the lists of notes and sessions and the note's page, opened under a button or at
// the pointer:
// rows of actions, a heading over a part, a line between parts, and a row that opens a
// further list in its place with a way back. Escape, a click outside and a resize close it;
// ↑ and ↓ move between its rows. And the field a name is written in, in place.

import { icon } from './icons.js';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// An item is { heading }, { line: true }, { text } (a quiet line), { node } (an element of
// its own, such as a segmented control), or a row:
// { label, action, icon, mark, description, value, key, keys, danger, current, disabled, items }:
// an icon by its name in icons.js or a drawn mark before the label, a muted line under it, a
// muted value or a key after it (with `keys`, its `aria-keyshortcuts`, the key is not read as
// part of the name), a check when it is the current choice, greyed and doing nothing when
// disabled, and `items()` the further list shown in place of this one.
export class Menu {
  constructor(root = document.body) {
    this.root = root;
    this.node = element('div', 'menu');
    this.node.setAttribute('role', 'menu');
    this.node.hidden = true;
    this.node.addEventListener('keydown', (event) => this.key(event));
    root.append(this.node);
    this.anchor = null;
    this.outside = (event) => {
      if (!this.node.contains(event.target) && !this.anchor?.contains(event.target)) this.close(false);
    };
    this.resized = () => this.close(false);
  }

  get open() {
    return !this.node.hidden;
  }

  // Open `items` under `anchor`, or at `at` ({ x, y }) when given, as wide as the anchor
  // with `fit`, as a select's list is; over it with `above` and ending where it ends with
  // `end`, as a menu of a field at the bottom is; the focus stays where it is without
  // `focus`, as a phone's keyboard stays up for its field, and goes to the current choice
  // with `focus: 'current'`; the same anchor again closes it.
  show({ anchor, at = null, label, items, fit = false, above = false, end = false, focus = true }) {
    const again = this.open && this.anchor === anchor && at === null;
    this.close(false);
    if (again) return;
    this.anchor = anchor;
    this.at = at;
    this.above = above;
    this.end = end;
    this.focus = focus;
    this.label = label;
    this.node.hidden = false;
    this.node.style.width = fit ? `${anchor.offsetWidth}px` : '';
    this.node.style.maxWidth = fit ? 'calc(100vw - 2 * var(--space-4))' : '';
    anchor.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', this.outside, true);
    window.addEventListener('resize', this.resized);
    this.fill(label, items, null);
  }

  fill(label, items, back) {
    this.node.setAttribute('aria-label', label);
    const rows = [];
    if (back !== null) {
      const row = this.row({ label: 'Back', icon: 'back', action: back, stay: true });
      row.classList.add('menu-back');
      rows.push(row, element('div', 'menu-heading', label));
    }
    for (const item of items) rows.push(this.item(item, label, items, back));
    this.node.replaceChildren(...rows);
    this.place();
    // The first action takes the focus or, where every row is a current choice, such as the
    // Versions of a note with one version, the first row, so that Escape and the arrows
    // reach the menu.
    const current = this.focus === 'current' ? this.node.querySelector('[aria-checked="true"]') : null;
    const first = current ?? this.node.querySelector('[role="menuitem"]:not([aria-disabled])') ?? this.node.querySelector('.menu-row');
    if (this.focus || back !== null) first?.focus({ preventScroll: true });
  }

  // Draw the open menu again with `items`, the focus kept on the control it was on.
  update(items) {
    if (!this.open) return;
    const controls = () => [...this.node.querySelectorAll('button')];
    const at = controls().indexOf(document.activeElement);
    this.fill(this.label, items, null);
    if (at >= 0) (controls()[at] ?? controls().at(-1))?.focus({ preventScroll: true });
  }

  item(item, label, items, back) {
    if (item.node !== undefined) return item.node;
    if (item.heading !== undefined) return element('div', 'menu-heading', item.heading);
    if (item.line) return element('div', 'menu-line');
    if (item.text !== undefined) return element('p', 'menu-text', item.text);
    const row = this.row(item);
    if (item.items) {
      row.setAttribute('aria-haspopup', 'menu');
      const more = icon('forward');
      more.classList.add('menu-more');
      row.append(more);
      row.addEventListener('click', () => this.fill(item.label, item.items(), () => this.fill(label, items, back)));
    }
    return row;
  }

  row({ label, action, icon: name = null, mark = null, description = null, value = null, key = null, keys = null, danger = false, current = false, disabled = false, items = null, stay = false }) {
    const row = element('button', 'menu-row');
    row.type = 'button';
    row.setAttribute('role', current ? 'menuitemradio' : 'menuitem');
    if (current) row.setAttribute('aria-checked', 'true');
    if (disabled) row.setAttribute('aria-disabled', 'true');
    row.classList.toggle('danger', danger);
    row.classList.toggle('two', description !== null);
    if (name !== null) row.append(icon(name));
    if (mark !== null) row.append(mark);
    const words = element('span', 'menu-label', label);
    if (description !== null) words.append(element('span', 'muted', description));
    row.append(words);
    if (value !== null) row.append(element('span', 'menu-value', value));
    if (key !== null) {
      const cap = element('kbd', 'menu-key', key);
      if (keys !== null) {
        row.setAttribute('aria-keyshortcuts', keys);
        cap.setAttribute('aria-hidden', 'true');
      }
      row.append(cap);
    }
    if (current) {
      const check = icon('check');
      check.classList.add('menu-check');
      row.append(check);
    }
    if (items === null && !disabled) {
      row.addEventListener('click', () => {
        if (!stay) this.close(false);
        action();
      });
    }
    return row;
  }

  place() {
    const { offsetWidth: width, offsetHeight: height } = this.node;
    const box = this.at ?? (({ left, right, top, bottom }) => ({
      x: this.end ? right - width : left,
      y: this.above ? top - 4 - height : bottom + 4,
    }))(this.anchor.getBoundingClientRect());
    this.node.style.left = `${Math.max(8, Math.min(box.x, innerWidth - width - 8))}px`;
    this.node.style.top = `${Math.max(8, Math.min(box.y, innerHeight - height - 8))}px`;
  }

  key(event) {
    if (event.code === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      this.close();
    } else if (event.code === 'ArrowDown' || event.code === 'ArrowUp') {
      event.preventDefault();
      const rows = [...this.node.querySelectorAll('.menu-row')];
      const at = rows.indexOf(document.activeElement);
      const by = event.code === 'ArrowDown' ? 1 : rows.length - 1;
      rows[(at + by) % rows.length]?.focus();
    }
  }

  close(refocus = true) {
    if (!this.open) return;
    this.node.hidden = true;
    this.node.replaceChildren();
    this.anchor.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', this.outside, true);
    window.removeEventListener('resize', this.resized);
    if (refocus && this.anchor.isConnected) this.anchor.focus();
  }
}

// A field for a name written in place: Enter and leaving it keep the name, Escape leaves
// the old one; `done(name)` gets the name kept, or null.
export function nameField({ value, label, limit, done }) {
  const input = element('input', 'rename');
  input.value = value;
  input.maxLength = limit;
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.setAttribute('aria-label', label);
  let finished = false;
  const finish = (keep) => {
    if (finished) return;
    finished = true;
    done(keep ? input.value.trim() : null);
  };
  input.addEventListener('keydown', (event) => {
    if (event.isComposing) return;
    event.stopPropagation();
    if (event.code === 'Enter' || event.code === 'NumpadEnter') {
      event.preventDefault();
      finish(true);
    } else if (event.code === 'Escape') {
      event.preventDefault();
      finish(false);
    }
  });
  // A field moved while its list is drawn again loses its focus for a moment and gets it
  // back at once; only a field still without it is left.
  input.addEventListener('blur', () => setTimeout(() => document.activeElement === input || finish(true)));
  input.addEventListener('click', (event) => event.stopPropagation());
  input.addEventListener('dragstart', (event) => event.preventDefault());
  return input;
}
