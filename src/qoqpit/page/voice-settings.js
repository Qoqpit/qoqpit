// The Voice page of the settings: the shared choices and the listening language, drawn from
// their descriptions; the conversation's way of listening, its pause and tones; the spoken
// commands of Auto; whether this browser listens and where the sound of the person's voice
// goes; and the voice this device reads each language with.

import { voiceOptions } from './voice-view.js';
import { base, chooseVoice, keepVoice, listeningNote, makerOf, voiceLanguages, voiceNote } from './voice-model.js';
import { modeChoice } from './voice-start.js';
import { COMMANDS } from './voice-talk.js';

export const VOICE_PAGE = 'voice';
const KEYS = ['kernel.voice', 'kernel.voiceReadNew', 'kernel.voiceRate', 'kernel.voiceBrief', 'kernel.voiceListening'];
const MODE = 'kernel.voiceMode';
const CONVERSATION = ['kernel.voicePause', 'kernel.voiceTones'];
const COMMANDS_LEAD = 'Say a command on its own, in Polish or English. Inside a longer sentence it is sent as words. A command is never sent to the agent.';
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
  constructor({ store, window: settings, listener, speaker, reader, userAgent = navigator.userAgent, language = navigator.language }) {
    Object.assign(this, { store, settings, listener, speaker, reader, language });
    this.maker = makerOf(userAgent);
    this.mode = null;
    speaker.onVoices?.(() => settings.refresh(VOICE_PAGE));
    store.onChange((key) => (key === MODE || key === null) && this.mode?.set(this.options().mode));
  }

  page() {
    return { id: VOICE_PAGE, label: 'Voice', icon: 'mic', render: (body) => this.render(body) };
  }

  options() {
    return voiceOptions((key) => this.store.get(key), this.language);
  }

  render(body) {
    body.append(this.settings.settingRows(KEYS), this.conversation(), this.commands(), this.listening(), this.voices());
  }

  // How the conversation listens, the pause that ends a turn in Auto and the turns' tones.
  conversation() {
    const card = this.settings.settingRows(CONVERSATION);
    const setting = this.store.get(MODE);
    if (setting !== null) {
      const node = element('div', 'set-row');
      node.dataset.key = MODE;
      const text = element('div', 'set-text');
      const name = element('span', 'set-label', setting.label);
      name.id = 'voice-mode-label';
      text.append(name, element('p', '', setting.description));
      const control = element('div', 'set-ctl');
      this.mode = modeChoice({ labelledBy: name.id, chosen: this.options().mode, onChoose: (mode) => this.chooseMode(mode) });
      control.append(this.mode.node);
      node.append(text, control);
      card.prepend(node);
    }
    return section('Conversation', null, card);
  }

  // The spoken commands of Auto with their words in Polish and English.
  commands() {
    const card = element('div', 'set-card voice-commands');
    for (const command of COMMANDS) {
      const words = element('div', 'set-ctl voice-words');
      const polish = element('span', 'voice-word', `„${command.words.pl}”`);
      polish.lang = 'pl';
      const english = element('span', 'voice-word', `“${command.words.en}”`);
      english.lang = 'en';
      words.append(polish, english);
      card.append(row(command.label, words, null, element('p', '', command.description)));
    }
    return section('Spoken commands in Auto', COMMANDS_LEAD, card);
  }

  async chooseMode(mode) {
    this.mode?.set(mode);
    try {
      this.store.put(await this.store.write(MODE, mode));
      this.settings.saved();
    } catch {
      this.settings.refresh(VOICE_PAGE);
    }
  }

  listening() {
    const card = element('div', 'set-card voice-listening');
    const { reason, available } = this.listener;
    const text = listeningNote({ available, reason, maker: this.maker });
    card.append(row('Speech recognition', null, null, element('p', 'voice-where', text)));
    return card;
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
    if (voices.some((voice) => !voice.local)) {
      card.append(element('p', 'voice-where', 'An online voice sends the text it reads over the network to a speech service, which the browser does not name and need not be its maker\'s; a voice of this device keeps the text here.'));
    }
    return card;
  }

  async choose(language, id) {
    const value = keepVoice(this.options().chosen, language, id);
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
  text.append(element('span', 'set-label', label));
  if (description !== null) text.append(description);
  if (scope !== null) text.append(element('span', 'set-scope', scope));
  node.append(text);
  if (control !== null) node.append(control);
  return node;
}

function section(title, lead, card) {
  const node = element('section', 'voice-section');
  node.append(element('h4', 'voice-section-title', title));
  if (lead !== null) node.append(element('p', 'voice-section-lead', lead));
  node.append(card);
  return node;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
