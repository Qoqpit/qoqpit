// The settings window: a search and the pages on the left, the chosen page on the right. The
// kernel's page and each plugin's are drawn from the settings' descriptions
// (settings-store.js), in titled sections of cards; other parts add pages of their own with
// `addPage`. Every change is stored at once: a quiet "Saved" shows by the title, and a
// refused value keeps the stored one and says why under its row. Each setting has one row;
// what few people change (`advanced`) is folded under Advanced at the foot of the page. A
// page that a problem of
// `kernel.problems.list` names is marked in the list, and its problems head the page. Below
// 600 pixels the window fills the screen and shows the list or one page, with Back.

import { icon } from './icons.js';
import { kindIcon } from './plugin-list.js';
import { SettingList } from './setting-list.js';
import { SettingRow, element, markIcon, problemRow } from './setting-row.js';
import { KERNEL_PAGE, errorText, found, settingTexts } from './settings-store.js';

const SAVED_FOR = 1600;
const OWN_GROUP = 'Qoqpit';

export class SettingsWindow {
  constructor({ store, root, opener }) {
    this.store = store;
    this.dialog = root.querySelector('#settings');
    this.nav = this.dialog.querySelector('#settings-nav');
    this.title = this.dialog.querySelector('#settings-page-title');
    this.note = this.dialog.querySelector('#settings-saved');
    this.body = this.dialog.querySelector('#settings-body');
    this.own = [];
    this.shown = KERNEL_PAGE;
    this.rows = new Map();
    this.problems = [];
    this.places = [];
    this.savedTimer = 0;
    this.search = this.searchField();
    this.nav.before(this.search);
    const back = element('button', 'icon set-back');
    back.type = 'button';
    back.setAttribute('aria-label', 'Back to the list of settings');
    back.append(icon('back'));
    back.addEventListener('click', () => { this.dialog.dataset.view = 'nav'; });
    this.title.before(back);
    const close = this.dialog.querySelector('#settings-close');
    close.append(icon('close'));
    close.addEventListener('click', () => this.dialog.close());
    opener.prepend(icon('settings'));
    opener.addEventListener('click', () => this.open());
    store.onChange((key) => this.changed(key));
  }

