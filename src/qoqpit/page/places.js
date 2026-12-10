// The places, a section of the sidebar under the sessions (`kernel.places.*`): each place
// with its kind, its state in words with a dot or, while its machine changes, a turning mark,
// and the number of its sessions, why one cannot be reached, and New place (place-new.js).
// A place that cannot work on this computer is a quiet Unavailable with its reason in its
// tooltip and on its page, and can be hidden from the section until its reason changes.
// A click shows the place's page in the main area (place-page.js). Start goes at once; Stop
// and Delete ask first in the page's own dialog, naming the sessions they would end, and a
// refusal stays in it with its reason. The list is read again whenever the kernel says a place
// changed, so a place that settles is followed without a reload.

import { icon } from './icons.js';
import { Menu } from './menu.js';
import { NewPlace } from './place-new.js';
import { element, PlacePage, placePicture, sessionLine } from './place-page.js';
import { confirmation, HIDDEN_PLACES, isHidden, PLACE_TOPICS, placeActions, placeKind, placeSessions, placeState, readHidden, refusal, stillHidden, unavailable } from './places-model.js';
import { INDICATOR_POLL } from './sidebar-status.js';

export { PLACE_TOPICS };
const SOON = 150;

// The kernel's own computer first, then the others by name.
function ordered(places) {
  return [...places].sort((a, b) => Number(Boolean(b.about?.own)) - Number(Boolean(a.about?.own)) || a.name.localeCompare(b.name));
}

export class Places {
  // `sidebar` holds the sessions and their names; `newSession(place)` opens the New session
  // form with the place chosen; `closeScreens()` leaves a plugin's screen; `storage` keeps
  // the hidden places.
  constructor({ kernel, root, sidebar, main, closeScreens, newSession, storage }) {
    Object.assign(this, { kernel, sidebar, newSession, storage });
    this.places = [];
    this.providers = [];
    this.figures = new Map();
    this.loaded = false;
    this.onChange = () => {};
    this.rows = root.querySelector('#place-rows');
    this.creating = new NewPlace({ kernel, root, providers: () => this.providers, created: (made) => this.created(made) });
    const add = root.querySelector('#new-place');
    add.append(icon('plus'));
    add.addEventListener('click', () => this.creating.open());
    this.page = new PlacePage({ kernel, root, main, places: this, closeScreens, closed: () => this.draw() });
    this.setUpAsking(root.querySelector('#place-dialog'));
    this.menu = new Menu(document.body);
    root.querySelector('#places').addEventListener('contextmenu', (event) => this.contextMenu(event));
    kernel.on('kernel.places.changed', () => this.soon());
    kernel.on('kernel.places.phase.changed', (phase) => this.phase(phase));
    kernel.on('kernel.plugins.changed', () => this.soon());
    kernel.onReady(() => this.load());
    setInterval(() => this.loaded && this.readFigures(), INDICATOR_POLL);
  }

  get(id) {
    return this.places.find((place) => place.id === id) ?? null;
  }

  sessions() {
    return this.sidebar.list.ordered();
  }

