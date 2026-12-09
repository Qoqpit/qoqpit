// Where each session's chat was left, kept in this browser (`qoqpit.chatPlaces` in
// `localStorage`) for the sessions used lately, so that a change of session, of view or a
// reload opens it there again. A place is kept by the block of the conversation at the
// list's top edge (chat-items.js marks each with `data-block`) and how far into it that
// edge was, so it holds when older history is drawn above it or the width changes. A chat
// left at its end keeps no place: it opens at its end and follows what comes.

const PLACES = 'qoqpit.chatPlaces';
const KEPT = 60;
const WRITE_AFTER = 400;

export class ChatPlaces {
  constructor(storage) {
    this.storage = storage;
    this.waiting = new Map();
    this.timer = 0;
    globalThis.addEventListener?.('pagehide', () => this.write());
  }

  stored() {
    try {
      const places = JSON.parse(this.storage.getItem(PLACES) ?? '{}');
      return typeof places === 'object' && places !== null && !Array.isArray(places) ? places : {};
    } catch {
      return {};
    }
  }

  // The place `session`'s chat was left at, or null for its end.
  get(session) {
    const place = this.waiting.has(session) ? this.waiting.get(session) : this.stored()[session];
    return typeof place?.block === 'string' && Number.isFinite(place.into) ? place : null;
  }

  // Keep `place` for `session`, or forget it with null; written a moment later, the
  // newest last and the oldest beyond the limit dropped.
  keep(session, place) {
    this.waiting.set(session, place);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.write(), WRITE_AFTER);
  }

  write() {
    clearTimeout(this.timer);
    if (this.waiting.size === 0) return;
    const places = this.stored();
    for (const [session, place] of this.waiting) {
      delete places[session];
      if (place !== null) places[session] = place;
    }
    const kept = Object.entries(places).slice(-KEPT);
    try {
      this.storage.setItem(PLACES, JSON.stringify(Object.fromEntries(kept)));
      this.waiting.clear();
    } catch {
      // Storage is off or full; the places stay in this page.
    }
  }
}

// The place `list` shows: the first block under `items` whose bottom is below the list's
// top edge, and how far into its height that edge is.
export function placeOf(list, items) {
  const top = list.getBoundingClientRect().top;
  const blocks = items.children;
  let low = 0;
  let high = blocks.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (blocks[middle].getBoundingClientRect().bottom <= top) low = middle + 1;
    else high = middle;
  }
  for (let index = low; index < blocks.length; index += 1) {
    const block = blocks[index];
    const box = block.getBoundingClientRect();
    if (block.dataset.block && box.height > 0) return { block: block.dataset.block, into: (top - box.top) / box.height };
  }
  return null;
}

// The block `place` was kept at, when it is drawn under `items`, else null.
export function placeBlock(items, place) {
  return items.querySelector(`:scope > [data-block="${CSS.escape(place.block)}"]`);
}

// Scrolls `list` so that `place` stands at its top edge again; false while the block is not
// drawn or the list is not laid out.
export function goTo(list, items, place) {
  const block = list.clientHeight === 0 ? null : placeBlock(items, place);
  if (block === null) return false;
  const box = block.getBoundingClientRect();
  const off = box.top + place.into * box.height - list.getBoundingClientRect().top;
  if (Math.abs(off) >= 1) list.scrollTop += off;
  return true;
}
