// What the page command of an agent moves on this page (page_commands.py, Task 149), as moves
// of the page (page-moves.js): `session` shows another session, `view` a view of a session,
// `settings` a page of Settings, `terminal` opens a plain terminal beside the agent's own
// session and shows it in the terminal view alone, and `textSize` and `voice` set this
// device's text size and the voice the conversation speaks with as Settings does. Each says what it did, or refuses with why, and does nothing then. The
// functions above `PageCommands` hold its logic and know nothing of the page.

import { Refusal } from './page-moves.js';
import { offersBeside } from './plain-terminals.js';
import { keepPick, picksKey } from './voice-picks.js';

const START = 'kernel.plainTerminals.start';
// Voices named in a refusal, at most, so that it stays short.
const LISTED = 8;

const plain = (text) => String(text ?? '').trim().toLowerCase();

// The one of `things` named `wanted` by its id or label, else the one alone whose label holds
// it; null for none or several.
export function named(things, wanted, label = (thing) => thing.label) {
  const asked = plain(wanted);
  const exact = things.filter((thing) => plain(thing.id) === asked || plain(label(thing)) === asked);
  if (exact.length === 1) return exact[0];
  const near = things.filter((thing) => plain(label(thing)).includes(asked));
  return exact.length === 0 && near.length === 1 ? near[0] : null;
}

// The setting and its value with `voice` chosen as `side`'s voice for its language in
// `engine`, the one reading aloud, or with every language of that side back to the automatic
// voice for null; every other choice stays.
export function voicesWith(picks, voice, engine = 'browser', side = 'man') {
  const key = picksKey(engine);
  if (voice !== null) return { key, value: keepPick(picks, engine, side, voice.language, voice.id) };
  const cleared = { ...picks, [engine]: { ...(picks[engine] ?? {}), [side]: {} } };
  return { key, value: keepPick(cleared, engine, side, '', '') };
}

// The views of `session` among `views` (main-area.js), as `available` says.
export function viewsOf(views, session, harnesses) {
  return views.filter((view) => view.available(session, harnesses));
}

export class PageCommands {
  // `sidebar` keeps the sessions and chooses one, `main` is the main area with its views,
  // `settings` the Settings window, `store` the settings' store, `speaker` the device's voices
  // and `voiceOptions()` the voice's options now (voice-view.js), with every engine's voices
  // chosen and the side the conversation speaks with.
  constructor({ kernel, moves, sidebar, main, settings, store, speaker, voiceOptions }) {
    Object.assign(this, { kernel, sidebar, main, settings, store, speaker, voiceOptions });
    moves.handle('session', (move) => this.session(move));
    moves.handle('view', (move) => this.view(move));
    moves.handle('settings', (move) => this.openSettings(move));
    moves.handle('terminal', (move) => this.terminal(move));
    moves.handle('textSize', (move) => this.textSize(move));
    moves.handle('voice', (move) => this.voice(move));
  }

  known(id) {
    const session = this.sidebar.list.get(id);
    if (session === null) throw new Refusal('This page does not list that session');
    return session;
  }

  show(id) {
    if (this.sidebar.choice !== id) this.sidebar.choose(id);
  }

  session({ args }) {
    const session = this.known(args.session);
    this.show(session.id);
    return `Showing ${session.name}.`;
  }

  view({ args }) {
    const session = this.known(args.session);
    const views = viewsOf(this.main.views, session, this.sidebar.harnesses ?? []);
    const view = views.find((each) => each.id === args.view);
    if (view === undefined) {
      const offered = views.map((each) => each.label).join(', ') || 'none';
      throw new Refusal(`${session.name} has no ${args.view} view on this page; it has: ${offered}`);
    }
    this.show(session.id);
    this.main.choose(view.id);
    return `${session.name} shows ${view.label.toLowerCase()} now.`;
  }

  openSettings({ args }) {
    const pages = this.settings.groups().flatMap((group) => group.items);
    const page = named(pages, args.page);
    if (page === null) throw new Refusal(`Settings has no page ${args.page}; it has: ${pages.map((each) => each.label).join(', ')}`);
    this.settings.open(page.id);
    return `Opened Settings on the ${page.label} page.`;
  }

  async terminal({ session: id }) {
    const session = this.known(id);
    if (!offersBeside(session, this.sidebar.places)) throw new Refusal(`No terminal can open beside ${session.name}`);
    this.show(id);
    let info;
    try {
      info = await this.kernel.call(START, { beside: id });
    } catch (error) {
      throw new Refusal(`The terminal did not open: ${error.reason ?? error.message}`);
    }
    this.sidebar.plain.opened(info, true);
    // Why: the person asked for a terminal, so it is shown alone rather than beside the chat
    // in which they asked, as the head menu's terminal beside is.
    this.main.choose('terminal');
    return `Opened ${info.name} beside ${session.name}, in ${info.folder}.`;
  }

  async textSize({ args }) {
    this.store.put(await this.store.write('kernel.textSize', args.size));
    return `The text size is now ${args.size} px on this device.`;
  }

  async voice({ args }) {
    if (!this.speaker.available) throw new Refusal('This browser cannot read aloud');
    const voices = this.speaker.voices();
    const voice = args.voice === '' ? null : named(voices, args.voice, (each) => each.name);
    if (voice === null && args.voice !== '') {
      const names = voices.slice(0, LISTED).map((each) => each.name).join(', ') || 'none';
      throw new Refusal(`This device has no one voice named ${args.voice}; it has: ${names}`);
    }
    const engine = this.speaker.engine ?? 'browser';
    const { picks, side } = this.voiceOptions();
    const { key, value } = voicesWith(picks, voice, engine, side);
    this.store.put(await this.store.write(key, value));
    const where = engine === 'browser' ? 'on this device' : 'on every device';
    return voice === null ? `Answers are read in the automatic voice ${where}.` : `Answers in its language are read by ${voice.name} ${where}.`;
  }
}