  soon() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.load(), SOON);
  }

  async load() {
    try {
      const [{ places }, { providers }] = await Promise.all([
        this.kernel.call('kernel.places.list'),
        this.kernel.call('kernel.places.providers'),
      ]);
      Object.assign(this, { places: ordered(places), providers, loaded: true });
    } catch {
      return; // The connection dropped; the next one reads again.
    }
    const hidden = readHidden(this.storage);
    const kept = stillHidden(this.places, hidden);
    if (Object.keys(kept).length !== Object.keys(hidden).length) this.keepHidden(kept);
    this.draw();
    this.readFigures();
  }

  // The disk and memory of every place, from the Place state plugin while it is enabled.
  // They are read again at the sidebar indicators' pace, and drawn only when they changed.
  async readFigures() {
    let places = [];
    try {
      ({ places } = await this.kernel.call('place-state.places'));
    } catch {
      // The plugin is off or the connection dropped: no figures.
    }
    const read = JSON.stringify(places);
    if (read === this.figuresRead) return;
    this.figuresRead = read;
    this.figures = new Map(places.map((figures) => [figures.id, figures]));
    this.page.draw();
    this.onChange();
  }

  // A machine's new phase, shown at once, before the list is read again.
  phase({ id, machine }) {
    const place = this.get(id);
    if (place !== null) place.machine = machine;
    this.draw();
    this.soon();
  }

  keepHidden(hidden) {
    if (Object.keys(hidden).length === 0) this.storage.removeItem(HIDDEN_PLACES);
    else this.storage.setItem(HIDDEN_PLACES, JSON.stringify(hidden));
  }

  // Whether the place is out of the section, being hidden while unavailable for its reason.
  hidden(place) {
    return isHidden(place, readHidden(this.storage));
  }

  // Hide a place that cannot work here from the section, or show it again; `null` shows
  // every hidden place.
  hide(place, hide = true) {
    const hidden = readHidden(this.storage);
    if (place === null) for (const id of Object.keys(hidden)) delete hidden[id];
    else if (hide && unavailable(place)) hidden[place.id] = place.reason;
    else delete hidden[place.id];
    this.keepHidden(hidden);
    this.draw();
  }

  // Draw the section again, and the page and Settings with it; called too when the sessions
  // change, for their numbers.
  draw() {
    const sessions = this.sessions();
    const hidden = readHidden(this.storage);
    const shown = this.places.filter((place) => !isHidden(place, hidden));
    this.rows.replaceChildren(...shown.map((place) => this.row(place, sessions)));
    this.page.draw();
    this.onChange();
  }

  // A place's row, one line in the metrics of a session's row (session-row.js): the dot of
  // its state in the gutter, or a turning mark while its machine changes, its drawing in the
  // place of a mark, its name with its kind beside it, and at the end its state in words with
  // the number of its sessions.
  row(place, sessions) {
    const shown = placeState(place, sessions);
    const count = placeSessions(place, sessions).length;
    const row = element('div', 'place-item');
    const button = element('button', 'row-main place-line');
    button.type = 'button';
    button.dataset.id = place.id;
    if (this.page.id === place.id) button.setAttribute('aria-current', 'page');
    const quiet = unavailable(place);
    const state = quiet ? `Unavailable on this computer: ${shown.reason}` : shown.reason ? `${shown.label}: ${shown.reason}` : shown.label;
    button.title = [place.name, placeKind(place), state].filter(Boolean).join('\n');
    const mark = element('span', shown.settling ? 'spinner' : 'dot');
    if (!shown.settling) mark.dataset.state = shown.dot;
    mark.setAttribute('aria-hidden', 'true');
    // The row says only Stopped; the place's page says when.
    const label = shown.phase === 'stopped' ? 'Stopped' : shown.label;
    // The kind beside the name goes whole when the row has no room for both.
    const words = element('span', 'place-label');
    words.append(element('span', 'row-name place-name', place.name));
    if (placeKind(place)) words.append(element('span', 'place-kind', placeKind(place)));
    button.append(mark, placePicture(place), words, element('span', 'row-meta place-state', `${label} · ${count}`));
    button.addEventListener('click', () => this.page.open(place.id));
    row.append(button);
    if (shown.reason && !quiet) {
      const reason = element('p', 'place-reason', shown.reason);
      reason.title = shown.reason;
      row.append(reason);
    }
    return row;
  }

  // The menu of a place's row, as a session's (menu.js): its page, New session there, and
  // what the place offers now; beside the rows, New place.
  contextMenu(event) {
    event.preventDefault();
    const at = event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : null;
    const row = event.target.closest('.place-line');
    const place = row ? this.get(row.dataset.id) : null;
    if (place === null) {
      const add = event.currentTarget.querySelector('#new-place');
      const hidden = this.places.filter((each) => this.hidden(each)).length;
      const items = [{ label: 'New place', icon: 'plus', action: () => this.creating.open() }];
      if (hidden > 0) items.push({ label: hidden === 1 ? 'Show the hidden place' : `Show ${hidden} hidden places`, icon: 'eye', action: () => this.hide(null) });
      this.menu.show({ anchor: add, at, label: 'Places', items });
      return;
    }
    const icons = { start: 'play', stop: 'stop', delete: 'remove' };
    const offered = placeActions(place).filter((each) => !each.disabled);
    const quiet = unavailable(place);
    const items = [
      { label: 'Show', action: () => this.page.open(place.id) },
      ...(quiet ? [] : [{ label: 'New session here', icon: 'plus', action: () => this.newSession(place.id) }]),
      ...(offered.length || quiet ? [{ line: true }] : []),
      ...offered.map((each) => ({ label: each.label, icon: icons[each.action], danger: each.danger, action: () => this.act(place, each.action) })),
      ...(quiet ? [this.hideItem(place)] : []),
    ];
    this.menu.show({ anchor: row, at, label: place.name, items });
  }

  // Hide from sidebar for a place that cannot work here, or Show in sidebar once hidden.
  hideItem(place) {
    return this.hidden(place)
      ? { label: 'Show in sidebar', icon: 'eye', action: () => this.hide(place, false) }
      : { label: 'Hide from sidebar', icon: 'eye-off', action: () => this.hide(place) };
  }

  created(made) {
    this.load().then(() => this.page.open(made.id));
  }

  // Start a machine at once; ask before a stop or a delete. A refusal of a start is shown on
  // the place's page.
  async act(place, action) {
    if (action !== 'start') return this.ask(place, action);
    try {
      await this.kernel.call('kernel.places.start', { id: place.id });
      this.page.notice = null;
    } catch (error) {
      this.page.notice = { title: `${placeKind(place) || 'The service'} refused to start it.`, ...refusal(error) };
    }
    this.soon();
    this.page.draw();
  }

  setUpAsking(dialog) {
    this.dialog = dialog;
    const form = dialog.querySelector('form');
    form.querySelector('.cancel').addEventListener('click', () => dialog.close());
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const { place, action, ending } = this.asking;
      const button = form.querySelector('[type="submit"]');
      button.disabled = true;
      const params = action === 'delete' ? { id: place.id, endSessions: ending } : { id: place.id };
      try {
        await this.kernel.call(`kernel.places.${action}`, params);
        dialog.close();
        this.soon();
      } catch (error) {
        const { reason, counts } = refusal(error);
        this.showAskError([reason, counts].filter(Boolean).join(' '));
      } finally {
        button.disabled = false;
      }
    });
  }

  ask(place, action) {
    const said = confirmation(place, action, this.sessions());
    this.asking = { place, action, ending: said.sessions.length > 0 };
    this.dialog.querySelector('#place-dialog-title').textContent = said.title;
    this.dialog.querySelector('#place-dialog-text').textContent = said.text;
    const list = this.dialog.querySelector('.place-ending');
    list.replaceChildren(...said.sessions.map((session) => sessionLine(session, this.sidebar.names, 'li')));
    list.hidden = said.sessions.length === 0;
    const button = this.dialog.querySelector('[type="submit"]');
    button.textContent = said.button;
    button.className = said.danger ? 'danger' : 'primary';
    this.showAskError(null);
    this.dialog.showModal();
  }

  showAskError(text) {
    const error = this.dialog.querySelector('.error');
    error.hidden = text === null;
    error.textContent = text ?? '';
  }
}
