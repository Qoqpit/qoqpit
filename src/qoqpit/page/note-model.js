// The notes as the page keeps them: every note the kernel lists, without its content, kept
// current by kernel.notes.changed and kernel.notes.removed; which of them the chosen session
// holds; which one is open for each session; and the version of each note the person last
// had open, kept in this browser, which tells what to mark as changed since.

export const NOTE_TOPICS = ['kernel.notes.changed', 'kernel.notes.removed'];
const SEEN_KEY = 'qoqpit.notesSeen';
const OPEN_KEY = 'qoqpit.notesOpen';

function readMap(storage, key) {
  try {
    const value = JSON.parse(storage.getItem(key) ?? '{}');
    return value !== null && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}

function keepMap(storage, key, change) {
  storage.setItem(key, JSON.stringify(change(readMap(storage, key))));
}

// The version of each note the person last had open, by the note's id.
export function readSeen(storage) {
  return readMap(storage, SEEN_KEY);
}

export function keepSeen(storage, id, version) {
  keepMap(storage, SEEN_KEY, (seen) => ({ ...seen, [id]: Math.max(version, seen[id] ?? 0) }));
}

export function forgetSeen(storage, id) {
  keepMap(storage, SEEN_KEY, ({ [id]: _gone, ...rest }) => rest);
}

// Whether the note has a version the person has not had open.
export function unseen(note, seen) {
  return !Number.isInteger(seen[note.id]) || seen[note.id] < note.version;
}

// The version to mark changes against when the note is opened: the one last had open,
// while it is older than the note's; null when there is nothing to mark.
export function markBase(note, seen) {
  const version = seen[note.id];
  return Number.isInteger(version) && version >= 1 && version < note.version ? version : null;
}

// The note open for each session, by the session's id.
export function readOpen(storage) {
  return readMap(storage, OPEN_KEY);
}

export function keepOpen(storage, session, id) {
  keepMap(storage, OPEN_KEY, (open) => ({ ...open, [session]: id }));
}

// The notes `session` holds, the oldest first.
export function heldBy(notes, session) {
  if (session === null) return [];
  const held = [...notes.values()].filter((note) => note.holders.includes(session.id));
  return held.sort((a, b) => a.created.localeCompare(b.created) || a.id.localeCompare(b.id));
}

// Labels for the notes the chosen session could attach, including notes held by nobody.
export function attachChoices(notes, session, nameOf) {
  return [...notes.values()]
    .filter((note) => !note.holders.includes(session))
    .sort((a, b) => a.title.localeCompare(b.title))
    .map((note) => {
      const holders = note.holders.map((id) => nameOf(id) ?? 'a removed session');
      return {
        id: note.id,
        label: `${note.title} — ${holders.join(', ') || 'No session holds this note'}`,
      };
    });
}

// What deleting says of the sessions that hold the note: those besides `session`, or all
// with null.
export function deleteDetail(note, session) {
  const others = note.holders.filter((holder) => holder !== session).length;
  const kind = session === null ? 'session' : 'other session';
  const sharing = others === 0 && session === null
    ? 'No session holds this note.'
    : `${others} ${kind}${others === 1 ? ' holds' : 's hold'} this note.`;
  return `${sharing} Deleting removes it for every session, including all kept versions. It cannot be undone.`;
}

// The note to show of those `held`: the one open before, while it is held, else the newest
// written.
export function openNote(held, stored) {
  const kept = held.find((note) => note.id === stored);
  if (kept !== undefined) return kept;
  return [...held].sort((a, b) => b.updated.localeCompare(a.updated))[0] ?? null;
}

// Whether a change should open the note by itself: a note just created by the agent of the
// session the person is looking at.
export function opensItself(change, session) {
  return session !== null && change.change === 'created' && change.note.writer === session.id;
}
