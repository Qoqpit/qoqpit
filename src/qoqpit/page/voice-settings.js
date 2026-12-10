// The Voice page of the settings, which holds only choices: Reads aloud, the engine that
// reads aloud, with its woman's and its man's voice, listed from that engine for the
// listening language, and the one the conversation speaks with; and Writes down, the engine
// that writes down what is said, with where the sound goes (both cards from
// voice-engine-settings.js). Each is chosen once for every device; what is this device's
// alone, the browser's own voices and a service's key, says so beside it. Under one folded
// More: the voice's switch, its speed, the listening language, chosen from a list whose first
// entry follows the browser, and the conversation's way of listening, pause, tones and
// progress. The spoken commands are help in the conversation's own menu (voice-help.js).

import { icon } from './icons.js';
import { voiceOptions } from './voice-view.js';
import { listeningNote, makerOf } from './voice-model.js';
import { BROWSER, SPEAKER, WRITER } from './voice-engines.js';
import { EngineSettings } from './voice-engine-settings.js';
import { BROWSER_PICKS, PICKS, SIDE, SIDES, keepPick, picksKey, sideChoices, sidePicks } from './voice-picks.js';

export const VOICE_PAGE = 'voice';
const LISTENING = 'kernel.voiceListening';
const MORE = ['kernel.voice', 'kernel.voiceRate'];
const CONVERSATION = [
  'kernel.voiceMode',
  'kernel.voicePause',
  'kernel.voiceTones',
  'kernel.voiceProgress',
  'kernel.voiceProgressEvery',
];
const SIDE_LABELS = { woman: 'Woman\'s voice', man: 'Man\'s voice' };
// The languages offered for listening besides the browser's own.
const SPOKEN = ['pl-PL', 'en-US', 'en-GB', 'de-DE', 'fr-FR', 'es-ES', 'it-IT', 'uk-UA', 'cs-CZ', 'nl-NL', 'pt-PT', 'pt-BR', 'sv-SE', 'ja-JP', 'zh-CN'];
const SAMPLES = {
  pl: 'Tak brzmi głos, który czyta odpowiedzi po polsku.',
  en: 'This is the voice that reads answers in English.',
};

export function languageName(language, display = 'en') {
  try {
    return new Intl.DisplayNames([display], { type: 'language' }).of(language) ?? language;
  } catch {
    return language;
  }
}

// The choices of the listening language: the browser's own first, named, then each common
// language; a chosen language not among them is offered too.
export function listeningChoices(browserLanguage, chosen = '') {
  const tags = SPOKEN.includes(chosen) || !chosen ? SPOKEN : [...SPOKEN, chosen];
  return [
    { id: '', label: `Browser's language (${languageName(browserLanguage.split('-')[0])})` },
    ...tags.map((tag) => ({ id: tag, label: languageName(tag) })),
  ].map((choice) => ({ ...choice, chosen: choice.id === chosen }));
}

export class VoiceSettings {
  constructor({ store, window: settings, listener, speaker, reader, engines, userAgent = navigator.userAgent, language = navigator.language }) {
    Object.assign(this, { store, settings, listener, speaker, reader, language, engines });
    this.maker = makerOf(userAgent);
    this.engineRows = new EngineSettings({ engines, store, settings, page: VOICE_PAGE });
    this.moreOpen = false;
    speaker.onVoices?.(() => settings.refresh(VOICE_PAGE));
  }

  page() {
    return { id: VOICE_PAGE, label: 'Voice', icon: 'mic', render: (body) => this.render(body), keys: [SPEAKER, WRITER, SIDE, PICKS, BROWSER_PICKS, ...MORE, LISTENING, ...CONVERSATION] };
  }

  options() {
    return voiceOptions((key) => this.store.get(key), this.language, this.speaker.engine ?? BROWSER);
  }

  render(body) {
    body.append(
      this.engineRows.card('speaking', { rows: [...this.voices(), ...this.settings.settingRows([SIDE]).children] }),
      this.engineRows.card('listening', { about: this.where() }),
      this.more(),
    );
  }

  // Everything else, folded under More, open again after a drawing while it was open.
  more() {
    const fold = element('details', 'set-advanced voice-more');
    fold.open = this.moreOpen;
    fold.addEventListener('toggle', () => { this.moreOpen = fold.open; });
    const summary = element('summary', 'set-section');
    summary.append(icon('fold'), element('span', '', 'More'));
    const card = this.settings.settingRows([...MORE, ...CONVERSATION]);
    card.insertBefore(this.listening(), card.children[MORE.length] ?? null);
    fold.append(summary, card);
    return fold;
  }

