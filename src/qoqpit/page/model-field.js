// The Model field of the New session form. A harness that reads its own login's models on
// each computer and account offers its default model while they are read, says so, and
// says why they could not be read; the person can have them read again.

import { icon } from './icons.js';

// The models offered for a new session, one group per model source of the harness: its
// default model, which the harness chooses, then each of its models. A source that cannot
// be used is disabled with its reason. The harness's default model in Settings → Default
// sessions (`wanted`) is chosen first where it is offered, else the default source's
// default model.
export function modelChoices({ sources, default: preferred }, wanted = null) {
  const groups = sources.map((source) => ({
    label: source.usable ? source.name : `${source.name} (${source.reason})`,
    disabled: !source.usable,
    choices: [
      { value: JSON.stringify({ source: source.id }), label: 'Default model' },
      ...source.models.map((model) => ({
        value: JSON.stringify({ source: source.id, model: model.id }),
        label: model.name,
      })),
    ],
  }));
  const usable = groups.filter((group) => !group.disabled);
  const first = groups[sources.findIndex((source) => source.id === preferred)];
  const group = first && !first.disabled ? first : usable[0];
  const source = sources[groups.indexOf(group)]?.id;
  const kept = wanted?.model ? JSON.stringify({ source, model: wanted.model }) : null;
  const offered = group?.choices.some((choice) => choice.value === kept);
  return { groups, chosen: offered ? kept : group?.choices[0].value ?? null };
}

// What the field says under it: that the models are being read, or why they could not be.
export function modelStatus(harness, list) {
  if (list === null) return harness?.capabilities?.readsModels ? { text: `Reading ${harness.name}'s models…`, failed: false } : null;
  const reason = list.sources.find((source) => source.modelsReason)?.modelsReason;
  return reason ? { text: `${reason.replace(/\.$/, '')}. Only the default model is offered.`, failed: true } : null;
}

export class ModelField {
  constructor(kernel, form, harnesses, defaults) {
    this.kernel = kernel;
    this.form = form;
    this.harnesses = harnesses;
    this.defaults = defaults;
    this.list = null;
    this.select = form.elements.model;
    this.status = form.querySelector('.model-status');
    this.again = form.querySelector('.model-again');
    this.again.append(icon('refresh'));
    this.again.addEventListener('click', () => this.load({ fresh: true }));
    this.reading = 0;
  }

  // Read the model sources of the chosen harness in the chosen place and account, again
  // when `fresh`. A reading that fails, or that a newer one overtook, leaves the field as
  // it is: empty, or the default model while the harness reads its models. The field
  // tells of each change (`change`), for the fields that depend on the model.
  async load({ fresh = false } = {}) {
    const { harness, place, runInProot } = this.form.elements;
    const reading = ++this.reading;
    const chosen = this.harnesses()?.find(({ id }) => id === harness.value);
    const reads = chosen?.capabilities?.readsModels === true;
    this.select.replaceChildren(...(reads ? [new Option('Default model', '')] : []));
    this.list = null;
    this.select.dispatchEvent(new Event('change'));
    this.again.hidden = !reads;
    this.again.disabled = true;
    this.show(modelStatus(chosen, null));
    if (!harness.value || !place.value) return;
    try {
      const [list, defaults] = await Promise.all([
        this.kernel.call('kernel.modelSources.list',
          { harness: harness.value, place: place.value, runInProot: runInProot.checked, fresh }),
        this.defaults(),
      ]);
      if (reading !== this.reading) return;
      const wanted = defaults?.harnesses?.find((entry) => entry.harness === harness.value);
      this.list = list;
      fillGroups(this.select, modelChoices(list, wanted));
      this.select.dispatchEvent(new Event('change'));
      this.show(modelStatus(chosen, list));
    } catch {
      // Without the list the kernel's settings choose the source and the model.
      if (reading === this.reading) this.show(null);
    } finally {
      if (reading === this.reading) this.again.disabled = false;
    }
  }

  // The chosen model as its source lists it, with the efforts it takes; null for a
  // default model.
  chosen() {
    if (!this.list || !this.select.value) return null;
    const { source, model } = JSON.parse(this.select.value);
    return this.list.sources.find(({ id }) => id === source)?.models.find(({ id }) => id === model) ?? null;
  }

  show(status) {
    this.status.hidden = status === null;
    this.status.textContent = status?.text ?? '';
    this.status.classList.toggle('failed', status?.failed === true);
  }
}

function fillGroups(select, { groups, chosen: first }) {
  select.replaceChildren(
    ...groups.map(({ label, disabled, choices }) => {
      const group = document.createElement('optgroup');
      group.label = label;
      group.disabled = disabled;
      group.append(...choices.map(({ value, label: text }) => new Option(text, value)));
      return group;
    }),
  );
  if (first !== null) select.value = first;
}
