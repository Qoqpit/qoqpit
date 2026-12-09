// The plugins' screens in the page: a tab in the sidebar for each sidebar screen, which
// opens it in the main area, and a view of the chosen session for each session screen.
// They are read from kernel.screens.list again whenever a plugin changes, so a plugin
// disabled takes its tabs, views and frames with it at once. While a tab's screen is open
// the sidebar shows none of its lists (`data-screen` on it), as the cockpit's Tasks tab does,
// and `changed()` is told, so that the other tabs no longer show as the current one.

import { icon } from './icons.js';

export const SCREEN_TOPICS = ['kernel.plugins.changed'];
const CHOSEN = 'qoqpit.screen';

export function viewId(screen) {
  return `screen:${screen.id}`;
}

export function arrange(screens) {
  return {
    tabs: screens.filter((screen) => screen.place === 'sidebar'),
    views: screens.filter((screen) => screen.place === 'session'),
  };
}

// The tab to show: the one chosen before, while it is listed.
export function chosenTab(stored, tabs) {
  return tabs.find((tab) => tab.id === stored) ?? null;
}

// The screens of `before` that `after` no longer has as they were.
export function gone(before, after) {
  const now = new Map(after.map((screen) => [screen.id, JSON.stringify(screen)]));
  return before.filter((screen) => now.get(screen.id) !== JSON.stringify(screen));
}

export class Screens {
  constructor({ kernel, host, main, root, storage, changed = () => {} }) {
    this.kernel = kernel;
    this.aside = root.querySelector('.sidebar');
    this.changed = changed;
    this.host = host;
    this.main = main;
    this.storage = storage;
    this.nav = root.querySelector('#screens');
    this.workspace = root.querySelector('#workspace');
    this.room = root.querySelector('#screen');
    this.screens = [];
    this.frames = new Map();
    this.sections = new Map();
    this.choice = storage.getItem(CHOSEN);
    kernel.on('kernel.plugins.changed', () => this.load());
    kernel.onReady(() => this.load());
  }

  async load() {
    let screens;
    try {
      ({ screens } = await this.kernel.call('kernel.screens.list'));
    } catch {
      return; // The connection dropped; the next one reads again.
    }
    this.apply(screens);
  }

  apply(screens) {
    const dropped = gone(this.screens, screens);
    for (const screen of dropped) this.drop(screen);
    const kept = new Set(this.screens.filter((screen) => !dropped.includes(screen)).map((screen) => screen.id));
    this.screens = screens;
    const { tabs, views } = arrange(screens);
    for (const screen of views) if (!kept.has(screen.id)) this.addView(screen);
    if (this.choice !== null && chosenTab(this.choice, tabs) === null) this.open(null);
    else this.draw();
  }

  drop(screen) {
    const frame = this.frames.get(screen.id);
    if (frame !== undefined) this.host.remove(frame);
    this.frames.delete(screen.id);
    if (screen.place === 'session') {
      this.main.removeView(viewId(screen));
      this.sections.get(screen.id)?.remove();
      this.sections.delete(screen.id);
    }
  }

  addView(screen) {
    const section = document.createElement('section');
    section.className = 'screen-view';
    section.hidden = true;
    section.setAttribute('aria-label', screen.title);
    this.workspace.append(section);
    this.sections.set(screen.id, section);
    this.main.addView({
      id: viewId(screen),
      label: screen.title,
      available: (session) => session !== null && !session.plain,
      sections: [section],
      shown: () => {
        const { element } = this.frameOf(screen);
        if (element.parentNode !== section) section.replaceChildren(element);
      },
    });
  }

  frameOf(screen) {
    if (!this.frames.has(screen.id)) this.frames.set(screen.id, this.host.frame(screen));
    return this.frames.get(screen.id);
  }

  // Open a sidebar tab's screen in the main area, or, with null, show the session again.
  open(id) {
    this.choice = id;
    if (id === null) this.storage.removeItem(CHOSEN);
    else this.storage.setItem(CHOSEN, id);
    this.draw();
  }

  draw() {
    const { tabs } = arrange(this.screens);
    const current = chosenTab(this.choice, tabs);
    this.nav.hidden = tabs.length === 0;
    this.nav.replaceChildren(...tabs.map((tab) => this.tabButton(tab, tab === current)));
    if (current !== null) {
      const { element } = this.frameOf(current);
      for (const child of this.room.children) child.hidden = child !== element;
      if (element.parentNode !== this.room) this.room.append(element);
      element.hidden = false;
    }
    if (current !== null || this.showing) this.main.showTab(current);
    this.showing = current !== null;
    if (current === null) delete this.aside.dataset.screen;
    else this.aside.dataset.screen = current.id;
    this.changed();
  }

  tabButton(tab, isCurrent) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'screen-tab';
    button.dataset.id = tab.id;
    if (isCurrent) button.setAttribute('aria-current', 'page');
    button.addEventListener('click', () => this.open(tab.id));
    const picture = document.createElement('span');
    picture.className = 'screen-icon';
    if (tab.icon === null) {
      picture.append(icon('screen'));
    } else {
      picture.classList.add('drawn');
      picture.style.maskImage = `url(${JSON.stringify(tab.icon)})`;
    }
    const title = document.createElement('span');
    title.className = 'screen-title';
    title.textContent = tab.title;
    button.append(picture, title);
    return button;
  }
}