  searchField() {
    const box = element('label', 'set-search');
    const input = document.createElement('input');
    input.type = 'search';
    input.placeholder = 'Search settings';
    input.setAttribute('aria-label', 'Search settings');
    input.autocomplete = 'off';
    input.addEventListener('input', () => this.draw());
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && input.value !== '') {
        event.preventDefault();
        input.value = '';
        this.draw();
      }
    });
    box.append(icon('search'), input);
    this.query = input;
    return box;
  }

  // A page drawn by its owner, listed above the plugins' pages in its `group` (Qoqpit's
  // own, unless named), with its icon or a drawn `mark`, such as a harness's logo:
  // `render(container)` is called with the emptied page body each time the page is shown or
  // refreshed. A search finds it by its label and by the settings `keys` it shows. A page
  // that names a `plugin` shows that plugin's settings (`pluginParts`) in place of the
  // plugin's own page, which is then not listed.
  addPage({ id, label, icon: iconName, mark = null, group = OWN_GROUP, render, keys = [], plugin = null }) {
    this.own.push({ id, label, icon: iconName, mark, group, render, keys, plugin });
    if (this.dialog.open) this.draw();
  }

  // Put `pages` in place of the pages of `group`, where its first one was.
  replacePages(group, pages) {
    const at = this.own.findIndex((page) => (page.group ?? OWN_GROUP) === group);
    const others = this.own.filter((page) => (page.group ?? OWN_GROUP) !== group);
    const kept = at < 0 ? others.length : this.own.slice(0, at).filter((page) => page.group !== group).length;
    this.own = [...others.slice(0, kept), ...pages.map((page) => ({ group, mark: null, keys: [], plugin: null, ...page })), ...others.slice(kept)];
    if (this.dialog.open) this.draw();
  }

  // The page that shows the plugin page `id`: the page that names it as its `plugin`, else
  // the plugin's own.
  pageOf(id) {
    return this.own.find((page) => page.plugin !== null && page.plugin === id)?.id ?? id;
  }

  // The ids of every page the window lists, and whether it lists `id`.
  pageIds() {
    return this.groups().flatMap((group) => group.items.map((item) => item.id));
  }

  has(id) {
    return this.pageIds().includes(id);
  }

  // Show the page `id`; without one, the page shown last, and on a phone the list.
  open(id) {
    this.dialog.dataset.view = id === undefined ? 'nav' : 'page';
    this.shown = id === undefined ? this.shown : this.pageOf(id);
    if (!this.dialog.open) this.dialog.showModal();
    this.draw();
  }

  // Show the page of a setting that holds a list, with the fields of a new item open.
  openList(key) {
    const setting = this.store.get(key);
    if (setting === null) return;
    this.query.value = '';
    this.open(setting.owner);
    this.rows.get(key)?.startAdding?.();
  }

  // Draw the page `id` again, when it is the one shown.
  refresh(id) {
    if (this.dialog.open && this.shown === id) this.drawPage();
  }

  // The problems the sign by Settings lists, each naming the page that shows it.
  showProblems(problems) {
    const same = JSON.stringify(problems) === JSON.stringify(this.problems);
    this.problems = problems;
    if (same || !this.dialog.open) return;
    this.drawNav();
    if (this.shown === 'plugins' || this.problems.some((problem) => this.pageOf(problem.page) === this.shown)) this.drawPage();
  }

  changed(key) {
    if (!this.dialog.open) return;
    if (key === null) {
      this.draw();
      return;
    }
    this.rows.get(key)?.update(this.store.get(key));
    // What an offered setting lists may depend on another of its plugin's settings.
    const owner = this.store.get(key)?.owner;
    for (const row of this.rows.values()) {
      if (row.key !== key && row.method && this.store.get(row.key)?.owner === owner) row.reread();
    }
  }

  groups() {
    const pages = this.store.pages();
    const kernel = pages.filter((page) => page.id === KERNEL_PAGE);
    const shownElsewhere = new Set(this.own.map((page) => page.plugin).filter(Boolean));
    const plugins = pages.filter((page) => page.id !== KERNEL_PAGE && !shownElsewhere.has(page.id));
    const own = (label) => this.own.filter((page) => (page.group ?? OWN_GROUP) === label);
    const others = [...new Set(this.own.map((page) => page.group ?? OWN_GROUP))].filter((label) => label !== OWN_GROUP);
    return [
      { label: OWN_GROUP, items: [...kernel.map((page) => ({ ...page, icon: 'settings' })), ...own(OWN_GROUP)] },
      ...others.map((label) => ({ label, items: own(label) })),
      { label: 'Plugins', items: plugins.map((page) => ({ ...page, icon: kindIcon(page.kinds) })) },
    ].filter((group) => group.items.length > 0);
  }

  // Whether the search finds the page: by its label, or by a setting it shows.
  finds(item) {
    const query = this.query.value.trim();
    if (query === '' || found(query, [item.label])) return true;
    const plugin = item.plugin ? this.store.pages().find((page) => page.id === item.plugin)?.settings ?? [] : [];
    const settings = item.settings ?? [...(item.keys ?? []).map((key) => this.store.get(key)).filter(Boolean), ...plugin];
    return settings.some((setting) => found(query, settingTexts(setting)));
  }

  // Whether a page or a plugin of the Plugins page has a problem to show.
  marked(id) {
    const plugins = new Set(this.store.pages().map((page) => page.id).filter((page) => page !== KERNEL_PAGE));
    return this.problems.some((problem) => this.pageOf(problem.page) === id || (id === 'plugins' && plugins.has(problem.page)));
  }

  draw() {
    const items = this.groups().flatMap((group) => group.items).filter((item) => this.finds(item));
    if (!items.some((item) => item.id === this.shown) && (this.store.loaded || this.query.value.trim())) {
      this.shown = items[0]?.id ?? this.shown;
    }
    this.drawNav();
    this.drawPage();
  }

  drawNav() {
    const groups = this.groups().map((group) => ({ ...group, items: group.items.filter((item) => this.finds(item)) }))
      .filter((group) => group.items.length > 0);
    if (groups.length === 0) {
      this.nav.replaceChildren(element('p', 'set-empty set-no-match', 'No settings match.'));
      return;
    }
    this.nav.replaceChildren(...groups.map((group) => {
      const box = element('div', 'set-group');
      box.append(element('div', 'set-group-label', group.label), ...group.items.map((item) => this.navItem(item)));
      return box;
    }));
  }

  navItem(item) {
    const button = element('button', 'set-item');
    button.type = 'button';
    button.dataset.page = item.id;
    if (item.id === this.shown) button.setAttribute('aria-current', 'page');
    button.append(item.mark ? markIcon(item.mark) : icon(item.icon), element('span', '', item.label));
    if (this.marked(item.id)) {
      const warn = element('span', 'warn');
      warn.append(icon('warning'));
      button.append(warn);
      button.setAttribute('aria-description', 'Has a problem');
    }
    button.addEventListener('click', () => this.open(item.id));
    return button;
  }

  drawPage() {
    this.rows = new Map();
    this.body.replaceChildren();
    const own = this.own.find((page) => page.id === this.shown);
    if (own !== undefined) {
      this.title.textContent = own.label;
      own.render(this.body);
      return;
    }
    const page = this.store.pages().find((candidate) => candidate.id === this.shown);
    this.title.textContent = page?.label ?? 'Settings';
    if (page === undefined) {
      this.body.append(element('p', 'set-empty', this.store.loaded ? 'Nothing to set here.' : 'Loading…'));
      return;
    }
    if (page.about) this.body.append(element('p', 'set-about', page.about));
    this.body.append(...this.problemRows(page.id), ...this.sectionParts(page));
    if (this.rows.size === 0) this.body.append(element('p', 'set-empty', 'No settings match.'));
    if (page.settings.some((setting) => setting.items?.place)) this.readPlaces();
  }

  // A plugin page's settings as its own page draws them: each titled section's card of the
  // settings the search finds, a section without a title under `untitled`, then Advanced.
  sectionParts(page, untitled = null) {
    const parts = [];
    const query = this.query.value.trim();
    const shown = (setting) => query === '' || found(query, [page.label]) || found(query, settingTexts(setting));
    for (const section of page.sections) {
      const settings = section.settings.filter((setting) => !setting.advanced && shown(setting));
      if (settings.length === 0) continue;
      const title = section.title || untitled;
      if (title) parts.push(element('h4', 'set-section', title));
      parts.push(this.card(settings));
    }
    const folded = page.settings.filter((setting) => setting.advanced && shown(setting));
    if (folded.length > 0) parts.push(this.advanced(folded, query !== ''));
    return parts;
  }

  // For a page added with `addPage` that names a `plugin`: that plugin's problems and
  // settings, drawn as on its own page, with `untitled` over a section without a title.
  pluginParts(id, untitled) {
    const page = this.store.pages().find((candidate) => candidate.id === id);
    return page === undefined ? [] : [...this.problemRows(id), ...this.sectionParts(page, untitled)];
  }

  // A card of the rows of `settings`, drawn from their descriptions.
  card(settings) {
    const card = element('div', 'set-card');
    for (const setting of settings) card.append(this.row(setting).node);
    return card;
  }

  // The row of `setting`, drawn from its description: an offered list ticks what is found,
  // any other list is edited as rows.
  row(setting) {
    const row = setting.items && !setting.offered ? new SettingList(setting, this, () => this.places) : new SettingRow(setting, this);
    this.rows.set(setting.key, row);
    return row;
  }

  // The fold at the foot of a page: the rows of the advanced settings, open while a search
  // finds them.
  advanced(settings, open) {
    const fold = element('details', 'set-advanced');
    fold.open = open;
    const summary = element('summary', 'set-section');
    summary.append(icon('fold'), element('span', '', 'Advanced'));
    fold.append(summary, this.card(settings));
    return fold;
  }

  // The problems a page shows at its head, each saying what is wrong and why.
  problemRows(id) {
    return this.problems.filter((problem) => problem.page === id).map((problem) => problemRow(problem));
  }

  // The places the kernel lists, to name the place each item of a list gives.
  async readPlaces() {
    const shown = this.shown;
    try {
      ({ places: this.places } = await this.store.kernel.call('kernel.terminals.list'));
    } catch {
      return;
    }
    if (this.shown !== shown) return;
    for (const row of this.rows.values()) {
      if (row instanceof SettingList && row.editing === null) row.draw(this.store.get(row.key));
    }
  }

  // A card of the rows of the settings `keys`, drawn from their descriptions as on the
  // generated pages, for a page added with `addPage` to hold; a key not declared is left out.
  settingRows(keys) {
    return this.card(keys.map((key) => this.store.get(key)).filter((setting) => setting !== null));
  }

  saved() {
    this.note.textContent = 'Saved';
    this.note.classList.add('on');
    clearTimeout(this.savedTimer);
    this.savedTimer = setTimeout(() => this.note.classList.remove('on'), SAVED_FOR);
  }

  // Store what `request` returns; a refusal keeps the stored value and says why.
  async keep(row, request) {
    try {
      this.store.put(await request());
      row.showError(null);
      this.saved();
    } catch (error) {
      row.showError(errorText(error));
      row.update(this.store.get(row.key));
    }
  }

  write(row, value) {
    return this.keep(row, () => this.store.write(row.key, value));
  }

  reset(row) {
    return this.keep(row, () => this.store.reset(row.key));
  }
}
