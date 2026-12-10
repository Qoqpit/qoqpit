// Settings → Places: every place the kernel lists (`kernel.terminals.list`) in one card, each
// with its plugin as a pill, whether it can be reached and how it is set, Edit, which opens
// its plugin's page, and Remove where an item of a plugin's list gives it and no session is
// there (`kernel.sessions.list`), asked again in the row itself; Add a place opens the list
// of a plugin that gives places from items. The places and their plugins come from
// the kernel (`contributes.places` of `kernel.plugins.list`), the items from the settings'
// descriptions, so nothing here names a plugin or a setting.

import { icon } from './icons.js';
import { itemSummary, placeItems, readItems, writeItems } from './setting-items.js';
import { element } from './setting-row.js';
import { errorText } from './settings-store.js';

export const PLACES_PAGE = 'places';
const ABOUT = 'Where sessions can run. A new session starts in the first place that can be reached unless you choose another.';

// The rows of the Places page: each place with its plugin, how it is set, the item that
// gives it, if any, and how many sessions that have not ended are there.
export function placeRows(places, plugins, settings, sessions = []) {
  const owners = new Map();
  for (const plugin of plugins) for (const id of plugin.contributes?.places ?? []) owners.set(id, plugin);
  const items = placeItems(settings);
  const busy = new Map();
  for (const session of sessions) {
    if (session.state !== 'ended') busy.set(session.place, (busy.get(session.place) ?? 0) + 1);
  }
  return places.map((place) => {
    const owner = owners.get(place.id) ?? null;
    const item = items.get(place.id) ?? null;
    const state = !place.reachable ? whyNot(place) : place.machine ? capital(place.machine.phase) : 'Ready';
    const set = item === null ? '' : itemSummary(item.setting.items, item.item).detail;
    const detail = [state, set].filter(Boolean).join(' · ');
    const quiet = !place.reachable && Boolean(place.unavailable);
    return { id: place.id, name: place.name, owner, item, detail, reachable: place.reachable, quiet, sessions: busy.get(place.id) ?? 0 };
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
    let sessions;
    try {
      [{ places }, { plugins }, { sessions }] = await Promise.all(
        ['kernel.terminals.list', 'kernel.plugins.list', 'kernel.sessions.list'].map((method) => this.kernel.call(method)),
      );
    } catch (error) {
      card.replaceChildren(element('p', 'set-empty set-list-empty', `Places are unavailable: ${errorText(error)}`));
      return;
    }
    if (!card.isConnected) return;
    const rows = placeRows(places, plugins, [...this.settings.store.settings.values()], sessions);
    card.replaceChildren(...rows.map((row) => this.row(row)), this.foot());
  }

  row({ id, name, owner, item, detail, reachable, quiet, sessions }) {
    const row = element('div', 'set-row place-row');
    row.dataset.id = id;
    const tile = element('span', 'plugin-icon');
    tile.append(icon(reachable || quiet ? 'place' : 'warning'));
    const text = element('div', 'set-text');
    const head = element('div', 'set-label-line');
    head.append(element('span', 'set-label', name));
    if (owner !== null && owner.name !== name) head.append(element('span', 'set-pill', owner.name));
    text.append(head);
    if (detail) text.append(element('p', reachable ? '' : quiet ? 'place-unavailable' : 'place-unreachable', detail));
    if (item !== null && sessions > 0) text.append(element('p', 'place-busy', busyText(sessions)));
    const actions = element('div', 'set-actions');
    if (owner !== null && this.settings.has(owner.id)) {
      actions.append(iconButton('pen', `Edit ${name}`, () => this.settings.open(owner.id)));
    }
    if (item !== null && sessions === 0) {
      actions.append(iconButton('remove', `Remove ${name}`, () => this.confirm(item, row, actions)));
    }
    row.append(tile, text, actions);
    return row;
  }

  // Ask in the row itself before removing: Remove removes, Cancel and Escape go back.
  confirm(item, row, actions) {
    const shown = [...actions.children];
    const ask = element('div', 'set-confirm');
    ask.setAttribute('role', 'group');
    ask.setAttribute('aria-label', 'Remove this place?');
    const remove = element('button', 'small danger', 'Remove');
    remove.type = 'button';
    const cancel = element('button', 'small ghost', 'Cancel');
    cancel.type = 'button';
    ask.append(element('span', 'set-confirm-text', 'Remove this place?'), remove, cancel);
    const back = () => {
      actions.replaceChildren(...shown);
      shown.at(-1).focus();
    };
    cancel.addEventListener('click', back);
    ask.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      back();
    });
    remove.addEventListener('click', () => this.remove(item, row, () => actions.replaceChildren(...shown.slice(0, -1))));
    actions.replaceChildren(ask);
    cancel.focus();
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

  // Remove the item, then put back the row's other actions (`done`) and say what follows.
  async remove({ setting, index }, row, done) {
    const current = this.settings.store.get(setting.key);
    const { items } = readItems(current);
    try {
      this.settings.store.put(await this.settings.store.write(setting.key, writeItems(current, items.filter((_, at) => at !== index))));
      this.settings.saved();
      done();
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

// Why a place cannot be used now: that it cannot work on this computer and why, or why it
// cannot be reached.
function whyNot(place) {
  if (place.unavailable) return `Unavailable on this computer. ${place.reason ?? ''}`.trim();
  return place.reason ?? 'Cannot be reached';
}

function busyText(count) {
  return `${count === 1 ? 'A session is' : `${count} sessions are`} here, so it cannot be removed until ${count === 1 ? 'it ends' : 'they end'}.`;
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