  // Where the sound of the person's voice goes, under the engine that writes it down.
  where() {
    const { reason, available } = this.listener;
    const engine = this.listener.engine ?? BROWSER;
    const named = this.engines.engine(engine, 'listening');
    const text = engine === BROWSER || !available
      ? listeningNote({ available, reason, maker: this.maker })
      : named.where ?? `${named.name} hears a recording of each phrase you say, cut at your pauses, and writes it down; the sound goes to the service with this device's key.`;
    return element('p', 'voice-where', text);
  }

  listening() {
    const select = document.createElement('select');
    select.setAttribute('aria-label', 'Listening language');
    const chosen = this.store.get(LISTENING)?.value ?? '';
    for (const choice of listeningChoices(this.language, chosen)) {
      select.append(new Option(choice.label, choice.id, choice.chosen, choice.chosen));
    }
    select.addEventListener('change', () => this.listen(select.value));
    const control = element('div', 'set-ctl');
    control.append(select);
    return row('Listening language', control, 'This device only', element('p', '', 'The language you speak, and the one the voices are listed for.'));
  }

  async listen(language) {
    try {
      this.store.put(await this.store.write(LISTENING, language));
      this.settings.saved();
    } catch {
      // The kernel kept the language it had.
    }
    this.settings.refresh(VOICE_PAGE);
  }

  // The voices the engine `engine` reads with: the browser's own, or the engine's.
  engineVoices(engine) {
    return engine === BROWSER ? this.speaker.browser?.voices() ?? this.speaker.voices() : this.engines.voices(engine);
  }

  // The woman's and the man's voice of the engine that reads aloud, listed from it alone for
  // the listening language, each with Try.
  voices() {
    const engine = this.engines.chosen('speaking');
    const own = engine === BROWSER;
    if (own && !(this.speaker.browser ?? this.speaker).available) {
      return [row('Voices', null, null, element('p', '', 'This browser cannot read aloud.'))];
    }
    const { picks, language } = this.options();
    const voices = this.engineVoices(engine);
    const name = own ? 'This browser\'s own voices' : `The voices of ${this.engines.engine(engine, 'speaking')?.name ?? engine}`;
    const rows = SIDES.map((side) => {
      const id = `voice-${side}`;
      const select = document.createElement('select');
      select.id = id;
      for (const choice of sideChoices(voices, language, side, sidePicks(picks, engine, side))) {
        select.append(new Option(choice.label, choice.id, choice.chosen, choice.chosen));
      }
      select.addEventListener('change', () => this.choose(engine, side, language, select.value));
      const sample = element('button', 'small ghost', 'Try');
      sample.type = 'button';
      sample.setAttribute('aria-label', `Try the ${SIDE_LABELS[side].toLowerCase()}`);
      sample.addEventListener('click', () => this.reader.read(SAMPLES[language.split('-')[0]] ?? languageName(language, language), { key: `sample:${side}`, side }));
      const control = element('div', 'set-ctl');
      control.append(select, sample);
      const node = row(SIDE_LABELS[side], control, own ? 'This device only' : null, element('p', '', `${name} in ${languageName(language)}.`), id);
      node.dataset.side = side;
      return node;
    });
    if (own && voices.length === 0) {
      rows.push(element('p', 'voice-where', 'This browser offers no voices on this device, so an answer read aloud may not be heard.'));
    }
    if (own && voices.some((voice) => !voice.local && !voice.service)) {
      rows.push(element('p', 'voice-where', 'An online voice sends the text it reads over the network to a speech service, which the browser does not name and need not be its maker\'s; a voice of this device keeps the text here.'));
    }
    return rows;
  }

  async choose(engine, side, language, id) {
    try {
      this.store.put(await this.store.write(picksKey(engine), keepPick(this.options().picks, engine, side, language, id)));
      this.settings.saved();
    } catch {
      this.settings.refresh(VOICE_PAGE);
    }
  }
}

// A row of the page: its label, naming the control `of` when given, this device's scope,
// what it is, and its control.
function row(label, control, scope = null, description = null, of = null) {
  const node = element('div', 'set-row');
  const text = element('div', 'set-text');
  const line = element('div', 'set-label-line');
  const name = element(of === null ? 'span' : 'label', 'set-label', label);
  if (of !== null) name.htmlFor = of;
  line.append(name);
  if (scope !== null) line.append(element('span', 'set-scope', scope));
  text.append(line);
  if (description !== null) text.append(description);
  node.append(text);
  if (control !== null) node.append(control);
  return node;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
