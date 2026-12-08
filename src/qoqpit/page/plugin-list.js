// The list of plugins, a page of the settings window: each plugin with its kinds, its
// state and, when it failed to load, the reason, and a switch that enables or disables
// it at once. The functions above `PluginList` hold its logic and know nothing of the page.

const KINDS = {
  'agent-kinds': 'Kinds of agents',
  places: 'Places',
  harnesses: 'Harnesses',
  'model-sources': 'Model sources',
  screens: 'Screens',
  setup: 'Set-up checklist',
};
const STATES = { enabled: 'Enabled', disabled: 'Disabled', failed: 'Failed to load' };

export function describePlugin(plugin) {
  return {
    id: plugin.id,
    name: plugin.name,
    description: plugin.description,
    kinds: plugin.kinds.map((kind) => KINDS[kind] ?? kind).join(', '),
    state: plugin.state,
    stateLabel: STATES[plugin.state] ?? plugin.state,
    reason: plugin.reason ?? null,
    enabled: plugin.state === 'enabled',
    sites: plugin.sites.length ? `Loads from ${plugin.sites.join(', ')}` : '',
  };
}

// The plugins by name, the person's own and the built-in ones alike.
export function ordered(plugins) {
  return [...plugins].sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
}

export class PluginList {
  // `refresh` draws the page again when it is the one shown.
  constructor({ kernel, refresh }) {
    this.kernel = kernel;
    this.refresh = refresh;
    this.plugins = new Map();
    this.errors = new Map();
    kernel.on('kernel.plugins.changed', (plugin) => {
      this.plugins.set(plugin.id, plugin);
      this.refresh();
    });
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
    this.container.replaceChildren(list);
  }

  row(plugin) {
    const row = document.createElement('div');
    row.className = 'set-row plugin';
    row.dataset.id = plugin.id;
    row.dataset.state = plugin.state;
    const about = document.createElement('div');
    about.className = 'set-text';
    about.append(text('span', 'set-label plugin-name', plugin.name), text('p', 'plugin-state', plugin.stateLabel));
    for (const [className, line] of [['plugin-description', plugin.description], ['plugin-kinds', plugin.kinds], ['plugin-sites', plugin.sites]]) {
      if (line) about.append(text('p', className, line));
    }
    const reason = this.errors.get(plugin.id) ?? plugin.reason;
    if (reason) about.append(text('p', 'plugin-reason', reason));
    const toggle = document.createElement('input');
    toggle.type = 'checkbox';
    toggle.className = 'switch';
    toggle.setAttribute('role', 'switch');
    toggle.checked = plugin.enabled;
    toggle.setAttribute('aria-label', `Enable ${plugin.name}`);
    toggle.addEventListener('change', () => this.toggle(plugin.id, toggle));
    const control = document.createElement('span');
    control.className = 'set-ctl';
    control.append(toggle);
    row.append(about, control);
    return row;
  }

  async toggle(id, toggle) {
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
