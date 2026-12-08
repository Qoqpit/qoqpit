// New place: the kinds the installed place plugins can make, each a card from its provider's
// form (`kernel.places.providers`), and the chosen kind's own short form, drawn from the
// fields the plugin gives, never from anything the page knows of a kind. Create place asks
// `kernel.places.create`; a refusal of the service behind the kind, such as a limit of
// machines, is shown in the dialog with its reason and figures, and what was typed stays, so
// that it can be tried again.

import { icon } from './icons.js';
import { element } from './place-page.js';
import { formValues, kinds, placeIcon, refusal } from './places-model.js';

export class NewPlace {
  // `providers()` gives the kernel's providers as last read; `created(outcome)` learns of
  // the place made.
  constructor({ kernel, root, providers, created }) {
    Object.assign(this, { kernel, providers, created });
    this.dialog = root.querySelector('#new-place-dialog');
    this.form = this.dialog.querySelector('form');
    this.cards = this.form.querySelector('.place-kind-cards');
    this.fields = this.form.querySelector('.place-fields');
    this.chosen = null;
    this.values = new Map();
    this.form.querySelector('.cancel').addEventListener('click', () => this.dialog.close());
    this.form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.create();
    });
  }

  async open() {
    try {
      const { providers } = await this.kernel.call('kernel.places.providers');
      this.offered = kinds(providers);
    } catch {
      this.offered = kinds(this.providers());
    }
    this.values = new Map();
    this.chosen = this.offered[0]?.id ?? null;
    this.showRefusal(null);
    this.draw();
    this.dialog.showModal();
    this.fields.querySelector('input, select')?.focus();
  }

  provider() {
    return this.offered.find((each) => each.id === this.chosen) ?? null;
  }

  draw() {
    this.cards.replaceChildren(...this.offered.map((provider) => this.card(provider)));
    this.form.querySelector('.place-kinds').hidden = this.offered.length === 0;
    this.form.querySelector('.place-none').hidden = this.offered.length > 0;
    this.form.querySelector('[type="submit"]').disabled = this.provider() === null;
    this.drawFields();
  }

  // A kind as the New session window's agent card: its drawing, its name and its line, or
  // why its provider cannot make a place now.
  card(provider) {
    const card = element('label', 'agent-card place-kind-card');
    const choice = element('input', '');
    Object.assign(choice, { type: 'radio', name: 'kind', value: provider.id, checked: provider.id === this.chosen });
    choice.addEventListener('change', () => this.choose(provider.id));
    const glyph = element('span', 'agent-glyph');
    glyph.append(icon(placeIcon({ about: { icon: provider.form.icon } })));
    const summary = element('span', 'agent-about place-kind-summary', provider.reason ?? provider.form.summary);
    summary.classList.toggle('warning', Boolean(provider.reason));
    card.append(choice, glyph, element('span', 'agent-name place-kind-name', provider.form.kind), summary);
    return card;
  }

  // Keep what was typed for the kind left, and show the chosen kind's fields.
  choose(id) {
    this.keepValues();
    this.chosen = id;
    this.showRefusal(null);
    this.drawFields();
  }

  keepValues() {
    if (this.chosen === null) return;
    const values = {};
    for (const field of this.fields.querySelectorAll('[name]')) values[field.name] = field.value;
    this.values.set(this.chosen, values);
  }

  drawFields() {
    const provider = this.provider();
    const kept = this.values.get(this.chosen) ?? {};
    this.fields.replaceChildren(...(provider?.form.fields ?? []).map((field) => this.field(field, kept[field.key] ?? field.value)));
  }

  // A field as the dialogs draw one (dialogs.css): its name over its control and a help line.
  field(field, value) {
    const box = element('div', 'field');
    const control = field.choices?.length ? element('select', '') : element('input', '');
    control.id = `place-field-${field.key}`;
    control.name = field.key;
    if (field.choices?.length) {
      control.replaceChildren(...field.choices.map((choice) => new Option(choice.label, choice.value)));
    } else {
      Object.assign(control, { autocomplete: 'off', spellcheck: false, placeholder: field.placeholder ?? '' });
    }
    control.value = value;
    control.required = field.required;
    const label = element('label', '', field.label);
    label.htmlFor = control.id;
    box.append(label, control);
    if (field.help) {
      const help = element('span', 'field-help', field.help);
      help.id = `place-help-${field.key}`;
      control.setAttribute('aria-describedby', help.id);
      box.append(help);
    }
    return box;
  }

  async create() {
    const provider = this.provider();
    if (provider === null || this.creating) return;
    this.keepValues();
    const button = this.form.querySelector('[type="submit"]');
    this.creating = true;
    button.disabled = true;
    button.textContent = 'Creating…';
    this.showRefusal(null);
    try {
      const made = await this.kernel.call('kernel.places.create', formValues(provider, this.values.get(provider.id)));
      this.dialog.close();
      this.created(made);
    } catch (error) {
      this.showRefusal({ title: `${provider.form.kind} refused to create the place.`, ...refusal(error) });
    } finally {
      this.creating = false;
      button.disabled = false;
      button.textContent = 'Create place';
    }
  }

  showRefusal(shown) {
    const box = this.form.querySelector('.place-refusal');
    box.hidden = shown === null;
    if (shown === null) return;
    const words = element('div', 'place-banner-words');
    words.append(element('p', 'place-banner-title', shown.title), element('p', 'place-banner-text', [shown.reason, shown.counts && `(${shown.counts})`].filter(Boolean).join(' ')));
    box.replaceChildren(icon('warning'), words);
  }
}
