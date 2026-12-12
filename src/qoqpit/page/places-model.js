// The logic of the places (places.js, place-page.js, place-new.js): a
// place's state in words with its dot, its sessions and the most urgent state among them,
// what a stop or a delete would end, a refusal's reason and figures, a form's values, and a
// place's disk and memory in words. It knows nothing of the page, and names no kind of place:
// all it says of one comes from the place itself (`about`) and its provider's form.

import { urgentState } from './session-groups-model.js';

export const PLACE_TOPICS = ['kernel.places.changed', 'kernel.places.phase.changed'];
const PHASES = {
  starting: 'Starting…',
  running: 'Running',
  stopping: 'Stopping…',
  stopped: 'Stopped',
  deleting: 'Deleting…',
  gone: 'Deleted',
  unknown: 'Unknown',
};
const DOING = { starting: 'start', stopping: 'stop', deleting: 'delete' };
const ICONS = { computer: 'computer', cloud: 'globe', remote: 'terminal', container: 'boxes' };
const GB = 1e9;

// The page's icon for the drawing a place names, or the computer for one it does not know.
export function placeIcon(place) {
  return ICONS[place?.about?.icon] ?? 'computer';
}

export function placeKind(place) {
  return place?.about?.kind ?? '';
}

// The sessions of a place, not plain terminals, that have not ended.
export function placeSessions(place, sessions) {
  return sessions.filter((session) => !session.plain && session.place === place.id && session.state !== 'ended');
}

