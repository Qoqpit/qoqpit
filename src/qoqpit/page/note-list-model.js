// The list of every note in the sidebar, as logic that knows nothing of the page: the
// kernel's groups of notes (kernel.noteGroups.*) with each group's notes and the notes in
// none newest change first, the search over titles and holders' names, what a row says of
// when and by whom a note changed, and where a dragged note or group lands.

export const GROUP_TOPICS = ['kernel.noteGroups.changed'];

// Newest change first, as the kernel orders them.
export function newestFirst(notes) {
  return [...notes].sort((a, b) => Date.parse(b.updated) - Date.parse(a.updated) || b.id.localeCompare(a.id));
}

// The list in units: each group with its notes, in the kernel's order of groups, then each
// note in no group. A note a group names that is not listed is left out, and a listed note
// no group names, such as one just created, is in none.
export function arrange(notes, groups) {
  const placed = new Set();
  const units = groups.map((group) => {
    const members = group.notes.filter((id) => notes.has(id) && !placed.has(id));
    for (const id of members) placed.add(id);
    return { group, notes: newestFirst(members.map((id) => notes.get(id))) };
  });
  const loose = newestFirst([...notes.values()].filter((note) => !placed.has(note.id)));
  return [...units, ...loose.map((note) => ({ note }))];
}

// The words searched for, as the search compares them.
export function searched(text) {
  return text.trim().toLocaleLowerCase();
}

// Whether the note's title or the name of a session that holds it has the words.
export function matches(note, words, nameOf) {
  if (!words) return true;
  const names = note.holders.map((id) => nameOf(id) ?? '');
  return [note.title, ...names].some((text) => text.toLocaleLowerCase().includes(words));
}

// The units drawn for the words searched for: only the notes that match; while searching,
// a group without one is left out and one with them is open, its own fold kept for later.
export function shownUnits(units, words, nameOf) {
  return units.flatMap((unit) => {
    if (unit.note) return matches(unit.note, words, nameOf) ? [unit] : [];
    const notes = unit.notes.filter((note) => matches(note, words, nameOf));
    if (words && notes.length === 0) return [];
    return [{ group: unit.group, notes, open: Boolean(words) || unit.group.open }];
  });
}

// How long ago, as the row says it: now, minutes, hours and days, then the date.
export function ago(iso, now = Date.now()) {
  const minutes = Math.floor((now - Date.parse(iso)) / 60000);
  if (minutes < 1) return 'now';
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d`;
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

// Who wrote the note's current version: a session by its name, or another client.
export function writerName(note, nameOf) {
  return note.writer === null ? 'another client' : nameOf(note.writer) ?? 'a removed session';
}

// The line under a row's title, and its tooltip with the full time.
export function changedLine(note, nameOf, now = Date.now()) {
  const writer = writerName(note, nameOf);
  return {
    text: `${ago(note.updated, now)} · ${writer}`,
    title: `Changed ${new Date(note.updated).toLocaleString()} · written by ${writer}`,
  };
}

// The group that holds the note, or null.
export function groupOf(groups, id) {
  return groups.find((group) => group.notes.includes(id)) ?? null;
}

// Where a dragged note lands, from what is under the pointer (`over`: the group whose part
// it is in, or the note in no group it is on): on a group it joins the group, on another
// note in none it makes a new group of the two, elsewhere in the list it leaves its group;
// null where nothing would change.
export function noteDrop(id, groups, over) {
  const inGroup = groupOf(groups, id)?.id ?? null;
  if (over.group !== undefined) return over.group === inGroup ? null : { kind: 'join', group: over.group };
  if (over.note !== undefined) return over.note === id ? null : { kind: 'make', notes: [over.note, id] };
  return inGroup === null ? null : { kind: 'leave' };
}

// Where a dragged group lands: before the group whose upper half is under the pointer,
// after the one whose lower half is, after the last elsewhere; as the `before` that
// kernel.noteGroups.move takes, or null where it would not move.
export function groupDrop(id, order, over, below) {
  const rest = order.filter((each) => each !== id);
  const at = over === null ? rest.length : rest.indexOf(over) + (below ? 1 : 0);
  if (over === id || (over !== null && !rest.includes(over))) return null;
  const before = rest[at] ?? null;
  return (order[order.indexOf(id) + 1] ?? null) === before ? null : { before };
}

// The `before` that moves a group one place up (-1) or down (1), or null at an end.
export function stepped(id, order, by) {
  const at = order.indexOf(id);
  if (at < 0 || at + by < 0 || at + by >= order.length) return null;
  return { before: by < 0 ? order[at - 1] : order[at + 2] ?? null };
}
