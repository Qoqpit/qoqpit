// The copy buttons of the chat: one on every message, the person's and the agent's, that
// copies the whole message as it was written, Markdown and all, and Copy in the head of
// every block of code (markdown.js draws the head), that copies its code exactly. A
// message's button sits in its foot, before the time of the person's message and after
// the time of any other, and shows on hover and on keyboard focus, and always on a touch
// screen; a code's Copy is always there. Each says in place, briefly, that the text was
// copied, or that the browser refused, and a screen reader hears the same; nothing is said
// as copied that was not. The copy itself is the one of the bar for selected text
// (chat-selection.js), so it works over plain HTTP too. The functions above `ChatCopy`
// know nothing of the page. A button takes no room the message did not keep for it when
// it was drawn, so the chat's height stays as it was.

import { element } from './chat-elements.js';
import { canCopy, copyText } from './chat-selection.js';
import { icon } from './icons.js';

export const COPIED = 'Copied';
export const REFUSED = 'The browser refused to copy';
const SAID = 1500;
const SAID_REFUSED = 5000;

// The code of a block as it stood between its fences: the text of the block, without the
// newline the formatting adds at the end of its last line. Spaces and blank lines stay.
export function codeText(pre) {
  return pre.textContent.replace(/\n$/, '');
}

// The words of a message as they were written, Markdown for an agent's answer: those of
// the event `id` of `conversation`, among its waiting messages when `waiting`. Null when
// the conversation holds no such message.
export function messageSource(conversation, id, waiting = false) {
  if (waiting) return conversation.waiting.find((event) => event.id === id)?.text ?? null;
  const at = conversation.ids.get(id);
  return at === undefined ? null : conversation.events[at]?.text ?? null;
}

// What a copy button says, in place and to a screen reader, once the browser answered.
export function copySaid(made, what) {
  return made ? { shown: COPIED, heard: `${what} copied`, refused: false } : { shown: REFUSED, heard: REFUSED, refused: true };
}

export class ChatCopy {
  // `chat` is the chat's view (chat.js): its conversation, and the lists its messages are
  // drawn in. `clipboard` and `doc` are the browser's, unless a test gives others.
  constructor({ chat, clipboard = navigator.clipboard, doc = document }) {
    this.chat = chat;
    this.browser = { clipboard, doc };
    this.announce = element('span', 'chat-announce');
    this.announce.setAttribute('role', 'status');
    chat.view.append(this.announce);
    // A message is drawn whole before it is put in its list, and drawn anew when it changes.
    const observer = new MutationObserver((changes) => {
      for (const change of changes) for (const node of change.addedNodes) this.decorate(node);
    });
    for (const list of [chat.items, chat.queue]) {
      observer.observe(list, { childList: true });
      for (const node of list.children) this.decorate(node);
    }
  }

  decorate(node) {
    if (!(node instanceof Element) || !node.matches('.msg') || node.dataset.copy !== undefined) return;
    node.dataset.copy = '';
    if (!canCopy(this.browser)) return;
    const body = node.querySelector(':scope > .msg-body');
    const time = node.querySelector(':scope > .msg-foot > .msg-time');
    const id = node.dataset.id;
    const waiting = node.classList.contains('waiting');
    if (body === null || time === null || !messageSource(this.chat.conversation, id, waiting)) return;
    const answer = body.classList.contains('markdown');
    const what = answer ? 'Answer' : 'Message';
    const hint = answer ? 'Copy the whole answer, as Markdown' : 'Copy the whole message';
    const copy = this.button('copy-message foot-btn', `Copy the ${what.toLowerCase()}`, hint, what,
      () => messageSource(this.chat.conversation, id, waiting));
    if (node.classList.contains('person')) time.before(copy);
    else time.after(copy);
    for (const head of body.querySelectorAll('.code-block > .code-head')) {
      const pre = head.nextElementSibling;
      head.append(this.button('copy-code', 'Copy the code', 'Copy the code', 'Code', () => codeText(pre), 'Copy'));
    }
  }

  // A button that copies what `text` gives when it is pressed, and says how it went; at
  // rest it shows its icon and the words `shown`.
  button(className, label, hint, what, text, shown = '') {
    const button = element('button', `copy-button ${className}`);
    button.type = 'button';
    button.title = hint;
    button.setAttribute('aria-label', label);
    button.rest = shown;
    button.append(icon('copy'), element('span', 'copy-said', shown));
    button.addEventListener('click', () => {
      const source = text();
      const made = source === null ? false : copyText(source, this.browser);
      if (typeof made === 'boolean') this.say(button, copySaid(made, what));
      else made.then((done) => this.say(button, copySaid(done, what)));
    });
    return button;
  }

  // Say how a copy went on its button for a while, and to a screen reader.
  say(button, { shown, heard, refused }) {
    clearTimeout(button.saying);
    button.dataset.said = refused ? 'refused' : 'copied';
    button.replaceChildren(icon(refused ? 'close' : 'check'), element('span', 'copy-said', shown));
    this.announce.textContent = '';
    // Emptied first, so that the same words said twice are heard twice.
    setTimeout(() => { this.announce.textContent = heard; }, 50);
    button.saying = setTimeout(() => {
      delete button.dataset.said;
      button.replaceChildren(icon('copy'), element('span', 'copy-said', button.rest));
    }, refused ? SAID_REFUSED : SAID);
  }
}
