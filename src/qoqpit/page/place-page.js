// A place's page, shown in the main area in place of the session when its row in the
// sidebar is chosen (places.js): what it is doing while it settles, why it cannot be reached,
// quietly why it cannot work on this computer with Hide from sidebar,
// a refusal of its service or the sessions a stop interrupted, its name with New session there and the actions it offers,
// its state, kind and sessions in a line, its disk and memory from the Place state plugin,
// and its sessions, each opening the session, with Resume where it can be. It is the main
// area's tab, in the room of the plugins' screens, and goes when another tab or a session
// takes its place.

import { icon } from './icons.js';
import { placeActions, placeIcon, placeKind, placeSessions, placeState, resources, settlingText, stoppedText, unavailable } from './places-model.js';
import { markOf, sessionMark } from './session-mark.js';
import { stateLabel } from './session-row.js';

const ACTION_ICONS = { start: 'play', stop: 'stop', delete: 'remove' };

export function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// A place's state as a small part of a row or a line: its dot, or its turning mark while it
// settles, and its words.
export function stateMark(shown) {
  const state = element('span', 'place-state');
  const mark = element('span', shown.settling ? 'spinner' : 'dot');
  if (!shown.settling) mark.dataset.state = shown.dot;
  mark.setAttribute('aria-hidden', 'true');
  state.append(mark, shown.label);
  return state;
}

export function placePicture(place) {
  const picture = element('span', 'place-icon');
  picture.append(icon(placeIcon(place)));
  return picture;
}

// A session as the dialog and the place's page list it: its dot, its mark, its name and
// its state in words.
export function sessionLine(session, names, tag = 'div') {
  const line = element(tag, 'place-session');
  const dot = element('span', 'dot');
  dot.dataset.state = session.state;
  line.append(dot, sessionMark(markOf(session, names)), element('span', 'place-session-name', session.name), element('span', 'place-session-state', stateLabel(session)));
  return line;
}

function iconButton(text, name, className, action) {
  const button = element('button', className);
  button.type = 'button';
  button.append(icon(name), element('span', '', text));
  button.addEventListener('click', action);
  return button;
}

