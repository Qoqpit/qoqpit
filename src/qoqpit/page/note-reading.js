// Read aloud in a note's bar (note-toolbar.js), beside the chat (note-bar.js) and on the
// note's own page (note-page.js): the whole note, its title and then its content as it stands
// now, read by the page's speech (voice-view.js) through the one Reader that reads a selected
// passage (selection-reading.js) and an answer, with the voice, speed and skipping rules of
// its settings. While it is read the button is pressed, with a stop icon and a tooltip that
// says so; a second press or Esc stops it, as any key stops a reading. Reading a passage or an
// answer, or a voice conversation that starts, takes the Reader from it, and reading the note
// leaves a voice conversation. The button is shown only where the browser can speak, and a
// failure to speak is said once in the bar's line for errors. While the note is read, by its
// button or as a voice conversation's speech (`talkNotes`), a strip under the bar says so
// with Stop, and the part read is highlighted in the note (note-follow.js).

import { icon } from './icons.js';
import { NoteFollow } from './note-follow.js';
import { heldBy, openNote, readOpen } from './note-model.js';
import { element, toolButton } from './note-toolbar.js';
import { nodeSource } from './selection-reading.js';
import { canSpeak } from './voice-model.js';

// What draws no words, or none a person reads: pictures, diagrams and a page's own parts.
const WORDLESS = 'script, style, template, noscript, svg, math, iframe, object, video, audio, canvas, select, input, textarea';
const SENTENCES = 'dt, dd, figcaption, summary, caption';
const PRESSING = ['Enter', ' '];
const SAID = 5000;

function escaped(text) {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function plain(text) {
  return text.replace(/\s+/g, ' ').trim().replace(/[.!?…:;]+$/, '').toLowerCase();
}

// The Markdown speech reads for a whole note (voice-model.js): its title as a heading, unless
// its first heading has the same words, then its content as a selected passage is read, with
// the cells of a table's row parted by commas and a term, its description and a caption each
// a sentence. Read from the note's own HTML, never its frame, which also draws the words its
// last change removed.
export function noteSource({ title = '', content = '' }) {
  const body = new DOMParser().parseFromString(content, 'text/html').body;
  for (const node of body.querySelectorAll(WORDLESS)) node.remove();
  // Why: a passage of the chat leaves out the page's times; a note's are its own words.
  for (const node of body.querySelectorAll('time')) node.replaceWith(node.textContent);
  for (const cell of body.querySelectorAll('td, th')) if (cell.nextElementSibling?.matches('td, th')) cell.append(', ');
  for (const node of body.querySelectorAll(SENTENCES)) node.append('. ');
  const first = body.querySelector('h1, h2, h3, h4, h5, h6');
  const text = nodeSource(body);
  if (!plain(title) || (first && plain(first.textContent) === plain(title))) return text;
  return `# ${escaped(title.trim())}\n\n${text}`.trim();
}

// The notes a voice conversation may read (voice-talk.js), from the notes' view `view`
// (notes.js): those a session holds, the one open beside its chat, and a note as speech
// reads it.
export function talkNotes(view) {
  const held = (session) => heldBy(view.notes, { id: session });
  return {
    held: (session) => held(session).map(({ id, title }) => ({ id, title })),
    open: (session) => openNote(held(session), readOpen(view.storage)[session])?.id ?? null,
    read: async (id) => {
      const note = await view.kernel.call('kernel.notes.get', { id });
      return { id, title: note.title, text: noteSource(note) };
    },
  };
}

export class NoteReading {
  // `voice` is the page's speech (voice-view.js), `note()` the note the bar shows with its
  // content, or null while it is read, `line` the bar's line for errors and `frame()` the
  // frame the note is drawn in.
  constructor({ voice, note, line, frame = () => null }) {
    Object.assign(this, { voice, note, line });
    this.id = null;
    this.timer = 0;
    this.keyed = false;
    this.follow = new NoteFollow({ reader: voice.reader, frame, reading: () => this.aloud() });
    this.strip = element('div', 'note-reading');
    this.strip.setAttribute('role', 'status');
    this.strip.hidden = true;
    const stop = element('button', 'small ghost note-reading-stop');
    stop.type = 'button';
    stop.title = 'Stop reading (Esc)';
    stop.setAttribute('aria-label', 'Stop reading the note');
    stop.append(icon('stop'), element('span', '', 'Stop'));
    stop.addEventListener('click', () => this.voice.reader.stop());
    const words = element('span', 'note-reading-text');
    words.append(element('strong', '', 'Reading the note aloud'), ' · skips code and pictures');
    this.strip.append(icon('speak'), words, stop);
    this.button = toolButton('speak', 'Read aloud', () => this.toggle());
    this.button.classList.add('note-read');
    // Why: the page's speech stops reading at any key, the Enter or Space that presses this
    // button too, so whether it read is kept here before the speech hears the key.
    addEventListener('keydown', (event) => {
      if (event.target === this.button && PRESSING.includes(event.key)) this.keyed = this.reading;
    }, true);
    this.button.addEventListener('blur', () => { this.keyed = false; });
    voice.reader.onChange(() => this.draw());
    voice.store.onChange(() => this.draw());
    voice.speaker.onVoices?.(() => this.draw());
    this.draw();
  }

  // The bar shows the note `id`, or none.
  show(id) {
    this.id = id;
    this.draw();
  }

  get key() {
    return this.id === null ? null : `note:${this.id}`;
  }

  get reading() {
    return this.key !== null && this.voice.reader.key === this.key;
  }

  // Whether the note is read now, by its button or by a voice conversation.
  aloud() {
    return this.reading || (this.id !== null && this.voice.reader.subject?.note === this.id);
  }

  // Whether the browser can speak now: speech on and at least one voice of its own.
  speaks() {
    return this.voice.offers().read && canSpeak(this.voice.speaker);
  }

  toggle() {
    const keyed = this.keyed;
    this.keyed = false;
    if (this.reading || keyed) this.voice.reader.stop();
    else this.read();
  }

  read() {
    const note = this.note();
    if (note === null || note.id !== this.id) return;
    if (!this.speaks()) {
      this.say('This browser has no voice to read it aloud');
      return;
    }
    if (this.voice.talk.on) this.voice.talk.leave();
    const failed = (_done, error) => error && this.say(`The browser could not read the note aloud (${error})`);
    this.voice.reader.read(noteSource(note), { key: this.key, onEnd: failed });
  }

  // Say in the bar's line why nothing is read, for a while.
  say(text) {
    clearTimeout(this.timer);
    this.line.textContent = text;
    this.line.hidden = false;
    this.timer = setTimeout(() => {
      if (this.line.textContent !== text) return;
      this.line.textContent = '';
      this.line.hidden = true;
    }, SAID);
  }

  draw() {
    const reading = this.reading;
    this.strip.hidden = !this.aloud();
    this.follow.draw();
    this.button.hidden = !this.speaks();
    this.button.setAttribute('aria-pressed', String(reading));
    this.button.replaceChildren(icon(reading ? 'stop' : 'speak'));
    this.button.title = reading ? 'Stop reading the note (Esc)' : 'Read the note aloud';
  }
}
