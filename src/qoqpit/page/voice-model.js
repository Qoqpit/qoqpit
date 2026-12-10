// The logic of talking to a session by voice, which knows nothing of the page: what is
// spoken for an answer, the language of a text and the voice to read it with, the words
// dictated into the message box, and reading aloud; the conversation mode's steps are in
// voice-talk.js. Listening and speaking come from two small interfaces (voice.js gives the
// browser's), so that both are tested with stand-ins.
//
// A listener: `{ available, reason, start({ language, onPartial, onPhrase, onEnd, onLevel, onStart }) }`,
// where `start` gives `{ stop() }`; `onPartial(text)` is what is being heard now and may
// still change (empty when nothing), `onPhrase(text)` a phrase heard for good,
// `onEnd(error)` the end of listening, with an error code or null, `onLevel(level)`,
// when given and where the listener can measure it, the sound's level from 0 to 1, and
// `onStart()`, when given, the moment the browser opened the microphone.
// A speaker: `{ available, voices(), utter(text, { language, voice, rate, onEnd, next }) }`, where
// `utter` gives `{ stop() }`, calls `onEnd(error)` with null or the browser's error code, and
// a voice is `{ id, name, language, local, isDefault }`, with `service` naming the service of
// a voice engine's (voice-engines.js); `next` is the piece read after this one, which a
// speaker may prepare meanwhile, and a speaker's `pieces(spoken)`, when it gives them, are
// the pieces it reads a text in. A listener's `start` may also take `onBusy(busy)`, told
// while speech is heard and not yet written down, and its handle may have `finish()`, which
// stops listening and resolves once what was said up to then has arrived (voice-capture.js).

import { Marked } from './vendor/marked.js';

export const QUIET = 4000;
const PIECE = 200;
const lexer = new Marked({ gfm: true });

// The names said in place of what is skipped, by language.
const SKIPPED = {
  en: { code: 'A code block.', table: 'A table.', link: 'a link', image: 'a picture' },
  pl: { code: 'Blok kodu.', table: 'Tabela.', link: 'link', image: 'obrazek' },
};
const UNNAMED = { code: '', table: '', link: '', image: '' };
const ENTITIES = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'" };
const BARE_ADDRESS = /^(?:[a-z][a-z+.-]*:\/\/|www\.|mailto:)\S*$/i;
const POLISH = /[ąćęłńóśźż]|\b(?:się|nie|że|czy|oraz|jak|już|tak|dla|albo|może)\b/i;
// The makers whose browsers send the sound to their own service, by their documentation.
const SERVER_MAKERS = new Set(['Google', 'Microsoft']);
const ENGLISH = /\b(?:the|and|is|are|you|this|that|with|of|to|it|for|was|not)\b/i;

// The words spoken for an answer written in Markdown: its text, headings, lists and
// quotes read, each block ending a sentence; code blocks and tables named and skipped;
// links read by their text, and a bare address as "a link"; markup never said.
export function spokenText(text, language) {
  return readingOf(text, { language }).spoken;
}

const PROGRESS_MAX = 140;
const ADDRESS = /(?:[a-z][a-z+.-]*:\/\/|www\.)\S+/gi;
const EMAIL = /[\w.+-]+@[\w.-]+\.\w+/g;

