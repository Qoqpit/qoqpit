// Help on the spoken commands of the voice conversation (voice-commands.js), shown where they
// are used: Commands in the menu of the conversation's figure (voice-orb.js) opens a dialog
// with each command, what it does and its words in Polish and English, a list a screen reader
// reads with each word in its language. Settings → Voice holds only choices.

import { addCloseButton } from './dialogs.js';
import { COMMANDS } from './voice-commands.js';

const LEAD = 'Say a command on its own, in Polish or English, in Auto or in your turn in Manual. Inside a longer sentence it is sent as words. A command is never sent to the agent.';

export class VoiceHelp {
  constructor(root = document.body) {
    this.dialog = element('dialog', 'dialog voice-help');
    this.dialog.id = 'voice-commands';
    this.dialog.setAttribute('aria-labelledby', 'voice-commands-title');
    this.dialog.setAttribute('aria-describedby', 'voice-commands-lead');
    const form = element('form');
    form.method = 'dialog';
    const title = element('h2', '', 'Spoken commands');
    title.id = 'voice-commands-title';
    const lead = element('p', 'lead', LEAD);
    lead.id = 'voice-commands-lead';
    const list = element('ul', 'voice-commands');
    list.setAttribute('aria-label', 'Commands');
    list.append(...COMMANDS.map((command) => item(command)));
    const close = element('button', 'cancel', 'Close');
    close.type = 'submit';
    const actions = element('div', 'actions');
    actions.append(close);
    form.append(title, lead, list, actions);
    this.dialog.append(form);
    root.append(this.dialog);
    addCloseButton(this.dialog);
  }

  get open() {
    return this.dialog.open;
  }

  show() {
    if (!this.dialog.open) this.dialog.showModal();
  }
}

// A command: its name, what it does and its words, each in its own pill and language.
function item(command) {
  const node = element('li', 'voice-command');
  const words = element('p', 'voice-words');
  for (const [lang, said] of [['pl', command.words.pl], ['en', command.words.en]]) {
    for (const text of said) {
      const word = element('span', 'voice-word', lang === 'pl' ? `„${text}”` : `“${text}”`);
      word.lang = lang;
      words.append(word);
    }
  }
  node.append(element('strong', 'voice-command-label', command.label), element('p', 'voice-command-about', command.description), words);
  return node;
}

function element(tag, className = '', text = undefined) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