function capital(text) {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

export class PlacePage {
  // `places` is the Places, with the list, the figures, the sessions and the actions;
  // `closed()` is called once the page goes.
  constructor({ kernel, root, main, places, closeScreens, closed }) {
    Object.assign(this, { kernel, main, places, closeScreens, closed });
    this.room = root.querySelector('#screen');
    this.id = null;
    this.tab = null;
    this.notice = null;
    this.node = element('section', 'place-page');
    this.node.setAttribute('aria-label', 'Place');
    this.node.hidden = true;
  }

  // Show the place `id` by itself in the main area.
  open(id) {
    if (this.places.get(id) === null) return;
    if (this.id !== id) this.notice = null;
    this.closeScreens();
    this.id = id;
    this.draw();
    this.places.draw();
    this.places.readFigures();
  }

  // Show the session again in the main area.
  close() {
    if (this.id === null) return;
    const { tab } = this;
    this.leave();
    if (this.main.tab === tab) this.main.showTab(null);
  }

  leave() {
    this.id = null;
    this.tab = null;
    this.notice = null;
    this.node.remove();
    this.closed();
  }

  draw() {
    if (this.id === null) return;
    const place = this.places.get(this.id);
    if (place === null) {
      this.close();
      return;
    }
    if (this.tab?.title !== place.name || this.main.tab !== this.tab) this.showTab(place);
    const sessions = this.places.sessions();
    const shown = placeState(place, sessions);
    const focused = this.node.contains(document.activeElement) ? document.activeElement.dataset.action : null;
    const body = element('div', 'place-body');
    body.append(...[this.banner(place, shown, sessions), this.head(place, shown, sessions), this.resources(place), this.sessionList(place, sessions)].filter((part) => part !== null));
    this.node.replaceChildren(body);
    if (focused) this.node.querySelector(`[data-action="${focused}"]`)?.focus();
  }

  showTab(place) {
    this.tab = { title: place.name, closed: () => this.tab === this.main.tab || this.leave() };
    if (!this.node.isConnected) this.room.append(this.node);
    for (const child of this.room.children) child.hidden = child !== this.node;
    this.main.showTab(this.tab);
  }

  // What the place is doing while it settles, why it cannot be reached, the refusal of its
  // service, why it cannot work on this computer, or the sessions a stop interrupted with
  // Start, above its name.
  bannerParts(place, shown, sessions) {
    const stopped = stoppedText(place, sessions);
    if (shown.settling) return ['settling', 'spinner', shown.label, settlingText(place)];
    if (this.notice !== null) return ['refused', 'warning', this.notice.title, [this.notice.reason, this.notice.counts].filter(Boolean).join(' ')];
    if (unavailable(place)) return ['unavailable', 'info', 'Unavailable on this computer', capital(shown.reason)];
    if (shown.reason) return ['unreachable', 'warning', `${shown.label}`, capital(shown.reason)];
    return stopped !== null ? ['stopped', 'warning', shown.label, stopped] : null;
  }

  banner(place, shown, sessions) {
    const parts = this.bannerParts(place, shown, sessions);
    if (parts === null) return null;
    const [kind, mark, title, text] = parts;
    const banner = element('div', `place-banner ${kind}`);
    if (kind !== 'unavailable') banner.setAttribute('role', kind === 'settling' ? 'status' : 'alert');
    const sign = mark === 'spinner' ? element('span', 'spinner') : icon(mark);
    const words = element('div', 'place-banner-words');
    words.append(element('p', 'place-banner-title', title), element('p', 'place-banner-text', text));
    if (kind === 'stopped' && placeActions(place).some((each) => each.action === 'start' && !each.disabled)) {
      const start = element('button', 'small primary place-banner-action', 'Start');
      start.type = 'button';
      start.dataset.action = 'banner-start';
      start.addEventListener('click', () => this.places.act(place, 'start'));
      words.append(start);
    }
    banner.append(sign, words);
    return banner;
  }

  head(place, shown, sessions) {
    const head = element('header', 'place-head');
    const actions = element('div', 'place-actions');
    // A stopped machine's main action is Start; New session comes back once it runs.
    const stopped = place.machine?.phase === 'stopped';
    if (unavailable(place)) {
      const hidden = this.places.hidden(place);
      const hide = iconButton(hidden ? 'Show in sidebar' : 'Hide from sidebar', hidden ? 'eye' : 'eye-off', 'small ghost', () => this.places.hide(place, !hidden));
      hide.dataset.action = 'hide';
      actions.append(hide);
    } else if (!stopped) {
      const start = iconButton('New session', 'plus', 'small primary', () => this.places.newSession(place.id));
      start.dataset.action = 'new-session';
      actions.append(start);
    }
    for (const each of placeActions(place)) {
      const look = stopped && each.action === 'start' ? 'primary' : `ghost${each.danger ? ' place-danger' : ''}`;
      const button = iconButton(each.label, ACTION_ICONS[each.action], `small ${look}`, () => this.places.act(place, each.action));
      button.dataset.action = each.action;
      button.disabled = each.disabled;
      actions.append(button);
    }
    const facts = element('p', 'place-facts');
    const kind = element('span', 'place-fact');
    kind.append(placePicture(place), [placeKind(place), place.about?.detail].filter(Boolean).join(' · '));
    const count = placeSessions(place, sessions).length;
    facts.append(stateMark(shown), kind, element('span', 'place-fact', count === 1 ? '1 session' : `${count} sessions`));
    if (place.about?.delete) facts.append(element('span', 'place-fact', 'Made by Qoqpit'));
    head.append(element('h2', 'place-title', place.name), actions, facts);
    return head;
  }

  // Its disk and memory, or why they are not measured; nothing without the Place state
  // plugin, nor for a place that cannot work on this computer, whose banner says why.
  resources(place) {
    const shown = unavailable(place) ? null : resources(this.places.figures.get(place.id));
    if (shown === null) return null;
    const card = element('div', 'place-card');
    for (const row of shown.rows) {
      const line = element('div', 'place-resource');
      line.title = row.detail;
      line.dataset.level = row.warning ? 'warning' : 'normal';
      const bar = element('span', 'indicator-bar');
      const fill = element('span', 'indicator-fill');
      fill.style.width = `${Math.round(Math.min(1, row.share) * 100)}%`;
      bar.append(fill);
      const figures = element('span', 'place-resource-figures');
      figures.append(bar, element('span', 'place-resource-value', row.value));
      if (row.warning) figures.prepend(element('span', 'place-resource-warning', row.warning));
      line.append(element('span', 'place-resource-label', row.label), figures);
      card.append(line);
    }
    if (shown.unmeasured) {
      const line = element('div', 'place-resource unmeasured');
      const words = element('div', 'place-resource-words');
      words.append(element('span', 'place-resource-label', shown.rows.length ? 'Not measured now' : 'Disk and memory'), element('span', 'place-resource-why', `${capital(shown.unmeasured).replace(/\.$/, '')}.`));
      line.append(words);
      card.append(line);
    }
    return section('Resources', card);
  }

  sessionList(place, sessions) {
    const mine = placeSessions(place, sessions);
    const card = element('div', 'place-card');
    const empty = unavailable(place) ? 'No sessions here.' : 'No sessions here yet. New session starts one in this place.';
    if (mine.length === 0) card.append(element('p', 'place-empty', empty));
    for (const session of mine) {
      const row = element('div', 'place-session-row');
      const open = sessionLine(session, this.places.sidebar.names, 'button');
      open.type = 'button';
      open.addEventListener('click', () => this.places.sidebar.choose(session.id));
      row.append(open);
      const resume = this.places.sidebar.resumes.button(session, session.name);
      if (resume !== null) row.append(resume);
      card.append(row);
    }
    return section('Sessions', card);
  }
}

function section(title, card) {
  const part = element('section', 'place-section');
  part.append(element('h3', 'place-section-title', title), card);
  return part;
}