function clock(iso) {
  const at = new Date(iso);
  return Number.isNaN(at.valueOf()) ? '' : at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

// Whether a place cannot work on this computer as it stands, as the place itself says; it is
// shown quietly and can be hidden from the sidebar.
export function unavailable(place) {
  return !place.reachable && Boolean(place.unavailable) && (place.machine?.phase ?? 'running') === 'running';
}

// A place's state: `label` in words, `dot` for its dot (a session's state, `failed` when it
// cannot be reached, or `unavailable` when it cannot work on this computer), `settling` while
// its machine changes, and `reason` when it cannot be reached. A running place's dot is the
// most urgent state among its sessions.
export function placeState(place, sessions = []) {
  const phase = place.machine?.phase ?? null;
  if (phase !== null && phase !== 'running') {
    const stopped = phase === 'stopped' && place.machine.since ? `Stopped at ${clock(place.machine.since)}` : null;
    return {
      label: stopped ?? PHASES[phase] ?? phase,
      dot: phase === 'unknown' ? 'unknown' : 'ended',
      settling: phase in DOING,
      phase,
      reason: phase === 'unknown' ? place.reason ?? null : null,
    };
  }
  if (unavailable(place)) return { label: 'Unavailable', dot: 'unavailable', settling: false, phase, reason: place.reason ?? 'It cannot work on this computer.' };
  if (!place.reachable) return { label: 'Unreachable', dot: 'failed', settling: false, phase, reason: place.reason ?? 'It does not answer.' };
  const label = phase === 'running' || place.about?.own ? 'Running' : 'Ready';
  return { label, dot: urgentState(placeSessions(place, sessions)) ?? 'idle', settling: false, phase, reason: null };
}

// The places hidden from the sidebar, kept in this browser: each place's id with the reason it
// was unavailable for when it was hidden.
export const HIDDEN_PLACES = 'qoqpit.hiddenPlaces';

export function readHidden(storage) {
  try {
    const kept = JSON.parse(storage.getItem(HIDDEN_PLACES) ?? '{}');
    return kept !== null && typeof kept === 'object' && !Array.isArray(kept) ? kept : {};
  } catch {
    return {};
  }
}

// Whether a place stays out of the sidebar: hidden, and still unavailable for that reason.
export function isHidden(place, hidden) {
  return unavailable(place) && Object.hasOwn(hidden, place.id) && hidden[place.id] === place.reason;
}

// The hidden places that stay hidden once the places are read: one whose reason went away
// comes back and is forgotten; one not listed now is kept as it was.
export function stillHidden(places, hidden) {
  const listed = new Map(places.map((place) => [place.id, place]));
  return Object.fromEntries(Object.entries(hidden).filter(([id]) => !listed.has(id) || isHidden(listed.get(id), hidden)));
}

// What a settling place waits for, in a sentence.
export function settlingText(place) {
  const doing = DOING[place.machine?.phase];
  const who = placeKind(place) || 'Its service';
  return doing ? `Waiting for ${who} to ${doing} this machine. This page updates by itself; you can stay here or go on working.` : '';
}

// What a machine that stopped under its sessions left behind, in a sentence: the sessions
// it interrupted and how to go on; null when it interrupted none.
export function stoppedText(place, sessions) {
  if (place.machine?.phase !== 'stopped') return null;
  const cut = placeSessions(place, sessions).filter((session) => session.state === 'interrupted');
  if (cut.length === 0) return null;
  return cut.length === 1
    ? `${cut[0].name} was interrupted. Start the machine, then resume it.`
    : `Its ${cut.length} sessions were interrupted. Start the machine, then resume them.`;
}

// What the place offers now: start and stop for a machine that is not the kernel's, delete
// for a place Qoqpit made, each off while it settles.
export function placeActions(place) {
  const phase = place.machine?.phase ?? null;
  const own = Boolean(place.about?.own || place.machine?.protected);
  const settling = phase in DOING;
  const actions = [];
  if (phase !== null && !own && phase !== 'gone') {
    const running = ['running', 'starting'].includes(phase);
    actions.push({ action: running ? 'stop' : 'start', label: running ? 'Stop' : 'Start', disabled: settling || phase === 'unknown' });
  }
  if (place.about?.delete && !own && phase !== 'gone') {
    actions.push({ action: 'delete', label: 'Delete', danger: true, disabled: phase === 'deleting' });
  }
  return actions;
}

// What the confirmation before a stop or a delete says: its title, what it does, the
// sessions it would end, and its button.
export function confirmation(place, action, sessions) {
  const ending = placeSessions(place, sessions).filter((session) => !['interrupted', 'unknown'].includes(session.state));
  if (action === 'stop') {
    return {
      title: `Stop “${place.name}”?`,
      text: ending.length ? 'Its files stay, and it can be started again. These sessions stop until then:' : 'Its files stay, and it can be started again.',
      sessions: ending,
      button: 'Stop machine',
      danger: false,
    };
  }
  const effect = place.about?.delete?.effect ?? '';
  return {
    title: `Delete “${place.name}”?`,
    text: ending.length ? `${effect} These sessions end:` : effect,
    sessions: ending,
    button: place.about?.delete?.action ?? 'Delete',
    danger: true,
  };
}

// A refusal of the service behind a place, as the kernel gives it: its reason and, when the
// provider said them and its reason does not, the figures of its limit.
export function refusal(error) {
  const data = error?.data ?? {};
  const reason = data.reason ?? error?.reason ?? error?.message ?? String(error);
  const counted = Number.isInteger(data.count) && Number.isInteger(data.limit) && !String(reason).includes(`${data.count} of ${data.limit}`);
  const kind = typeof data.kind === 'string' ? `${data.kind} ` : '';
  return { reason, counts: counted ? `${data.count} of ${data.limit} ${kind}in use` : null };
}

// The fields of a form as the kernel's `places.create` takes them: `name`, and the others
// as options, an empty one left out.
export function formValues(provider, values) {
  const options = {};
  for (const field of provider.form.fields) {
    const value = (values[field.key] ?? '').trim();
    if (field.key !== 'name' && value !== '') options[field.key] = value;
  }
  return { provider: provider.id, name: (values.name ?? '').trim(), options };
}

// The providers that offer a form, which New place lists as kinds.
export function kinds(providers) {
  return providers.filter((provider) => provider.form);
}

function gigabytes(bytes) {
  const value = bytes / GB;
  return value >= 10 ? String(Math.round(value)) : value.toFixed(1).replace(/\.0$/, '');
}

// A place's disk, memory and processor as its page shows them, from the Place state plugin's figures:
// each with its label, its share in use, "38 of 40 GB", its warning and its detail; or why
// they were not measured.
export function resources(figures) {
  if (!figures) return null;
  const rows = [];
  if (figures.disk) {
    const { used, free } = figures.disk;
    rows.push({ label: 'Disk', share: used / ((used + free) || 1), value: `${gigabytes(used)} of ${gigabytes(used + free)} GB`, warning: figures.diskWarning ?? null, detail: figures.diskDetail ?? '' });
  }
  if (figures.memory) {
    const { total, available } = figures.memory;
    const used = Math.max(0, total - available);
    rows.push({ label: 'Memory', share: used / (total || 1), value: `${gigabytes(used)} of ${gigabytes(total)} GB`, warning: figures.memoryWarning ?? null, detail: figures.memoryDetail ?? '' });
  }
  if (figures.cpu) {
    const { busy, cores } = figures.cpu;
    rows.push({ label: 'CPU', share: busy, value: `${Math.round(busy * 100)}% of ${cores} ${cores === 1 ? 'core' : 'cores'}`, warning: null, detail: figures.cpuDetail ?? '' });
  }
  const unmeasured = figures.state === 'measured' ? null : figures.reason ?? null;
  return { rows, unmeasured };
}
