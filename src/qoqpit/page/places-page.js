// Settings → Places: every place the kernel lists (`kernel.terminals.list`) in one card, each
// with its plugin as a pill, whether it can be reached and how it is set, Edit, which opens
// its plugin's page, and Remove where an item of a plugin's list gives it; Add a place opens
// the list of a plugin that gives places from items. The places and their plugins come from
// the kernel (`contributes.places` of `kernel.plugins.list`), the items from the settings'
// descriptions, so nothing here names a plugin or a setting.

import { icon } from './icons.js';
import { itemSummary, placeItems, readItems, writeItems } from './setting-items.js';
import { element } from './setting-row.js';
import { errorText } from './settings-store.js';

export const PLACES_PAGE = 'places';
const ABOUT = 'Where sessions can run. A new session starts in the first place that can be reached unless you choose another.';

// The rows of the Places page: each place with its plugin, how it is set, and the item that
// gives it, if any.
export function placeRows(places, plugins, settings) {
  const owners = new Map();
  for (const plugin of plugins) for (const id of plugin.contributes?.places ?? []) owners.set(id, plugin);
  const items = placeItems(settings);
  return places.map((place) => {
    const owner = owners.get(place.id) ?? null;
    const item = items.get(place.id) ?? null;
    const state = !place.reachable ? place.reason ?? 'Cannot be reached' : place.machine ? capital(place.machine.phase) : 'Ready';
    const set = item === null ? '' : itemSummary(item.setting.items, item.item).detail;
    return { id: place.id, name: place.name, owner, item, detail: [state, set].filter(Boolean).join(' · '), reachable: place.reachable };
  });
}

export class PlacesPage {
  constructor({ kernel, settings }) {
    this.kernel = kernel;
    this.settings = settings;
  }

  page() {
    return { id: PLACES_PAGE, label: 'Places', icon: 'place', render: (body) => this.render(body) };
  }

  // The settings whose items give places.
  lists() {
    return [...this.settings.store.settings.values()].filter((setting) => setting.items?.place && this.settings.has(setting.owner));
  }

  async render(body) {
    const card = element('div', 'set-card places');
    card.append(element('p', 'set-empty set-list-empty', 'Loading…'));
    body.append(element('p', 'set-about', ABOUT), card);
    let places;
    let plugins;
    try {
      [{ places }, { plugins }] = await Promise.all([this.kernel.call('kernel.terminals.list'), this.kernel.call('kernel.plugins.list')]);
    } catch (error) {
      card.replaceChildren(element('p', 'set-empty set-list-empty', `Places are unavailable: ${errorText(error)}`));
      return;
    }
    if (!card.isConnected) return;
    const rows = placeRows(places, plugins, [...this.settings.store.settings.values()]);
    card.replaceChildren(...rows.map((row) => this.row(row)), this.foot());
  }

  row({ id, name, owner, item, detail, reachable }) {
    const row = element('div', 'set-row place-row');
    row.dataset.id = id;
    const tile = element('span', 'plugin-icon');
    tile.append(icon(reachable ? 'place' : 'warning'));
    const text = element('div', 'set-text');
    const head = element('div', 'set-label-line');
    head.append(element('span', 'set-label', name));
    if (owner !== null && owner.name !== name) head.append(element('span', 'set-pill', owner.name));
    text.append(head);
    if (detail) text.append(element('p', reachable ? '' : 'place-unreachable', detail));
    const actions = element('div', 'set-actions');
    if (owner !== null && this.settings.has(owner.id)) {
      actions.append(iconButton('pen', `Edit ${name}`, () => this.settings.open(owner.id)));
    }
    if (item !== null) actions.append(iconButton('remove', `Remove ${name}`, () => this.remove(item, row)));
    row.append(tile, text, actions);
    return row;
  }

  // Add a place: the list of the one plugin that gives places from items, or a choice of
  // them when there are several.
  foot() {
    const foot = element('div', 'set-card-foot');
    const lists = this.lists();
    if (lists.length === 0) {
      foot.append(element('p', 'set-empty', 'No plugin that is on adds places by hand.'));
      return foot;
    }
    const add = element('button', 'small set-add', 'Add a place');
    add.type = 'button';
    add.prepend(icon('plus'));
    const choices = element('div', 'set-choices');
    choices.hidden = true;
    choices.setAttribute('role', 'group');
    choices.setAttribute('aria-label', 'Add a place to');
    for (const setting of lists) {
      const page = this.settings.store.pages().find((each) => each.id === setting.owner);
      const choice = element('button', 'small ghost', page?.label ?? setting.label);
      choice.type = 'button';
      choice.addEventListener('click', () => this.settings.openList(setting.key));
      choices.append(choice);
    }
    add.addEventListener('click', () => {
      if (lists.length === 1) this.settings.openList(lists[0].key);
      else {
        choices.hidden = false;
        add.hidden = true;
        choices.firstChild.focus();
      }
    });
    foot.append(add, choices);
    return foot;
  }

  async remove({ setting, index }, row) {
    const current = this.settings.store.get(setting.key);
    const { items } = readItems(current);
    try {
      this.settings.store.put(await this.settings.store.write(setting.key, writeItems(current, items.filter((_, at) => at !== index))));
      this.settings.saved();
      row.querySelector('.set-actions [aria-label^="Remove"]')?.remove();
      const said = row.querySelector('.set-text p') ?? row.querySelector('.set-text').appendChild(element('p'));
      said.textContent = 'Removed from its list. The place goes once its plugin reads the list again.';
    } catch (error) {
      let said = row.querySelector('.set-error');
      if (said === null) {
        said = element('p', 'set-error');
        said.setAttribute('role', 'alert');
        row.append(said);
      }
      said.textContent = errorText(error);
    }
  }
}

function capital(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function iconButton(name, label, onClick) {
  const button = element('button', 'icon');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', onClick);
  return button;
}
