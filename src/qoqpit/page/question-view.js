// The card of the question a session's agent waits on: what it asks, for a permission what
// the agent wants to do, the agent's own choices as buttons, and a field for an answer in
// the person's words where the agent takes one. Below it, the quick answers to a simple
// question that ends the agent's last message. The logic is in question-model.js.

import { element } from './chat-elements.js';
import {
  ANSWER,
  QUICK_ANSWERS,
  WAITING_PLACEHOLDER,
  questionCard,
  quickAnswers,
  quickAnswersOn,
  refusalNote,
} from './question-model.js';

export class QuestionView {
  // `say` sends a quick answer to a session as an ordinary message of the person's;
  // `settings`, when given, is the store that says whether quick answers are offered.
  constructor({ kernel, settings = null, say }) {
    this.kernel = kernel;
    this.settings = settings;
    this.say = say;
    this.session = null;
    this.events = [];
    this.shown = null;
    this.sending = null;
    this.note = null;
    this.offered = '';
    this.card = element('section', 'question');
    this.card.hidden = true;
    this.card.setAttribute('role', 'group');
    this.card.addEventListener('keydown', (event) => this.key(event));
    this.quick = element('div', 'quick-answers');
    this.quick.hidden = true;
    this.quick.setAttribute('role', 'group');
    this.quick.setAttribute('aria-label', 'Quick answers');
    settings?.onChange((key) => (key === null || key === QUICK_ANSWERS) && this.offer());
  }

  // The message box's placeholder while a question waits, or null.
  get placeholder() {
    return this.shown === null ? null : WAITING_PLACEHOLDER;
  }

  // Whether the card says the answer sent from the chat while the agent has yet to move on.
  get answering() {
    return this.shown === null && this.sending !== null;
  }

  // Show what `session` waits on, with its conversation's `events` for the quick answers.
  show(session, events) {
    const other = session?.id !== this.session?.id;
    this.session = session;
    this.events = events;
    if (other) this.sending = this.note = null;
    const card = questionCard(session);
    if (other || card?.id !== this.shown?.id || card === null) this.draw(card);
    this.offer();
  }

  draw(card) {
    const waiting = this.session?.state === 'waiting';
    if (card === null ? !waiting : card.id !== this.sending?.question) this.sending = null;
    this.shown = card;
    const note = this.noteFor(card);
    this.card.hidden = card === null && note === null && this.sending === null;
    this.card.replaceChildren();
    this.card.removeAttribute('aria-labelledby');
    delete this.card.dataset.asks;
    if (card !== null) this.fill(card);
    else if (this.sending !== null) this.card.append(this.sendingLine());
    if (note !== null) {
      const line = element('p', 'question-note', note);
      line.setAttribute('role', 'status');
      this.card.append(line);
    }
  }

  fill(card) {
    this.card.dataset.asks = card.permission ? 'permission' : 'question';
    const title = element('p', 'question-title', card.title);
    title.id = `question-${card.id}`;
    this.card.setAttribute('aria-labelledby', title.id);
    this.card.append(element('p', 'question-kind', card.heading), title);
    for (const text of card.text) this.card.append(element('p', 'question-text', text));
    if (card.action) this.card.append(element('pre', 'question-action', card.action));
    const choices = element('div', 'question-choices');
    for (const choice of card.choices) choices.append(this.choice(card, choice));
    this.card.append(choices);
    if (card.typed) this.card.append(this.ownWords(card));
    if (this.sending !== null) this.card.append(this.sendingLine());
  }

  sendingLine() {
    const line = element('p', 'question-sending', this.sending.text);
    line.setAttribute('role', 'status');
    return line;
  }

  choice(card, choice) {
    const button = element('button', `question-choice${choice.primary ? ' primary' : ''}${choice.wider ? ' wider' : ''}`);
    button.type = 'button';
    button.disabled = this.sending !== null;
    button.dataset.index = String(choice.index);
    const label = element('span', 'question-label', choice.label);
    button.append(element('kbd', 'question-key', String(choice.index + 1)), label);
    if (choice.detail) button.append(element('span', 'question-detail', choice.detail));
    if (choice.wider) button.title = 'Allows more than what is asked now';
    button.addEventListener('click', () => this.answer(card, { choice: choice.index }, choice.label));
    return button;
  }

  ownWords(card) {
    const form = element('form', 'question-own');
    const field = element('input', 'question-field');
    field.type = 'text';
    field.placeholder = 'Or answer in your own words';
    field.setAttribute('aria-label', 'Answer in your own words');
    field.disabled = this.sending !== null;
    const send = element('button', 'small', 'Answer');
    send.type = 'submit';
    send.disabled = field.disabled;
    form.append(field, send);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const text = field.value.trim();
      if (text !== '') this.answer(card, { text }, text);
    });
    return form;
  }

  noteFor(card) {
    const { note } = this;
    if (note === null || note.session !== this.session?.id) return null;
    const id = card?.id ?? null;
    if (id === note.refused) return note.text;
    if (note.next === undefined) note.next = id;
    if (note.next === id) return note.text;
    this.note = null;
    return null;
  }

  async answer(card, choice, label) {
    const id = this.session?.id;
    if (id === undefined || this.sending !== null || card.id !== this.shown?.id) return;
    this.sending = { question: card.id, text: `Sending “${label}”…` };
    this.note = null;
    this.draw(card);
    try {
      await this.kernel.call(ANSWER, { id, question: card.id, ...choice });
      if (this.sending?.question === card.id) this.sending.text = `Answered “${label}” from the chat.`;
    } catch (error) {
      this.sending = null;
      this.note = { session: id, refused: card.id, text: refusalNote(error) };
    }
    if (this.session?.id === id) this.draw(questionCard(this.session));
  }

  // The choices are reached with Tab or the arrows and pressed with Enter, or with their
  // number; the message box keeps its text.
  key(event) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.target.tagName === 'INPUT') return;
    const buttons = [...this.card.querySelectorAll('.question-choice:not(:disabled)')];
    const number = /^(?:Digit|Numpad)([1-9])$/.exec(event.code);
    if (number !== null && buttons[Number(number[1]) - 1]) {
      event.preventDefault();
      buttons[Number(number[1]) - 1].click();
      return;
    }
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.code];
    const at = buttons.indexOf(document.activeElement);
    if (step === undefined || at === -1) return;
    event.preventDefault();
    buttons[(at + step + buttons.length) % buttons.length].focus();
  }

  // Offer the quick answers to the agent's last message, while no question card shows.
  offer() {
    const session = this.session;
    const open = session !== null && ['idle', 'waiting'].includes(session.state) && questionCard(session) === null;
    const answers = open && quickAnswersOn(this.settings) ? quickAnswers(this.events) : [];
    const offered = `${session?.id}\n${answers.join('\n')}`;
    if (offered === this.offered) return;
    this.offered = offered;
    this.quick.replaceChildren(...answers.map((text) => {
      const button = element('button', 'quick-answer small', text);
      button.type = 'button';
      button.addEventListener('click', () => {
        for (const each of this.quick.children) each.disabled = true;
        this.say(session.id, text);
      });
      return button;
    }));
    this.quick.hidden = answers.length === 0;
  }
}
