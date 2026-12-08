// Where a drag in the list of every note (note-list.js) lands: a note onto a group joins it,
// onto another note in no group makes a new group of the two, and elsewhere in the list
// leaves its group; a group's head moves the group before or after another. Dragging itself
// is list-drag.js; where each lands is decided in note-list-model.js.

import { groupDrop, noteDrop } from './note-list-model.js';

// The landing under the pointer, with the part of the list to mark, or null.
export function noteTarget(list, event, dragged) {
  const { groups, rows } = list;
  const part = event.target.closest('.note-group');
  if (dragged.group !== undefined) {
    const over = part?.dataset.group || null;
    const box = part?.getBoundingClientRect();
    const below = box ? event.clientY > (box.top + box.bottom) / 2 : true;
    const landing = groupDrop(dragged.group, groups.map((group) => group.id), over, below);
    const marked = part ?? [...rows.querySelectorAll('.note-group')].at(-1);
    return landing && { landing, node: marked, mark: below ? 'below' : 'above' };
  }
  const row = event.target.closest('.note-row');
  const over = part ? { group: part.dataset.group } : row ? { note: row.dataset.id } : {};
  const landing = over.group === '' ? null : noteDrop(dragged.note, groups, over);
  const marked = part?.querySelector('.note-group-head') ?? row ?? rows;
  return landing && { landing, node: marked, mark: part || row ? 'into' : 'below' };
}

export function noteLanding(list, landing, { note, group }) {
  if (group !== undefined) list.act('kernel.noteGroups.move', { id: group, ...landing });
  else if (landing.kind === 'join') list.place(note, landing.group);
  else if (landing.kind === 'leave') list.place(note, null);
  else list.newGroup(landing.notes);
}
