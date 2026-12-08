// The Set-up page of the settings: one line per thing Qoqpit needs or can use. The kernel
// gives those of the harnesses, the places, the copy of the data outside this computer and
// what each plugin asks for (`kernel.setup.list`), each read from its part; the voice on
// this device is the page's, since only the browser knows whether it has speech and a voice
// to read with, and it is drawn again when the browser's voices arrive. Each line
// says in words whether it is ready, missing or broken, why and what to do, with a button
// where Qoqpit can lead to it. The page reads them again each time it is shown and on
// Check again; reading changes nothing. A broken voice also shows in the warning sign by
// Settings (`voiceProblems`). The functions above `SetupPage` hold its logic.

import { icon } from './icons.js';
import { canReadAloud } from './voice-model.js';

export const SETUP_PAGE = 'setup';
const GROUPS = [
  ['harness', 'Harnesses'],
  ['place', 'Places'],
  ['copy', 'Data'],
  ['voice', 'Voice'],
  ['plugin', 'Plugins'],
];
const STATES = {
  ready: { word: 'Ready', mark: 'check' },
  missing: { word: 'Missing', mark: 'ring' },
  broken: { word: 'Broken', mark: 'warning' },
  unknown: { word: 'Not known', mark: 'question' },
};
const SPEECH = 'Use a browser with built-in speech, such as Chrome, Edge or Safari.';
const NO_VOICE = 'Add a speech voice in the settings of this computer, or use a browser that has one, such as Chrome, Edge or Safari; the line updates when voices arrive.';

// The voice's line on this device, from whether the voice is on, whether this browser
// listens, whether it has speech (`speech`) and a voice to read aloud with (`reads`), and
// whether the page is in a secure context.
export function voiceLine({ on, listens, reads, speech = reads, secure }) {
  const line = { id: 'voice', title: 'Voice on this device', group: 'voice', owner: 'kernel', todo: null, button: null };
  if (!on) {
    return {
      ...line,
      state: 'missing',
      reason: 'The voice is off.',
      todo: 'Turn it on to dictate, hear answers read aloud and talk to a session.',
      button: { label: 'Open Voice', page: 'voice' },
    };
  }
  if (secure === false) {
    return {
      ...line,
      state: 'broken',
      reason: 'The page is not served over HTTPS, so the browser does not let it listen.',
      todo: 'Open Qoqpit at an HTTPS address, or at 127.0.0.1 on its own computer.',
    };
  }
  const missing = (reason, todo = SPEECH) => ({ ...line, state: 'missing', reason, todo });
  if (speech && !reads) {
    const heard = listens ? 'This browser listens, but it offers' : 'This browser has no built-in listening and offers';
    return missing(`${heard} no voice to read aloud with.`, NO_VOICE);
  }
  if (!listens && !reads) return missing('This browser has no built-in speech.');
  if (!listens) return missing('This browser reads aloud but has no built-in listening.');
  if (!reads) return missing('This browser listens but cannot read aloud.');
  return { ...line, state: 'ready', reason: 'This browser listens and reads aloud.' };
}

// The lines in their groups, in the order of GROUPS; a group with no line is left out.
export function grouped(lines) {
  return GROUPS.map(([group, title]) => ({ group, title, lines: lines.filter((line) => line.group === group) }))
    .filter((each) => each.lines.length > 0);
}

// What the summary above the lines says, and how it is marked.
export function summary(lines) {
  const count = (state) => lines.filter((line) => line.state === state).length;
  const [broken, missing, ready] = [count('broken'), count('missing'), count('ready')];
  const parts = [broken && `${broken} broken`, missing && `${missing} missing`].filter(Boolean);
  return {
    head: parts.length > 0 ? parts.join(' · ') : 'Nothing broken or missing',
    detail: `${ready} of ${lines.length} ready`,
    state: broken > 0 ? 'broken' : missing > 0 ? 'missing' : 'ready',
  };
}

// A broken voice as the warning sign by Settings lists it.
export function voiceProblems(line) {
  if (line.state !== 'broken') return [];
  return [{ source: 'setup', id: line.id, title: line.title, reason: line.reason, page: SETUP_PAGE }];
}

