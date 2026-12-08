// Dragging in a list with groups, the notes' (note-drag.js) and the sessions'
// (session-groups.js): the part of the list a dragged item or group would land on is marked
// before it is dropped, the list scrolls while the pointer is near its top or bottom, and a
// change to the list that comes during a drag is drawn once the drag is over. The list says
// where a drag lands (`target`) and what a drop does (`drop`).

const EDGE = 32;
const STEP = 12;

export class ListDrag {
  // `target(event, dragged)` gives { landing, node, mark } (mark: into, above or below) or
  // null where a drop would change nothing; `drop(landing, dragged)` acts on it.
  constructor({ rows, target, drop, redraw, menu }) {
    Object.assign(this, { rows, target, drop, redraw, menu });
    this.dragged = null;
    this.owed = false;
    this.rows.addEventListener('dragover', (event) => this.over(event));
    this.rows.addEventListener('dragleave', (event) => this.rows.contains(event.relatedTarget) || this.mark(null));
    this.rows.addEventListener('drop', (event) => this.dropped(event));
  }

  // Whether a drawing has to wait for the drag to end.
  owes() {
    if (this.dragged !== null) this.owed = true;
    return this.dragged !== null;
  }

  // Let `node` be dragged as `dragged`.
  follow(node, dragged) {
    node.addEventListener('dragstart', (event) => this.start(event, node, dragged));
    node.addEventListener('dragend', () => this.end(node));
  }

  start(event, node, dragged) {
    if (event.target !== node) return;
    this.menu.close(false);
    this.dragged = dragged;
    event.dataTransfer.setData('text/plain', Object.values(dragged)[0]);
    event.dataTransfer.effectAllowed = 'move';
    node.classList.add('dragging');
  }

  end(node) {
    node.classList.remove('dragging');
    this.mark(null);
    this.dragged = null;
    if (this.owed) {
      this.owed = false;
      this.redraw();
    }
  }

  mark(target) {
    for (const node of [this.rows, ...this.rows.querySelectorAll('.drop-into, .drop-above, .drop-below')]) {
      node.classList.remove('drop-into', 'drop-above', 'drop-below');
    }
    target?.node?.classList.add(`drop-${target.mark}`);
  }

  // Near the list's top or bottom edge, it scrolls towards it.
  scroll(event) {
    const { top, bottom } = this.rows.getBoundingClientRect();
    if (event.clientY < top + EDGE) this.rows.scrollTop -= STEP;
    else if (event.clientY > bottom - EDGE) this.rows.scrollTop += STEP;
  }

  over(event) {
    if (this.dragged === null) return;
    this.scroll(event);
    const target = this.target(event, this.dragged);
    this.mark(target);
    if (target === null) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  }

  dropped(event) {
    const target = this.dragged === null ? null : this.target(event, this.dragged);
    this.mark(null);
    if (target === null) return;
    event.preventDefault();
    const { dragged } = this;
    this.dragged = null;
    this.owed = false;
    this.drop(target.landing, dragged);
  }
}
