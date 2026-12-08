// Settings → Places: one card with a row per place, its drawing, its name with its kind, the
// line it gives of itself or why it cannot be reached, Show, which opens its page, Edit,
// which opens its plugin's page of settings when it has one, and Delete or Remove for a place
// Qoqpit made, asking first as the sidebar does; Add a place opens New place. A place the
// Place state plugin measured shows its disk and memory under its line.

import { icon } from './icons.js';
import { element, placePicture } from './place-page.js';
import { placeKind, placeState, resources } from './places-model.js';

function small(text, className, action) {
  const button = element('button', `small ${className}`, text);
  button.type = 'button';
  button.addEventListener('click', action);
  return button;
}

export class PlaceSettings {
  constructor({ places, settings }) {
    Object.assign(this, { places, settings });
    const before = places.onChange;
    places.onChange = () => {
      before();
      settings.refresh('places');
    };
  }

  page() {
    return { id: 'places', label: 'Places', icon: 'computer', render: (body) => this.render(body) };
  }

  render(body) {
    const lead = element('p', 'set-lead', 'Where sessions can run: this computer and the places the place plugins give.');
    const card = element('div', 'set-card place-list');
    if (!this.places.loaded) card.append(element('p', 'set-row set-empty', 'Loading…'));
    for (const place of this.places.places) card.append(this.row(place));
    const foot = element('div', 'set-row place-list-foot');
    const add = small('Add a place', '', () => this.places.creating.open());
    add.prepend(icon('plus'));
    foot.append(add);
    card.append(foot);
    body.append(lead, card);
  }

  row(place) {
    const shown = placeState(place, this.places.sessions());
    const row = element('div', 'set-row place-setting');
    row.dataset.id = place.id;
    const text = element('div', 'set-text');
    const title = element('span', 'set-label', place.name);
    if (placeKind(place)) title.append(element('span', 'set-scope place-pill', placeKind(place)));
    const line = element('p', shown.reason ? 'place-reason' : '', shown.reason ? `${shown.label}: ${shown.reason}` : place.about?.detail ?? shown.label);
    text.append(title, line);
    const measured = resources(this.places.figures.get(place.id))?.rows ?? [];
    if (measured.length) {
      const figures = element('p', 'place-figures');
      for (const each of measured) {
        const figure = element('span', each.warning ? 'warning' : '', `${each.label} ${each.value}${each.warning ? ` · ${each.warning}` : ''}`);
        if (each.detail) figure.title = each.detail;
        figures.append(figure);
      }
      text.append(figures);
    }
    const controls = element('div', 'set-ctl place-setting-actions');
    controls.append(small('Show', 'ghost', () => {
      this.settings.dialog.close();
      this.places.page.open(place.id);
    }));
    if (place.plugin && this.settings.has(place.plugin)) {
      controls.append(small('Edit', 'ghost', () => this.settings.open(place.plugin)));
    }
    if (place.about?.delete && !place.about.own) {
      controls.append(small(place.about.delete.action, 'ghost place-danger', () => this.places.act(place, 'delete')));
    }
    row.append(placePicture(place), text, controls);
    return row;
  }
}
