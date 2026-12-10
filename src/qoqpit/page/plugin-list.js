// The list of plugins, a page of the settings window: one card with a row per plugin, its
// icon, its name with a state its switch cannot show (Failed to load), what it does and its
// kinds, its Settings where it has a page, and a switch that enables or disables it at once. A plugin that failed, and each
// problem the kernel names for a plugin's page, shows under it in a tinted row. The
// functions above `PluginList` hold its logic and know nothing of the page.

import { icon } from './icons.js';
import { problemRow } from './setting-row.js';

const KINDS = {
  'agent-kinds': 'Kinds of agents',
  places: 'Places',
  harnesses: 'Harnesses',
  'model-sources': 'Model sources',
  screens: 'Screens',
  setup: 'Set-up checklist',
};
const STATES = { enabled: null, disabled: null, failed: 'Failed to load' };
// The icon of a plugin and of its page, from the first of its kinds named here.
const KIND_ICONS = [
  ['places', 'place'],
  ['harnesses', 'terminal'],
  ['agent-kinds', 'user'],
  ['model-sources', 'bolt'],
  ['screens', 'grid'],
  ['copy-destinations', 'save'],
  ['setup', 'checklist'],
];
const ABOUT = 'Plugins add agents, places, kinds of agents and screens. Turning one off keeps its settings.';

export function describePlugin(plugin) {
  return {
    id: plugin.id,
    name: plugin.name,
    description: plugin.description,
    kinds: plugin.kinds.map((kind) => KINDS[kind] ?? kind).join(', '),
    icon: kindIcon(plugin.kinds),
    state: plugin.state,
    stateLabel: plugin.state in STATES ? STATES[plugin.state] : plugin.state,
    reason: plugin.reason ?? null,
    enabled: plugin.state === 'enabled',
    sites: plugin.sites.length ? `Loads from ${plugin.sites.join(', ')}` : '',
  };
}

export function kindIcon(kinds) {
  return KIND_ICONS.find(([kind]) => kinds.includes(kind))?.[1] ?? 'plugin';
}

// The plugins by name, the person's own and the built-in ones alike.
export function ordered(plugins) {
  return [...plugins].sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
}

export class PluginList {
  // `settings` is the settings window: it draws the page again, opens a plugin's page and
  // knows the problems.
  constructor({ kernel, settings }) {
    this.kernel = kernel;
    this.settings = settings;
    this.plugins = new Map();
    this.errors = new Map();
    kernel.on('kernel.plugins.changed', (plugin) => {
      this.plugins.set(plugin.id, plugin);
      this.refresh();
    });
  }

  refresh() {
    this.settings.refresh('plugins');
  }

  page() {
    return { id: 'plugins', label: 'Plugins', icon: 'plugin', render: (container) => this.render(container) };
  }

  async render(container) {
    this.container = container;
    this.draw();
    try {
      const { plugins } = await this.kernel.call('kernel.plugins.list');
      this.plugins = new Map(plugins.map((plugin) => [plugin.id, plugin]));
    } catch {
      return; // The connection dropped; the page is drawn again when it is shown again.
    }
    if (this.container === container) this.draw();
  }

  draw() {
    const plugins = ordered(this.plugins.values());
    if (plugins.length === 0) {
      this.container.replaceChildren(text('p', 'set-empty', 'Loading…'));
      return;
    }
    const list = document.createElement('div');
    list.className = 'set-card plugin-list';
    list.append(...plugins.map((plugin) => this.row(describePlugin(plugin))));
    this.container.replaceChildren(text('p', 'set-about', ABOUT), list);
  }

  row(plugin) {
    const box = document.createElement('div');
    box.className = 'plugin';
    box.dataset.id = plugin.id;
    box.dataset.state = plugin.state;
    const row = document.createElement('div');
    row.className = 'set-row';
    const tile = text('span', 'plugin-icon', '');
    tile.append(icon(plugin.icon));
    const about = document.createElement('div');
    about.className = 'set-text';
    const head = text('div', 'set-label-line', '');
    head.append(text('span', 'set-label plugin-name', plugin.name));
    if (plugin.stateLabel !== null) head.append(text('span', 'plugin-state', plugin.stateLabel));
    about.append(head);
    for (const [className, line] of [['plugin-description', plugin.description], ['plugin-kinds', plugin.kinds], ['plugin-sites', plugin.sites]]) {
      if (line) about.append(text('p', className, line));
    }
    const control = document.createElement('span');
    control.className = 'set-ctl';
    if (this.settings.has(plugin.id)) {
      const open = text('button', 'small', 'Settings');
      open.type = 'button';
      open.setAttribute('aria-label', `Settings of ${plugin.name}`);
      open.addEventListener('click', () => this.settings.open(plugin.id));
      control.append(open);
    }
    control.append(this.toggle(plugin));
    row.append(tile, about, control);
    box.append(row, ...this.problems(plugin));
    return box;
  }

  toggle(plugin) {
    const toggle = document.createElement('input');
    toggle.type = 'checkbox';
    toggle.className = 'switch';
    toggle.setAttribute('role', 'switch');
    toggle.checked = plugin.enabled;
    toggle.setAttribute('aria-label', `Enable ${plugin.name}`);
    toggle.addEventListener('change', () => this.switch(plugin.id, toggle));
    return toggle;
  }

  // What is wrong with a plugin: why it failed, or why turning it on or off was refused,
  // then the problems the kernel names for its page.
  problems(plugin) {
    const rows = [];
    const reason = this.errors.get(plugin.id) ?? plugin.reason;
    if (reason) {
      const title = plugin.state === 'failed' ? 'The plugin failed to load.' : 'The plugin could not be switched.';
      rows.push(problemRow({ title, reason }, 'plugin-reason'));
    }
    for (const problem of this.settings.problems.filter((each) => each.page === plugin.id)) rows.push(problemRow(problem));
    return rows;
  }

  async switch(id, toggle) {
    toggle.disabled = true;
    this.errors.delete(id);
    try {
      const plugin = await this.kernel.call(toggle.checked ? 'kernel.plugins.enable' : 'kernel.plugins.disable', { id });
      this.plugins.set(plugin.id, plugin);
    } catch (error) {
      this.errors.set(id, error.message);
    }
    this.refresh();
  }
}

function text(tag, className, content) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = content;
  return node;
}
