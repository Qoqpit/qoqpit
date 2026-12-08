// The words and rows of a change to a running session (`kernel.sessions.change`): its model
// and reasoning effort, which the model chip changes (model-menu.js), and its auto-compact
// size, which the context ring's panel changes (context-ring.js), where a harness with
// `compactKept` also keeps it for that model. A change made while the agent works waits,
// shown with its reason, and can be withdrawn; the outcome or the refusal is said under it.

import { effortName } from './model-name.js';

export const CHANGE_TOPICS = ['kernel.sessions.changes.changed'];
export const RUNNING = ['idle', 'working', 'waiting'];
const WORDS = { model: 'Model', effort: 'Effort', compact: 'Auto-compact' };

function waitingOf(options, kind) {
  return options.waiting.find((change) => change.kind === kind) ?? null;
}

// The model an effort is chosen for: one that waits to be set, else the one in use.
function chosenModel(options) {
  const id = waitingOf(options, 'model')?.value ?? options.model;
  return options.models.find((model) => model.id === id) ?? null;
}

// The panel's rows, one per kind the session can change now, each with its choices, the
// value it shows (a waiting change's, else the one in use) and whether one waits.
export function changeRows(options) {
  const model = chosenModel(options);
  const efforts = model?.efforts?.length
    ? model.efforts.map((value) => ({ value, label: effortName(value) }))
    : options.efforts;
  const applied = options.last?.outcome === 'applied' ? options.last : null;
  const inUse = {
    model: options.model,
    effort: options.effort,
    compact: applied?.kind === 'compact' ? applied.value : null,
  };
  const choices = {
    model: options.models.map(({ id, name }) => ({ value: id, label: name })),
    effort: efforts,
    compact: options.compact,
  };
  return options.kinds
    .filter((kind) => choices[kind]?.length > 0)
    .map((kind) => {
      const waiting = waitingOf(options, kind);
      const value = waiting?.value ?? inUse[kind] ?? '';
      const known = choices[kind].some((choice) => choice.value === value);
      return { kind, label: WORDS[kind], choices: choices[kind], value: known ? value : '', waiting: waiting !== null };
    });
}

// The waiting changes as the panel lists them: what, and why it still waits.
export function waitingLines(options) {
  return options.waiting.filter((change) => change.kind in WORDS).map((change) => ({
    kind: change.kind,
    text: `${WORDS[change.kind]} → ${change.label}`,
    reason: change.reason,
  }));
}

// Where the harness named `name` keeps an auto-compact size past the session.
export function keptWhere(name) {
  return `${name || 'The agent'} keeps this size for that model on this computer and account, past this session.`;
}

// What the panel says under its rows: the newest outcome, a refusal with its reason. A size
// the harness keeps past the session is not said to be for it; the note above says where.
export function outcomeLine(options) {
  const last = options.last;
  if (!last || !(last.kind in WORDS)) return null;
  if (last.outcome === 'applied') {
    const kept = last.kind === 'compact' && options.compactKept;
    return { text: `${WORDS[last.kind]} set to ${last.label}${kept ? '.' : ' for this session.'}`, failed: false };
  }
  return { text: `${WORDS[last.kind]} not set to ${last.label}: ${last.reason ?? 'the outcome is unclear'}`, failed: true };
}
