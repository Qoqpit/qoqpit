// The person's order of the sessions and their groups (session-groups.js), as logic that
// knows nothing of the page: the list as the kernel keeps it (kernel.sessionGroups.*) with
// the sessions the page knows, the most urgent state of a folded group, and where a dragged
// or stepped session or group lands.

import { placed, stepped } from './list-groups.js';

export const SESSION_GROUP_TOPICS = ['kernel.sessionGroups.changed'];
const URGENCY = ['waiting', 'interrupted', 'unknown', 'working', 'starting', 'idle', 'ended'];

// The kernel's units ({ session } or { group }) with the sessions the page knows, the oldest
// first: { session } or { group, sessions }, each session once, one the kernel did not list
// yet after the rest, a fork it did not list yet right after its original, and one the page
// does not know left out.
export function arrange(units, sessions) {
  const known = new Map(sessions.map((session) => [session.id, session]));
  const placedIds = new Set();
  const take = (id) => {
    if (!known.has(id) || placedIds.has(id)) return [];
    placedIds.add(id);
    return [known.get(id)];
  };
  const arranged = units.flatMap((unit) => (unit.group
    ? [{ group: unit.group, sessions: unit.group.sessions.flatMap(take) }]
    : take(unit.session).map((session) => ({ session }))));
  const loose = sessions.filter((session) => !placedIds.has(session.id) && !afterOriginal(arranged, session));
  return [...arranged, ...loose.map((session) => ({ session }))];
}

// Put a fork right after its original in `arranged`, in its group or in none; false where
// it is no fork or its original is not there.
function afterOriginal(arranged, session) {
  const original = session.fork?.session;
  if (!original) return false;
  for (const [at, unit] of arranged.entries()) {
    const index = unit.group ? unit.sessions.findIndex((each) => each.id === original) : -1;
    if (index >= 0) {
      unit.sessions.splice(index + 1, 0, session);
      return true;
    }
    if (unit.session?.id === original) {
      arranged.splice(at + 1, 0, { session });
      return true;
    }
  }
  return false;
}

// The draft of a new group, its name being asked, in place of the unit `before` (at the top
// without it), holding the sessions it is made with.
export function withDraft(arranged, draft) {
  if (draft === null) return arranged;
  const taken = new Set(draft.sessions);
  const members = flat(arranged).filter((session) => taken.has(session.id));
  const unit = { group: { id: '', name: 'New group', open: true, sessions: draft.sessions }, sessions: members };
  const rest = [];
  for (const each of arranged) {
    if (keyOf(each) === draft.before) rest.push(unit);
    if (each.group) rest.push({ ...each, sessions: each.sessions.filter((session) => !taken.has(session.id)) });
    else if (!taken.has(each.session.id)) rest.push(each);
  }
  return rest.includes(unit) ? rest : [unit, ...rest];
}

export function keyOf(unit) {
  return unit.group ? unit.group.id : unit.session.id;
}

export function flat(arranged) {
  return arranged.flatMap((unit) => (unit.group ? unit.sessions : [unit.session]));
}

// The sessions whose rows show: those in no group and in an unfolded one.
export function shown(arranged) {
  return arranged.flatMap((unit) => (unit.group ? (unit.group.open ? unit.sessions : []) : [unit.session]));
}

export function groupOf(arranged, id) {
  return arranged.find((unit) => unit.group && unit.sessions.some((session) => session.id === id))?.group ?? null;
}

// The state a folded group shows: the most urgent among its sessions, or null.
export function urgentState(sessions) {
  return URGENCY.find((state) => sessions.some((session) => session.state === state)) ?? null;
}

// The kernel call a drop makes, or null where nothing would change. `dragged` is { session }
// or { group }; `target` is { kind, ref, group, below }: `above` or `below` the session or
// group `ref` in the list, `join` the group `group` (before or after its session `ref`, or
// at its end), `make` a group with the session `ref`, or `end`, after the last.
export function landing(dragged, arranged, target) {
  const keys = arranged.map(keyOf);
  const ref = target.ref ?? null;
  if (dragged.group !== undefined) {
    if (target.kind === 'join' || target.kind === 'make') return null;
    const at = placed(dragged.group, keys, ref, target.kind !== 'above');
    return at && { method: 'kernel.sessionGroups.move', params: { id: dragged.group, ...at } };
  }
  const id = dragged.session;
  if (target.kind === 'make') return ref === id ? null : { make: { sessions: [ref, id], before: ref } };
  if (target.kind === 'join') {
    const members = arranged.find((unit) => unit.group?.id === target.group)?.sessions.map((s) => s.id) ?? [];
    const at = placed(id, members, ref, ref === null || target.below);
    return at && { method: 'kernel.sessionGroups.place', params: { session: id, group: target.group, ...at } };
  }
  const at = placed(id, keys, ref, target.kind !== 'above');
  return at && { method: 'kernel.sessionGroups.place', params: { session: id, ...at } };
}

// The kernel call that moves a session or group one place up (-1) or down (1) within its
// group or the list, or null at an end.
export function step(dragged, arranged, by) {
  const keys = arranged.map(keyOf);
  if (dragged.group !== undefined) {
    const at = stepped(dragged.group, keys, by);
    return at && { method: 'kernel.sessionGroups.move', params: { id: dragged.group, ...at } };
  }
  const group = groupOf(arranged, dragged.session);
  const order = group ? arranged.find((unit) => unit.group === group).sessions.map((s) => s.id) : keys;
  const at = stepped(dragged.session, order, by);
  const into = group ? { group: group.id } : {};
  return at && { method: 'kernel.sessionGroups.place', params: { session: dragged.session, ...into, ...at } };
}
