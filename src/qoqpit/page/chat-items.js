// What the chat draws for each block of its conversation (chat-model.js `blocks`): the
// person's and the agents' messages, the person's quotes as quotes (quotes.js) and the files
// a message carried (attachments.js), a run of tool calls as one quiet line with its latest
// call and how many came before it, opening to all its steps (chat-steps.js), each opening
// to its input and result in their languages' colours, and kernel notices and days as
// centred separators. A block drawn once is kept while its events stay the same, and a run
// or a step opened stays open while the conversation changes around it.

import { lengthMark } from './answer-length.js';
import { sentFiles } from './attachments.js';
import { lookedLine, markRemote } from './chat-images.js';
import { clock, element, isQuiet, messageResult, noticeLine, quietLine, separator, toolDetail } from './chat-elements.js';
import { dayLabel, senderLabel } from './chat-model.js';
import { stepLanguages, stepLine } from './chat-steps.js';
import { colourText } from './code-colours.js';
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
    this.open = new Set();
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
    else if (block.kind === 'message') node = this.message(block.events[0], false);
    else node = this.steps(block.events);
    // The chat keeps its place by the block at its top edge (chat-place.js); a day's
    // separator is drawn only once the day before it is read, so it is never that block.
    if (block.kind !== 'day') node.dataset.block = block.key;
    this.nodes.set(block.key, { events: block.events, node });
    return node;
  }

  message(event, waiting) {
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
    node.append(body, ...this.messagePictures(event, kind), ...sentFiles(event), ...messageResult(event));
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

  // The pictures under a message: those it holds, and those an answer names.
  messagePictures(event, kind) {
    if (this.pictures === null) return [];
    const held = this.pictures.ofEvent(event);
    const named = kind === 'agent' ? this.pictures.named(pictureNames(event.text)) : null;
    return [held, named].filter((node) => node !== null);
  }

  // A run of tool calls: one line with its latest call and a count of the earlier ones,
  // opening to every step, one under another with no gap; a run of one is that step. The
  // pictures the tools gave the agent are folded in one line under it.
  steps(events) {
    const run = element('div', 'tools');
    run.append(events.length === 1 ? this.step(events[0]) : this.latest(events));
    const seen = events.flatMap((event) => (event.images ?? []).map((image, index) => ({ event, index, image, caption: stepLine(event).target })));
    if (seen.length > 0 && this.pictures !== null) run.append(this.looked(events[0].id, seen));
    return run;
  }

  latest(events) {
    const node = this.foldable('tool-run', `run:${events[0].id}`, () => events.map((event) => this.step(event)));
    this.stepSummary(node, events.at(-1)).before(element('span', 'tool-more', `+${events.length - 1}`));
    node.summary.prepend(element('span', 'tool-all', `${events.length} steps`));
    return node.root;
  }

  looked(key, seen) {
    const node = this.foldable('tool looked', `looked:${key}`, () => [this.pictures.looked(seen)]);
    const chevron = element('span', 'chev');
    chevron.append(icon('chev-right'));
    node.summary.append(icon('image'), element('span', 'tool-name', lookedLine(seen.length)), chevron);
    return node.root;
  }

  step(event) {
    const node = this.foldable('tool', event.id, () => {
      const [input, result] = toolDetail(event);
      const languages = stepLanguages(event);
      colourText(input, languages.input);
      if (result !== undefined) colourText(result, languages.result);
      return result === undefined ? [input] : [input, result];
    });
    this.stepSummary(node, event);
    return node.root;
  }

  stepSummary(node, event) {
    const line = stepLine(event);
    node.dataset.outcome = line.outcome;
    node.summary.title = line.title;
    const chevron = element('span', 'chev');
    chevron.append(icon('chev-right'));
    const end = element('span', 'tool-outcome', line.end);
    node.summary.append(icon(line.icon), element('span', 'tool-name', line.verb), element('span', 'tool-hint', line.target), end, chevron);
    return end;
  }

  // A line opened on demand; what it holds is drawn when it is first opened, and stays
  // open while the conversation changes around it.
  foldable(className, key, content) {
    const root = element('details', className);
    const summary = element('summary', 'fold-line');
    const inside = element('div', 'fold-content');
    root.append(summary, inside);
    const fill = () => inside.childElementCount === 0 && inside.append(...content());
    root.addEventListener('toggle', () => {
      if (root.open) {
        this.open.add(key);
        fill();
      } else {
        this.open.delete(key);
      }
    });
    if (this.open.has(key)) {
      root.open = true;
      fill();
    }
    return { root, summary, dataset: root.dataset };
  }
}
