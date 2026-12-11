// What the chat draws for each block of its conversation (chat-model.js `blocks`): the
// person's and the agents' messages, the person's quotes as quotes (quotes.js), the files
// a message carried (attachments.js) and the pictures the tools gave the agent under its
// answer, and kernel notices and days as centred separators. A block drawn once is kept
// while its events stay the same.

import { lengthMark } from './answer-length.js';
import { sentFiles } from './attachments.js';
import { toolWords } from './call-words.js';
import { markRemote } from './chat-images.js';
import { clock, element, isQuiet, messageResult, noticeLine, quietLine, separator } from './chat-elements.js';
import { dayLabel, senderLabel } from './chat-model.js';
import { icon } from './icons.js';
import { answer, colourCode, pictureNames } from './markdown.js';
import { drawMessageText } from './quotes.js';

const QUEUED = 'Queued · sends when the agent is done';

export class ChatItems {
  // `nameOf` names a session by its id; `voice`, when given, decorates an answer's foot;
  // `removing` holds the waiting messages being removed, and `remove(session, event, button)`
  // removes one; `session()` is the session shown; `pictures` draws the pictures
  // (chat-images.js).
  constructor({ nameOf, voice, removing, remove, session, pictures = null }) {
    this.nameOf = nameOf;
    this.pictures = pictures;
    this.voice = voice;
    this.removing = removing;
    this.remove = remove;
    this.session = session;
    this.nodes = new Map();
    this.texts = new WeakMap();
  }

  // Forget what was drawn, for another conversation.
  reset() {
    this.nodes = new Map();
  }

  block(block) {
    const known = this.nodes.get(block.key);
    if (known && known.events.length === block.events.length && known.events.every((e, i) => e === block.events[i])) {
      return known.node;
    }
    let node;
    if (block.kind === 'notice') node = noticeLine(block.events[0]);
    else if (block.kind === 'day') node = separator('chat-day', dayLabel(block.events[0].at));
    else if (block.kind === 'steps') node = this.steps(block.events, known?.node.open === true);
    else node = this.message(block.events[0], block.kind === 'waiting', block.events.slice(1));
    // The chat keeps its place by the block at its top edge (chat-place.js); a day's
    // separator is drawn only once the day before it is read, so it is never that block.
    if (block.kind !== 'day') node.dataset.block = block.key;
    this.nodes.set(block.key, { events: block.events, node });
    return node;
  }

  // A message; an answer with the pictures the tool calls `looked` gave the agent, under the
  // path each looked at.
  message(event, waiting, looked = []) {
    if (isQuiet(event)) return quietLine(event, waiting);
    const { kind } = event.sender;
    // A summary sent back from the side chat stands with the person's words, under its label.
    const side = kind === 'session' && event.sender.sideChat === true;
    const node = element('article', `msg ${kind === 'kernel' ? 'agent' : side ? 'person from-side-chat' : kind}`);
    node.dataset.id = event.id;
    const from = senderLabel(event.sender, this.nameOf);
    if (from !== null && kind === 'session') node.append(element('div', 'msg-from', from));
    if (side) node.querySelector('.msg-from').prepend(icon('chat'));
    const body = element('div', 'msg-body');
    if (kind === 'agent') {
      body.classList.add('markdown');
      body.append(this.formatted(event));
    } else if (kind === 'person') {
      drawMessageText(body, event.text);
    } else {
      body.textContent = event.text;
    }
    node.append(body, ...this.messagePictures(event, kind, looked), ...sentFiles(event), ...messageResult(event));
    const queued = waiting && !event.result;
    const foot = element('div', queued ? 'msg-foot queued-tag' : 'msg-foot');
    const time = element('time', 'msg-time', clock(event.at));
    time.dateTime = event.at;
    const length = lengthMark(event);
    if (length !== null) foot.append(length);
    foot.append(time);
    if (queued) foot.append(icon('history'), element('span', 'msg-mark', event.uncertain ? 'Receipt uncertain' : QUEUED));
    if (kind === 'agent') this.voice?.decorate(foot, event);
    if (event.uncertain && !waiting) foot.append(element('span', 'msg-mark', 'May have been typed in the terminal'));
    if (event.notDeliveredReason) foot.append(element('span', 'msg-mark', 'Not delivered'));
    if ((queued || event.notDeliveredReason) && kind === 'person') foot.append(this.removeButton(event));
    node.append(foot);
    if (waiting && (event.uncertain || event.waitingReason)) {
      const warning = element('p', 'msg-check-draft', event.waitingReason ?? 'Check the terminal before removing this message. A draft left there can join the next message. This message may still appear in the conversation.');
      warning.id = `check-draft-${event.id}`;
      node.append(warning);
    }
    if (event.notDeliveredReason) node.append(element('p', 'msg-check-draft', event.notDeliveredReason));
    node.classList.toggle('waiting', waiting);
    return node;
  }

  // The tool calls between two messages, folded into one quiet line that names how many and
  // which tools; opened, each call in a few words (call-words.js), a failed one marked.
  steps(events, open) {
    const node = element('details', 'chat-steps');
    node.open = open;
    const tools = [...new Set(events.map((event) => toolWords(event).tool))];
    const count = events.length === 1 ? '1 step' : `${events.length} steps`;
    node.append(element('summary', 'chat-steps-summary', `${count} · ${tools.join(', ')}`));
    const list = element('ol', 'chat-steps-list');
    for (const event of events) {
      const { tool, words } = toolWords(event);
      const item = element('li', event.error ? 'chat-step failed' : 'chat-step');
      item.append(element('span', 'chat-step-tool', tool), element('span', 'chat-step-words', words));
      list.append(item);
    }
    node.append(list);
    return node;
  }

  removeButton(event) {
    const { id } = this.session();
    const button = element('button', 'msg-remove', 'Remove');
    button.type = 'button';
    button.setAttribute('aria-label', 'Remove waiting message');
    if (event.uncertain || event.waitingReason) button.setAttribute('aria-describedby', `check-draft-${event.id}`);
    button.disabled = this.removing.has(event.id);
    button.addEventListener('click', () => this.remove(id, event.id, button));
    return button;
  }

  formatted(event) {
    let html = this.texts.get(event);
    if (html === undefined) {
      html = markRemote(answer(event.text));
      this.texts.set(event, html);
    }
    return colourCode(html.cloneNode(true));
  }

  // The pictures under a message: those it holds, those its tools gave the agent, and those
  // an answer names.
  messagePictures(event, kind, looked) {
    if (this.pictures === null) return [];
    const held = this.pictures.ofEvent(event);
    const seen = looked.flatMap((step) => step.images.map((image, index) => ({ event: step, index, image, caption: toolWords(step).words })));
    const tools = seen.length > 0 ? this.pictures.looked(seen) : null;
    const named = kind === 'agent' ? this.pictures.named(pictureNames(event.text)) : null;
    return [held, tools, named].filter((node) => node !== null);
  }
}
