// Talk about it, the action of the bar for text selected in the chat (chat-selection.js) or
// in a note shown with a session (note-selection.js), the Ona cockpit's, registered in
// selection-actions.js: the session's voice conversation (voice-view.js) starts as kept for
// the session (voice-start.js) when it is not on and listens at once, and the selected passage stands at the top of
// the message field as the quote the next utterance carries. What the person says then goes
// with it as one message, the quote before their words in the form of quote-draft.js, and
// the answer is read aloud as in any voice turn. The quote is used once: it goes with the
// turn, with its remove button, with a Manual turn that ends with nothing heard and with the
// conversation, so that silence or ended listening sends nothing. While it waits, the
// passage stays highlighted (`CSS.highlights`, `qoqpit-talk-about`). The bar and the
// selection stay until the browser has opened the microphone; when the browser refuses it,
// the bar says so in place and the figure says why, with Try again. The action is offered only
// where the browser can listen.

import { element } from './chat-elements.js';
import { icon } from './icons.js';

export const HIGHLIGHT = 'qoqpit-talk-about';
const REFUSALS = ['not-allowed', 'service-not-allowed'];

// What is said when listening for a passage ended with the error `code`, which the
// conversation words as `error`: a few words in the bar, and the whole at the conversation.
export function refusalWords(code, error) {
  if (REFUSALS.includes(code)) {
    return {
      bar: 'The browser refused the microphone',
      note: 'The browser refused the microphone. Allow it for this site in the browser, then try again.'
        + ' Nothing was sent.',
    };
  }
  const said = error ?? 'Listening stopped.';
  return { bar: said.replace(/\.$/, ''), note: `${said} Nothing was sent.` };
}

export class SelectionTalk {
  // `chat` is the chat's view (chat.js) and `voice` the page's voice (voice-view.js).
  constructor({ chat, voice, highlights = globalThis.CSS?.highlights, Highlight = globalThis.Highlight }) {
    Object.assign(this, { chat, voice, highlights, Highlight });
    this.range = null;
    this.marked = null;
    this.drawn = null;
    this.node = element('div', 'talk-quote');
    this.node.hidden = true;
    this.node.setAttribute('role', 'group');
    this.node.setAttribute('aria-label', 'Quote for your next utterance');
    const words = element('div', 'talk-quote-words');
    this.from = element('span', 'talk-quote-label');
    this.text = element('span', 'talk-quote-text');
    words.append(this.from, this.text);
    const remove = element('button', 'icon compose-quote-remove');
    remove.type = 'button';
    remove.title = 'Remove the quote; your next utterance goes without it';
    remove.setAttribute('aria-label', 'Remove the quote');
    remove.append(icon('close'));
    remove.addEventListener('click', () => voice.talk.dropQuote());
    const line = element('div', 'talk-quote-line');
    line.append(words, remove);
    this.node.append(line);
    chat.compose.prepend(this.node);
    voice.watchTalk(() => this.draw());
  }

  // The bar's Talk about it, registered as `talk-about`.
  action() {
    return {
      label: 'Talk about it',
      icon: 'mic',
      hint: 'Talk about it: what you say next goes with it as a quote',
      available: (selection, session) => this.listens(selection, session),
      run: (selection) => this.talkAbout(selection),
    };
  }

  // Whether the conversation can listen about `selection` now: the browser can listen, the
  // voice is on, and the passage is the shown session's.
  listens(selection, session) {
    return selection !== null && session !== null && selection.session === session.id
      && this.voice.offers().listen && this.voice.canTalk();
  }

  // Talk about the passage; the answer comes once the browser has opened the microphone,
  // with nothing to say, or has refused it, with the refusal to say in the bar.
  talkAbout(passage) {
    passage.reveal?.();
    if (!this.voice.talkAbout(passage.quote ?? passage.text, passage.from ?? null)) {
      return { said: 'Listening is not possible now', refused: true };
    }
    this.range = passage.range;
    this.draw();
    return new Promise((resolve) => {
      const check = (talk) => {
        if (talk.on && talk.quote !== null && !talk.microphone) return;
        stop();
        // Listening: the passage stays marked by its highlight, as the selection goes.
        if (talk.on) document.getSelection()?.removeAllRanges();
        if (talk.on || talk.failure === null) {
          resolve(undefined);
          return;
        }
        const words = refusalWords(talk.failure, talk.error);
        this.voice.say(words.note, () => this.talkAbout(passage));
        resolve({ said: words.bar, refused: true });
      };
      const stop = this.voice.watchTalk(check);
      check(this.voice.talk);
    });
  }

  // The quote waiting for the next utterance, with its passage highlighted, or none.
  draw() {
    const { talk } = this.voice;
    const quote = talk.on && talk.session?.id === this.chat.session?.id ? talk.quote : null;
    if (quote === null) this.range = null;
    if (this.range !== this.marked && this.highlights !== undefined && this.Highlight !== undefined) {
      if (this.range === null) this.highlights.delete(HIGHLIGHT);
      else this.highlights.set(HIGHLIGHT, new this.Highlight(this.range));
    }
    this.marked = this.range;
    if (quote === this.drawn) return;
    this.drawn = quote;
    this.node.hidden = quote === null;
    this.from.textContent = quote?.source
      ? `Quote from ${quote.source} for your next utterance`
      : 'Quote for your next utterance';
    this.text.textContent = quote?.text ?? '';
    this.text.title = quote?.text ?? '';
    // A quote shown or gone keeps the chat at its newest message while it follows it.
    this.chat.restore();
  }
}
