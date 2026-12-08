// A session's wake, which its agent sets for minutes of each hour (`wake` in the session's
// info, `kernel.wakes.*`): a quiet mark in its row and a button in the header, with the
// minutes and the text in their tooltip, and a menu from the row's actions and the header
// that shows the text and turns the wake off (`kernel.wakes.off`, as the person). In the chat
// a wake is a quiet line (chat-elements.js `wakeLine`), never the person's words. The
// functions above `Wakes` hold its logic and know nothing of the page.

import { icon } from './icons.js';
import { Menu } from './menu.js';

const SHOWN_TEXT = 280;

// The minutes as people read them: `:00, :30`.
export function wakeMinutes(wake) {
  return wake.minutes.map((minute) => `:${String(minute).padStart(2, '0')}`).join(', ');
}

// What a session's wake shows, or null without one.
export function wakeOf(session) {
  const wake = session?.wake;
  if (!wake) return null;
  const minutes = wakeMinutes(wake);
  const when = `Wakes itself at ${minutes} of each hour`;
  return { minutes, when, text: wake.text, title: `${when}:\n${wake.text}` };
}

// The text a wake gave the agent, without the kernel's line above it that tells the agent
// whose wake it is.
export function wakeText(text) {
  return text.replace(/^\[[^\n]*\]\n/, '');
}

function shortened(text) {
  return text.length > SHOWN_TEXT ? `${text.slice(0, SHOWN_TEXT - 1)}…` : text;
}

export class Wakes {
  // `redraw` asks the part that shows the wake to draw it again; `describe` words an error.
  constructor({ kernel, redraw = () => {}, describe = (error) => error.message }) {
    this.kernel = kernel;
    this.redraw = redraw;
    this.describe = describe;
    this.menu = new Menu(document.body);
    this.errors = new Map();
  }

  // The row's quiet mark, among its facts: none without a wake.
  marks(session) {
    const shown = wakeOf(session);
    if (shown === null || session.state === 'ended') return [];
    const mark = element('span', 'wake-mark');
    mark.title = shown.title;
    mark.append(icon('alarm'), element('span', 'visually-hidden', 'Wakes at '), shown.minutes);
    return [mark];
  }

  // The row's action that opens the wake's menu: none without a wake.
  buttons(session, name) {
    if (wakeOf(session) === null || session.state === 'ended') return [];
    const button = element('button', 'icon wake-button');
    button.type = 'button';
    button.append(icon('alarm'));
    button.setAttribute('aria-label', `Wake of ${name}`);
    button.setAttribute('aria-haspopup', 'menu');
    button.setAttribute('aria-expanded', 'false');
    this.titled(button, session);
    button.addEventListener('click', () => this.open(button, session));
    return [button];
  }

  // The header's button: shown with the wake's minutes while the session has one.
  drawButton(button, session) {
    const shown = session?.state === 'ended' ? null : wakeOf(session);
    button.hidden = shown === null;
    if (shown === null) return;
    button.replaceChildren(icon('alarm'), element('span', 'wake-minutes', shown.minutes));
    button.setAttribute('aria-label', `Wake at ${shown.minutes}`);
    this.titled(button, session);
    button.onclick = () => this.open(button, session);
  }

  titled(button, session) {
    const error = this.errors.get(session.id);
    button.title = error ? `The wake was not turned off: ${error}` : wakeOf(session).title;
  }

  open(anchor, session) {
    const shown = wakeOf(session);
    this.menu.show({
      anchor,
      label: 'Wake',
      items: [
        { heading: shown.when },
        { text: shortened(shown.text) },
        { line: true },
        { label: 'Turn off wake', danger: true, action: () => this.off(session.id) },
      ],
    });
  }

  async off(id) {
    this.errors.delete(id);
    try {
      await this.kernel.call('kernel.wakes.off', { session: id });
    } catch (error) {
      this.errors.set(id, this.describe(error));
    }
    this.redraw();
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