// A short line of what the agent said, for the conversation to say while it works: its
// first sentence, with code, tables and addresses left out, cut at a word and ended with
// an ellipsis when it is long. Nothing is asked of a model: the line is the agent's own
// words from the conversation.
export function progressLine(text, language) {
  const plain = String(text ?? '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`[^`\n]*`/g, ' ')
    .replace(/<[^>]*>/g, ' ')
    .replace(FILE, ' ');
  const { spoken } = readingOf(plain, { language, fallback: language, names: UNNAMED });
  const words = tidy(spoken.replace(ADDRESS, ' ').replace(EMAIL, ' '))
    .replace(/^(?:[-*•]\s*)+/, '');
  const clean = dropFiles(words);
  const first = firstSentence(clean);
  if (first === '') return '';
  return shorten(/[.!?…]$/.test(first) ? first : `${first}.`, PROGRESS_MAX);
}

const EXT = /\b[\w./-]+\.[a-z]{1,6}\b/gi;
const PATH = /(?:\/(?:\w[-\w]*\/)+[\w.-]+|\b\w[-\w]*(?:\/\w[-\w]*)+[\w.-]*)/g;
const FILE = new RegExp(`(?<=^|\\s)(?:${PATH.source}|${EXT.source})`, 'gim');

// Drop anything that looks like a file path or a filename with an extension.
function dropFiles(words) {
  return words.replace(PATH, ' ').replace(EXT, ' ').replace(/\s+/g, ' ').trim();
}

// The first sentence of `words`, split at [.!?…] before whitespace or end of text;
// a part ending with a short abbreviation or a digit followed by a period is merged
// with the next part when it starts lowercase; a trailing ":" becomes "."; the first
// sentence with fewer than 3 alphanumeric words is skipped.
function firstSentence(words) {
  const parts = words.split(/(?<=[.!?…])\s+/);
  if (parts.length === 0) return '';
  let sentence = parts[0].trim();
  let i = 1;
  while (i < parts.length) {
    if (/(?:\d|\b\w{1,2})\.$/.test(sentence) && !/^[\p{Lu}\p{Lt}]/u.test(parts[i])) {
      sentence = `${sentence} ${parts[i].trim()}`;
      i += 1;
    } else {
      break;
    }
  }
  sentence = sentence.replace(/:$/, '.');
  const wordCount = sentence.split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length;
  if (wordCount < 3 && i < parts.length) return firstSentence(parts.slice(i).join(' '));
  return sentence;
}

function shorten(text, size) {
  if (text.length <= size) return text;
  const cut = text.lastIndexOf(' ', size);
  return `${text.slice(0, cut > 0 ? cut : size).replace(/[.,;:!?…\s]+$/, '')}…`;
}

function readingOf(text, { language, fallback, names } = {}) {
  const tokens = lexer.lexer(String(text));
  const render = (chosen) => tidy(tokens.map((token) => block(token, chosen)).join(' '));
  // The announcement of a skipped block is chosen after its language is known, unless the
  // caller names them itself, as a progress line leaves them out.
  const selected = language ?? languageOf(render(names ?? UNNAMED), fallback);
  return { language: selected, spoken: render(names ?? (SKIPPED[base(selected)] ?? SKIPPED.en)) };
}

function block(token, names) {
  switch (token.type) {
    case 'code': return names.code;
    case 'table': return names.table;
    case 'space': case 'hr': case 'def': return '';
    case 'list': return token.items.map((item) => sentence(item.tokens.map((t) => block(t, names)).join(' '))).join(' ');
    case 'blockquote': return token.tokens.map((t) => block(t, names)).join(' ');
    case 'html': return sentence(token.text.replace(/<[^>]*>/g, ' '));
    default: return sentence(inline(token, names));
  }
}

function inline(token, names) {
  if (token.type === 'link') {
    const said = token.tokens ? token.tokens.map((t) => inline(t, names)).join('') : token.text;
    return BARE_ADDRESS.test(said.trim()) ? names.link : said;
  }
  if (token.type === 'image') return token.text ? token.text : names.image;
  if (token.type === 'br') return ' ';
  if (token.type === 'html') return token.text.replace(/<[^>]*>/g, '');
  if (token.type === 'list' || token.type === 'code' || token.type === 'table') return block(token, names);
  if (Array.isArray(token.tokens)) return token.tokens.map((t) => inline(t, names)).join('');
  return decode(token.text ?? '');
}

function decode(text) {
  return text.replace(/&(?:amp|lt|gt|quot|#39);/g, (entity) => ENTITIES[entity]);
}

// A block's words as a sentence: ended by a stop unless they end in one already.
function sentence(words) {
  const said = words.replace(/\s+/g, ' ').trim();
  if (said === '') return '';
  return /[.!?…:;]$/.test(said) ? said : `${said}.`;
}

function tidy(text) {
  return text.replace(/[→⇒←↔]/g, ', ').replace(/[*_#|>~`]+/g, ' ').replace(/\s+/g, ' ')
    .replace(/\s+([,.!?:;])/g, '$1').replace(/([.!?:;])(?:\s*[.])+/g, '$1').trim();
}

// Whether `speaker` can read aloud now: the browser has speech and at least one voice. A
// browser may give its voices only after the page started; call this again on
// `speaker.onVoices`. Nothing is spoken to find out.
export function canSpeak(speaker) {
  return Boolean(speaker.available) && speaker.voices().length > 0;
}

export function base(language) {
  return String(language ?? '').split('-')[0].toLowerCase();
}

// The language of a text, for the voice that reads it: Polish or English by their
// commonest marks, else `fallback`, the language the person listens in.
export function languageOf(text, fallback = 'en') {
  if (POLISH.test(text) || /\bjest\b/.test(text)) return 'pl';
  if (ENGLISH.test(text)) return 'en';
  // At the start of a sentence, capitalized Jest can also be the Polish verb.
  if (/(?:^|[.!?…]\s+)Jest\b/.test(text)) return 'pl';
  return base(fallback) || 'en';
}

// The voice that reads `language`: the one chosen for it on this device while the device
// still has it, else the device's default for the language, else one on the device, else
// any for it; null when the device has none, and the browser then picks.
export function chooseVoice(voices, language, chosen = {}) {
  const wanted = base(language);
  const own = voices.filter((voice) => base(voice.language) === wanted);
  const kept = own.find((voice) => voice.id === chosen[wanted]);
  return kept ?? own.find((voice) => voice.isDefault) ?? own.find((voice) => voice.local) ?? own[0] ?? null;
}

// The languages the voice settings offer a voice for: Polish and English, the listening
// language, and any with a voice chosen already.
export function voiceLanguages(listening, chosen = {}) {
  return [...new Set(['pl', 'en', base(listening), ...Object.keys(chosen)].filter(Boolean))];
}

// The chosen voices as kept in the device setting `kernel.voices`, the browser's by their
// language and a voice engine's as `<engine>:<language>`; nothing for a value that is not
// an object of names.
export function readVoices(text) {
  try {
    const voices = JSON.parse(text ?? '{}');
    return voices !== null && typeof voices === 'object' && !Array.isArray(voices) ? voices : {};
  } catch {
    return {};
  }
}

// The voices chosen for `engine`, by their language.
export function engineVoices(voices, engine = 'browser') {
  const prefix = engine === 'browser' ? '' : `${engine}:`;
  return Object.fromEntries(Object.entries(voices)
    .filter(([key]) => (prefix === '' ? !key.includes(':') : key.startsWith(prefix)))
    .map(([key, id]) => [key.slice(prefix.length), id]));
}

// The value of `kernel.voices` with `id` chosen for `language` of `engine`, every other
// choice kept; an empty id goes back to the automatic voice.
export function keepVoice(voices, language, id, engine = 'browser') {
  const kept = { ...voices };
  const key = engine === 'browser' ? base(language) : `${engine}:${base(language)}`;
  if (id === '') delete kept[key];
  else kept[key] = id;
  return JSON.stringify(kept);
}

// The pieces an answer is read in, a few sentences each, since some browsers cut off a
// long utterance; a sentence longer than a piece is cut at its spaces.
export function pieces(text, size = PIECE) {
  const out = [];
  // A dot between digits is part of the sentence.
  const sentences = text.match(/(?:\d\.(?=\d)|[^.!?…])+[.!?…]*\s*/g) ?? [];
  for (const sentence of sentences) {
    for (const part of cut(sentence.trim(), size)) {
      if (out.length > 0 && out.at(-1).length + part.length + 1 <= size) out[out.length - 1] += ` ${part}`;
      else out.push(part);
    }
  }
  return out.filter(Boolean);
}

function cut(sentence, size) {
  const parts = [];
  let rest = sentence;
  while (rest.length > size) {
    const at = rest.lastIndexOf(' ', size);
    const end = at > 0 ? at : size;
    parts.push(rest.slice(0, end).trim());
    rest = rest.slice(end).trim();
  }
  parts.push(rest);
  return parts;
}

// The message box while dictating: what it held before, then what was heard.
export function dictated(before, phrases, partial) {
  const heard = [...phrases, partial].map((part) => part.trim()).filter(Boolean).join(' ');
  if (heard === '') return before;
  return before.trim() === '' ? heard : `${before.replace(/\s+$/, '')} ${heard}`;
}

// Whether words heard while an answer is read are only that answer coming back through
// the microphone: every word of them is in what is read.
export function isEcho(heard, spoken) {
  const words = (text) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  const said = new Set(words(spoken));
  return words(heard).every((word) => said.has(word));
}

// The company whose service a browser's listening and online voices use, by its user
// agent; null when it is not known.
export function makerOf(userAgent) {
  if (/Edg(?:e|A|iOS)?\//.test(userAgent)) return 'Microsoft';
  if (/OPR\//.test(userAgent)) return 'Opera';
  if (/Firefox\/|FxiOS/.test(userAgent)) return 'Mozilla';
  if (/Chrome\/|CriOS/.test(userAgent)) return 'Google';
  if (/Safari\//.test(userAgent)) return 'Apple';
  return null;
}

// What the voice settings say about listening: whether the microphone is offered, and
// where the sound of the person's voice goes, as far as the browser's maker documents it:
// said plainly for a maker whose browser sends it to its service, as a possibility for
// any other, since the page cannot see where a browser sends it.
export function listeningNote({ available, reason, maker }) {
  if (!available) return `The microphone is not offered: ${reason} Reading aloud still works.`;
  if (SERVER_MAKERS.has(maker)) return `This browser sends the sound of your voice to ${maker}'s speech service to recognise it, so listening needs the internet.`;
  const service = maker === null ? "its maker's speech service" : `${maker}'s speech service`;
  return `This browser may send the sound of your voice to ${service} to recognise it; the page cannot tell whether it listens on this device instead.`;
}

// A voice as the settings name it: on this device, or online, where the text it reads goes
// over the network to a speech service the browser does not name.
export function voiceNote(voice) {
  if (voice.service) return `${voice.name} (${voice.service})`;
  return voice.local ? `${voice.name} (this device)` : `${voice.name} (online: the text goes to a speech service)`;
}

// Why listening stopped, as the page says it; null for an end that is not a failure.
export function listeningError(code) {
  const reasons = {
    'not-allowed': 'The microphone is not allowed for this page.',
    'service-not-allowed': "The browser's speech service is not allowed.",
    'audio-capture': 'No microphone was found.',
    network: "The browser's speech service cannot be reached.",
    'language-not-supported': 'The browser cannot listen in this language.',
    'bad-grammar': 'The browser could not listen.',
  };
  if (code === null || code === 'no-speech' || code === 'aborted') return null;
  return reasons[code] ?? `Listening stopped (${code}).`;
}

// An answer read aloud, in pieces, one reading at a time: by its own language's voice from
// this device's, at the chosen speed. `options()` gives `{ rate, chosen, fallback }`.
export class Reader {
  constructor({ speaker, options }) {
    this.speaker = speaker;
    this.options = options;
    this.key = null;
    this.subject = null;
    this.spoken = '';
    this.piece = '';
    this.at = 0;
    this.handle = null;
    this.ticket = 0;
    this.handlers = [];
  }

  // `handler` learns the key of what is read whenever it or the piece read changes, or null.
  onChange(handler) {
    this.handlers.push(handler);
  }

  // Read the answer `text` under `key`; `onEnd(done, error)` follows when it was read to its
  // end (true) or stopped (false), with the browser's error code when speech failed. A piece
  // that fails ends the reading there. `from` is the piece to start at, as `at` told it of an
  // earlier reading of the same text, and `subject` says what is read, such as `{ note }`.
  read(text, { key = null, onEnd = () => {}, from = 0, subject = null } = {}) {
    this.stop();
    const { rate, chosen, fallback } = this.options();
    const { language, spoken } = readingOf(text, { fallback });
    const voice = chooseVoice(this.speaker.voices(), language, chosen);
    const ticket = ++this.ticket;
    this.key = key;
    this.subject = subject;
    this.spoken = spoken;
    this.onEnd = onEnd;
    const queue = this.speaker.pieces?.(spoken) ?? pieces(spoken);
    let at = Math.max(0, from) - 1;
    const next = () => {
      if (ticket !== this.ticket) return;
      const piece = queue[++at];
      if (piece === undefined) {
        this.finish(true);
        return;
      }
      const ended = (error) => (error ? this.finish(false, error) : next());
      this.piece = piece;
      this.at = at;
      this.tell();
      const following = queue[at + 1] ?? null;
      this.handle = this.speaker.utter(piece, { language: voice?.language ?? language, voice, rate, onEnd: ended, next: following });
    };
    next();
    return { spoken, language, voice };
  }

  get reading() {
    return this.key !== null || this.handle !== null;
  }

  stop() {
    if (!this.reading) return;
    const handle = this.handle;
    this.handle = null;
    handle?.stop();
    this.finish(false);
  }

  finish(done, error = null) {
    const onEnd = this.onEnd ?? (() => {});
    this.ticket += 1;
    this.handle = null;
    this.key = null;
    this.subject = null;
    this.spoken = '';
    this.piece = '';
    this.at = 0;
    this.onEnd = null;
    this.tell();
    onEnd(done, error);
  }

  tell() {
    for (const handler of this.handlers) handler(this.key);
  }
}
