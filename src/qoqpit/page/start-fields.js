// What a new session starts with besides its model: its reasoning effort, permission mode
// and auto-compact size. Each offers only what the harness and the chosen model take, as
// the kernel reads them from the harness (its `start` capability and each model's
// `efforts`), with "Default" first, which leaves the choice to the harness; a harness that
// names its own default, `permissionDefault` (the mode in which its agent may do the most)
// or `compactDefault`, offers that field's choices alone and starts with its default until
// another is picked. The New session form and Settings → Default sessions both draw them; a
// permission mode in which the agent acts without asking says so under its field. In the
// form they sit under Advanced, whose summary names what the session starts with.

import { effortName } from './model-name.js';

export const DEFAULT = { value: '', label: 'Default' };
export const FIELDS = [
  { name: 'effort', label: 'Effort' },
  { name: 'permissionMode', label: 'Permission mode' },
  { name: 'compact', label: 'Auto-compact' },
];

export function compactName(size) {
  return size === 'auto' ? 'Auto' : size;
}

// The choices of each field for a new session of `harness` with `model` (one a model
// source lists, or null for the default model), each field's `defaults` value chosen
// where it is offered. A field whose default the harness names (`permissionDefault`,
// `compactDefault`) offers no "Default": the harness's default is chosen instead.
export function startChoices(harness, model, defaults = {}) {
  const start = harness?.capabilities?.start ?? { efforts: [], permissionModes: [], compact: [] };
  const efforts = model?.efforts?.length ? model.efforts : start.efforts;
  const offered = {
    effort: efforts.map((value) => ({ value, label: effortName(value) })),
    permissionMode: start.permissionModes.map((mode) => ({ value: mode.id, label: mode.name, mode })),
    compact: start.compact.map((value) => ({ value, label: compactName(value) })),
  };
  const fallback = {
    permissionMode: start.permissionDefault ?? null,
    compact: start.compactDefault ?? null,
  };
  return Object.fromEntries(FIELDS.map(({ name }) => {
    const choices = offered[name];
    const own = fallback[name] ?? null;
    const known = (value) => choices.some((choice) => choice.value === value);
    const chosen = known(defaults[name]) ? defaults[name] : known(own) ? own : '';
    const listed = choices.length && !known(own) ? [DEFAULT, ...choices] : choices;
    return [name, { choices: listed, chosen }];
  }));
}

// What is said under the permission mode: what the agent may do in it, in plain words,
// and whether it acts without asking first; null for the harness's own.
export function modeNote(choices, value) {
  const mode = choices.permissionMode.choices.find((choice) => choice.value === value)?.mode;
  if (!mode) return null;
  return { text: mode.note, unattended: mode.unattended };
}

// What Advanced's summary names: the chosen model's name (`model`, null for the default
// model), the effort, a permission mode and auto-compact size other than the default, the
// place and, when chosen, a worktree and PRoot.
export function startSummary({ model, effort, permissionMode, compact, place, worktree, proot }, choices) {
  const label = (name, value) => choices?.[name]?.choices.find((choice) => choice.value === value)?.label;
  const parts = [model ?? 'Default model'];
  if (effort) parts.push(`${label('effort', effort) ?? effort} effort`);
  if (permissionMode) parts.push(label('permissionMode', permissionMode) ?? permissionMode);
  if (compact) parts.push(`auto-compact ${label('compact', compact) ?? compact}`);
  if (place) parts.push(place);
  if (worktree) parts.push('worktree');
  if (proot) parts.push('PRoot');
  return parts.join(' · ');
}

// Fill each field of `root` (a select named after it, in a `[data-start]` wrapper) with
// its choices, hiding a field the harness does not offer.
export function fillStart(root, choices) {
  for (const { name } of FIELDS) {
    const wrapper = root.querySelector(`[data-start="${name}"]`);
    const select = wrapper.querySelector('select');
    const { choices: offered, chosen } = choices[name];
    select.replaceChildren(...offered.map(({ value, label }) => new Option(label, value)));
    select.value = chosen;
    wrapper.hidden = offered.length === 0;
  }
}

export function showModeNote(note, choices, value) {
  const said = modeNote(choices, value);
  note.hidden = said === null;
  note.textContent = said?.text ?? '';
  note.classList.toggle('attention', said?.unattended === true);
}

// The fields in the New session form. They are drawn again when the harness or the model
// changes: the harness's defaults (`kernel.sessionDefaults.list`) are chosen for a harness
// newly chosen, and the person's own choices are kept while they are still offered.
export class StartFields {
  constructor(form, { harnesses, model, defaults }) {
    this.form = form;
    this.harnesses = harnesses;
    this.model = model;
    this.defaults = defaults;
    this.note = form.querySelector('.mode-note');
    this.line = form.querySelector('.advanced-summary');
    this.drawn = null;
    this.drawing = 0;
    form.elements.model.addEventListener('change', () => this.draw());
    for (const { name } of FIELDS) form.elements[name].addEventListener('change', () => this.show());
  }

  // Choose the harness's defaults at the next drawing, as when the form opens.
  reset() {
    this.drawn = null;
  }

  async draw() {
    const drawing = ++this.drawing;
    const { harness } = this.form.elements;
    const kept = (await this.defaults())?.harnesses?.find((entry) => entry.harness === harness.value) ?? {};
    if (drawing !== this.drawing) return;
    const current = Object.fromEntries(FIELDS.map(({ name }) => [name, this.form.elements[name].value]));
    const chosen = this.drawn === harness.value ? current : kept;
    this.drawn = harness.value;
    this.choices = startChoices(this.chosenHarness(), this.model(), chosen);
    fillStart(this.form, this.choices);
    this.show();
  }

  chosenHarness() {
    return this.harnesses()?.find(({ id }) => id === this.form.elements.harness.value) ?? null;
  }

  // Say under the permission mode what it lets the agent do, and in Advanced's summary
  // what the session starts with; a plain terminal names only its place.
  show() {
    const { place, workspace, runInProot } = this.form.elements;
    const where = place.selectedOptions[0]?.textContent ?? null;
    if (this.form.classList.contains('plain-terminal') || !this.choices) {
      this.line.textContent = where ?? '';
      return;
    }
    const values = Object.fromEntries(FIELDS.map(({ name }) => [name, this.form.elements[name].value]));
    showModeNote(this.note, this.choices, values.permissionMode);
    const model = this.model()?.name ?? null;
    const worktree = workspace.value === 'worktree';
    this.line.textContent = startSummary({ model, ...values, place: where, worktree, proot: runInProot.checked }, this.choices);
  }
}