export class SetupPage {
  // `voice()` says whether the voice is on; `settings` opens the page a line leads to.
  constructor({ kernel, settings, voice, listener, speaker, scope = window }) {
    Object.assign(this, { kernel, settings, voice, listener, speaker, scope });
    this.reading = null;
    this.lines = null;
    // A browser may offer its voices only after the page has loaded.
    speaker.onVoices?.(() => {
      if (this.lines !== null && this.list?.isConnected && !this.again.disabled) this.draw([...this.lines, this.voiceLine()]);
    });
  }

  page() {
    return { id: SETUP_PAGE, label: 'Set-up', icon: 'checklist', render: (body) => this.render(body) };
  }

  voiceLine() {
    return voiceLine({
      on: this.voice(),
      listens: this.listener.available,
      speech: this.speaker.available,
      reads: canReadAloud(this.speaker),
      secure: this.scope.isSecureContext,
    });
  }

  render(body) {
    const intro = element('p', 'setup-intro', 'Qoqpit checks each line itself, without calling a model, waking a machine or signing in.');
    this.head = element('div', 'set-card setup-summary');
    this.status = element('div', 'set-text');
    this.status.setAttribute('role', 'status');
    this.again = element('button', 'small ghost setup-again', 'Check again');
    this.again.type = 'button';
    this.again.prepend(icon('refresh'));
    this.again.addEventListener('click', () => this.read());
    const row = element('div', 'set-row');
    row.append(this.status, this.again);
    this.head.append(row);
    this.list = element('div', 'setup-groups');
    body.append(intro, this.head, this.list);
    this.read();
  }

  async read() {
    const list = this.list;
    const reading = Symbol('reading');
    this.reading = reading;
    this.again.disabled = true;
    this.status.replaceChildren(element('span', 'set-label', 'Checking…'));
    let lines;
    try {
      ({ lines } = await this.kernel.call('kernel.setup.list'));
    } catch (error) {
      if (this.reading !== reading || !list.isConnected) return;
      this.again.disabled = false;
      this.status.replaceChildren(element('span', 'set-label', 'The checklist cannot be read'), element('p', '', error.reason ?? error.message));
      return;
    }
    if (this.reading !== reading || !list.isConnected) return;
    this.again.disabled = false;
    this.lines = lines;
    this.draw([...lines, this.voiceLine()]);
  }

  draw(lines) {
    const told = summary(lines);
    this.head.dataset.state = told.state;
    this.status.replaceChildren(element('span', 'set-label', told.head), element('p', '', told.detail));
    this.list.replaceChildren(...grouped(lines).map(({ group, title, lines: shown }) => {
      const section = element('section', 'setup-group');
      section.dataset.group = group;
      const heading = element('h4', 'setup-group-title', title);
      const card = element('div', 'set-card');
      card.append(...shown.map((line) => this.line(line)));
      section.append(heading, card);
      return section;
    }));
  }

  line({ id, title, state, reason, todo, button }) {
    const row = element('div', 'set-row setup-line');
    row.dataset.id = id;
    row.dataset.state = state;
    const shown = STATES[state] ?? STATES.unknown;
    const mark = element('span', 'setup-mark');
    mark.append(icon(shown.mark));
    const text = element('div', 'set-text');
    const head = element('div', 'setup-head');
    head.append(element('span', 'set-label', title), element('span', 'setup-state', shown.word));
    text.append(head, element('p', 'setup-reason', reason));
    if (todo) text.append(element('p', 'setup-todo', todo));
    const content = element('div', 'setup-body');
    content.append(text);
    const action = this.action(button, title);
    if (action !== null) {
      const control = element('div', 'set-ctl setup-ctl');
      control.append(action);
      content.append(control);
    }
    row.append(mark, content);
    return row;
  }

  // The line's button: a Settings page, when there is one, or an address in a new tab.
  action(button, title) {
    if (!button || (button.page && !this.settings.has(button.page))) return null;
    if (!button.page && !button.url) return null;
    const control = element('button', 'small ghost', button.label);
    control.type = 'button';
    control.setAttribute('aria-label', `${button.label}: ${title}`);
    if (button.page) control.addEventListener('click', () => this.settings.open(button.page));
    else control.addEventListener('click', () => this.scope.open(button.url, '_blank', 'noopener,noreferrer'));
    return control;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
