// The Voice page of the settings: the shared choices, drawn from their descriptions; then
// Voice engine, the engines that read aloud and write down with their keys
// (voice-engine-settings.js); Conversation, its way of listening, its pause and tones; its spoken commands;
// Listening, whether this browser listens and where the sound of the person's voice goes,
// with the listening language chosen from a list whose first entry follows the browser;
// then Voices, the voice this device reads each language with in the engine that reads
// aloud.

import { voiceOptions } from './voice-view.js';
import { base, chooseVoice, keepVoice, listeningNote, makerOf, voiceLanguages, voiceNote } from './voice-model.js';
import { BROWSER, LISTENER, SPEAKER } from './voice-engines.js';
import { EngineSettings } from './voice-engine-settings.js';
import { COMMANDS } from './voice-commands.js';

export const VOICE_PAGE = 'voice';
const KEYS = ['kernel.voice', 'kernel.voiceReadNew', 'kernel.voiceRate', 'kernel.voiceBriefAnswers'];
const LISTENING = 'kernel.voiceListening';
const CONVERSATION = [
  'kernel.voiceMode',
  'kernel.voicePause',
  'kernel.voiceTones',
  'kernel.voiceProgress',
  'kernel.voiceProgressEvery',
];
const COMMANDS_LEAD = 'Say a command on its own, in Polish or English, in Auto or in your turn in Manual. Inside a longer sentence it is sent as words. A command is never sent to the agent.';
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

// The choices of a language's voice: automatic, naming the voice it picks now, then every
// voice of the device for the language, each saying whether the text leaves the device.
export function voiceChoices(voices, language, chosen) {
  const own = voices.filter((voice) => base(voice.language) === base(language));
  const automatic = chooseVoice(voices, language, {});
  return [
    { id: '', label: automatic === null ? 'Automatic: the browser picks' : `Automatic: ${voiceNote(automatic)}` },
    ...own.map((voice) => ({ id: voice.id, label: voiceNote(voice) })),
  ].map((choice) => ({ ...choice, chosen: (chosen[base(language)] ?? '') === choice.id }));
}

export class VoiceSettings {
  constructor({ store, window: settings, listener, speaker, reader, engines, userAgent = navigator.userAgent, language = navigator.language }) {
    Object.assign(this, { store, settings, listener, speaker, reader, language, engines });
    this.maker = makerOf(userAgent);
    this.engineRows = new EngineSettings({ engines, store, settings, page: VOICE_PAGE });
    speaker.onVoices?.(() => settings.refresh(VOICE_PAGE));
  }

  page() {
    return { id: VOICE_PAGE, label: 'Voice', icon: 'mic', render: (body) => this.render(body), keys: [...KEYS, SPEAKER, LISTENER, ...CONVERSATION, LISTENING] };
  }

  options() {
    return voiceOptions((key) => this.store.get(key), this.language, this.speaker.engine ?? BROWSER);
  }

  render(body) {
    body.append(
      this.settings.settingRows(KEYS),
      element('h4', 'set-section', 'Voice engine'),
      this.engineRows.card(),
      element('h4', 'set-section', 'Conversation'),
      this.settings.settingRows(CONVERSATION),
      ...this.commands(),
      ...this.listening(),
      element('h4', 'set-section', 'Voices'),
      this.voices(),
    );
  }

  // The spoken commands with their words in Polish and English, said above their card.
  commands() {
    const card = element('div', 'set-card voice-commands');
    for (const command of COMMANDS) {
      const words = element('div', 'set-ctl voice-words');
      const word = (text, lang) => {
        const node = element('span', 'voice-word', lang === 'pl' ? `„${text}”` : `“${text}”`);
        node.lang = lang;
        return node;
      };
      words.append(...command.words.pl.map((text) => word(text, 'pl')), ...command.words.en.map((text) => word(text, 'en')));
      card.append(row(command.label, words, null, element('p', '', command.description)));
    }
    return [element('h4', 'set-section', 'Spoken commands'), element('p', 'set-section-about', COMMANDS_LEAD), card];
  }

  // The Listening section: where the sound goes, said above its card, and the language.
  listening() {
    const { reason, available } = this.listener;
    const engine = this.listener.engine ?? BROWSER;
    const named = this.engines.engine(engine, 'listening');
    const text = engine === BROWSER || !available
      ? listeningNote({ available, reason, maker: this.maker })
      : named.where ?? `${named.name} hears a recording of each phrase you say, cut at your pauses, and writes it down; the sound goes to the service with this device's key.`;
    const card = element('div', 'set-card voice-listening');
    const select = document.createElement('select');
    select.setAttribute('aria-label', 'Listening language');
    const chosen = this.store.get(LISTENING)?.value ?? '';
    for (const choice of listeningChoices(this.language, chosen)) {
      select.append(new Option(choice.label, choice.id, choice.chosen, choice.chosen));
    }
    select.addEventListener('change', () => this.listen(select.value));
    const control = element('div', 'set-ctl');
    control.append(select);
    card.append(row('Listening language', control, 'This device only', element('p', '', 'The language you speak.')));
    return [element('h4', 'set-section', 'Listening'), element('p', 'set-section-about voice-where', text), card];
  }

  async listen(language) {
    try {
      this.store.put(await this.store.write(LISTENING, language));
      this.settings.saved();
    } catch {
      this.settings.refresh(VOICE_PAGE);
    }
  }

  voices() {
    const card = element('div', 'set-card voice-voices');
    if (!this.speaker.available) {
      card.append(row('Voices on this device', null, null, element('p', '', 'This browser cannot read aloud.')));
      return card;
    }
    const { chosen, language } = this.options();
    const voices = this.speaker.voices();
    for (const each of voiceLanguages(language, chosen)) {
      const select = document.createElement('select');
      select.setAttribute('aria-label', `Voice for ${languageName(each)}`);
      for (const choice of voiceChoices(voices, each, chosen)) {
        select.append(new Option(choice.label, choice.id, choice.chosen, choice.chosen));
      }
      select.addEventListener('change', () => this.choose(each, select.value));
      const sample = element('button', 'small ghost', 'Try');
      sample.type = 'button';
      sample.addEventListener('click', () => this.reader.read(SAMPLES[each] ?? languageName(each, each), { key: `sample:${each}` }));
      const control = element('div', 'set-ctl');
      control.append(select, sample);
      const text = `Voice for ${languageName(each)}`;
      card.append(row(text, control, 'This device only'));
    }
    if (voices.length === 0) {
      card.append(element('p', 'voice-where', 'This browser offers no voices on this device, so an answer read aloud may not be heard.'));
    }
    if (voices.some((voice) => !voice.local && !voice.service)) {
      card.append(element('p', 'voice-where', 'An online voice sends the text it reads over the network to a speech service, which the browser does not name and need not be its maker\'s; a voice of this device keeps the text here.'));
    }
    return card;
  }

  async choose(language, id) {
    const value = keepVoice(this.options().voices, language, id, this.speaker.engine ?? BROWSER);
    try {
      this.store.put(await this.store.write('kernel.voices', value));
      this.settings.saved();
    } catch {
      this.settings.refresh(VOICE_PAGE);
    }
  }
}

function row(label, control, scope = null, description = null) {
  const node = element('div', 'set-row');
  const text = element('div', 'set-text');
  const line = element('div', 'set-label-line');
  line.append(element('span', 'set-label', label));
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
