// Dragging in the list of every note (note-list.js): a note onto a group joins it, onto
// another note in no group makes a new group of the two, and elsewhere in the list leaves
// its group; a group's head moves the group before or after another. A change to the list
// that comes during a drag is drawn once the drag is over. Where each lands is decided in
// note-list-model.js.

import { groupDrop, noteDrop } from './note-list-model.js';

export class NoteDrag {
  constructor(list) {
    this.list = list;
    this.rows = list.rows;
    this.dragged = null;
    this.owed = false;
    this.rows.addEventListener('dragover', (event) => this.over(event));
    this.rows.addEventListener('dragleave', (event) => this.rows.contains(event.relatedTarget) || this.mark(null));
    this.rows.addEventListener('drop', (event) => this.drop(event));
  }

  // Whether a drawing has to wait for the drag to end.
  owes() {
    if (this.dragged !== null) this.owed = true;
    return this.dragged !== null;
  }

  // Let `node` be dragged as `dragged`: { note } or { group }.
  follow(node, dragged) {
    node.addEventListener('dragstart', (event) => this.start(event, node, dragged));
    node.addEventListener('dragend', () => this.end(node));
  }

  start(event, node, dragged) {
    if (event.target !== node) return;
    this.list.menu.close(false);
    this.dragged = dragged;
    event.dataTransfer.setData('text/plain', dragged.note ?? dragged.group);
    event.dataTransfer.effectAllowed = 'move';
    node.classList.add('dragging');
  }

  end(node) {
    node.classList.remove('dragging');
    this.mark(null);
    this.dragged = null;
    if (this.owed) {
      this.owed = false;
      this.list.draw();
    }
  }

  // Where the dragged note or group would land, with the part of the list to mark.
  target(event) {
    if (this.dragged === null) return null;
    const { groups } = this.list;
    const part = event.target.closest('.note-group');
    if (this.dragged.group !== undefined) {
      const over = part?.dataset.group || null;
      const box = part?.getBoundingClientRect();
      const below = box ? event.clientY > (box.top + box.bottom) / 2 : true;
      const landing = groupDrop(this.dragged.group, groups.map((group) => group.id), over, below);
      const marked = part ?? [...this.rows.querySelectorAll('.note-group')].at(-1);
      return landing && { landing, node: marked, mark: below ? 'below' : 'above' };
    }
    const row = event.target.closest('.note-row');
    const over = part ? { group: part.dataset.group } : row ? { note: row.dataset.id } : {};
    const landing = over.group === '' ? null : noteDrop(this.dragged.note, groups, over);
    const marked = part?.querySelector('.note-group-head') ?? row ?? this.rows;
    return landing && { landing, node: marked, mark: part || row ? 'into' : 'below' };
  }

  mark(target) {
    for (const node of [this.rows, ...this.rows.querySelectorAll('.drop-into, .drop-above, .drop-below')]) {
      node.classList.remove('drop-into', 'drop-above', 'drop-below');
    }
    target?.node?.classList.add(`drop-${target.mark}`);
  }

  over(event) {
    const target = this.target(event);
    this.mark(target);
    if (target === null) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  }

  drop(event) {
    const target = this.target(event);
    this.mark(null);
    if (target === null) return;
    event.preventDefault();
    const { landing } = target;
    const { note, group } = this.dragged;
    this.dragged = null;
    this.owed = false;
    const { list } = this;
    if (group !== undefined) list.act('kernel.noteGroups.move', { id: group, ...landing });
    else if (landing.kind === 'join') list.place(note, landing.group);
    else if (landing.kind === 'leave') list.place(note, null);
    else list.newGroup(landing.notes);
  }
}
