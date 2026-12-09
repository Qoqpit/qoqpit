// A file pasted or dropped onto a session's agent terminal (terminal-tabs.js): sent to the
// session's computer as one attached to a message is (attachment-draft.js), then its path
// typed where the terminal's cursor is, pasted as a person's paste is, followed by a space;
// the toast says what happened, or why the file was not sent. A plain terminal's tab, and a
// paste of text, are left as they are.

import { DEFAULT_LIMITS, LIMITS, refusal, upload } from './attachment-draft.js';
import { filesOf } from './attachments.js';
import { showToast } from './toast.js';

// A path as one word for the terminal's program: as it is, or in single quotes.
export function typedPath(path) {
  return /^[A-Za-z0-9_./~+@%=:,-]+$/.test(path) ? path : `'${path.replaceAll("'", "'\\''")}'`;
}

export class TerminalFiles {
  // `tabs` is the terminal view's tabs (terminal-tabs.js); `say(text, icon)` shows the toast.
  constructor({ kernel, tabs, say = (text, name) => showToast(text, { icon: name }) }) {
    this.kernel = kernel;
    this.tabs = tabs;
    this.say = say;
    this.limits = DEFAULT_LIMITS;
    const root = tabs.root;
    root.addEventListener('paste', (event) => this.take(event, event.clipboardData), true);
    root.addEventListener('dragover', (event) => {
      if (this.agent() !== null && [...(event.dataTransfer?.types ?? [])].includes('Files')) event.preventDefault();
    });
    root.addEventListener('drop', (event) => this.take(event, event.dataTransfer));
    kernel.onReady(() => kernel.call(LIMITS, {}).then((limits) => { this.limits = limits; }, () => {}));
  }

  // The session whose agent's terminal is shown, or null.
  agent() {
    const { session, current, tabs } = this.tabs;
    return session !== null && tabs.some((tab) => tab.id === current && tab.agent) ? session : null;
  }

  take(event, transfer) {
    const session = this.agent();
    const { files, folders } = filesOf(transfer);
    if (session === null || (files.length === 0 && !folders)) return;
    event.preventDefault();
    event.stopPropagation();
    if (folders) this.say('A folder cannot be attached; drop the files in it, or a zip of it.', 'warning');
    this.send(session.id, files, event.type === 'drop' ? 'Dropped' : 'Pasted');
  }

  // Each file in turn, so that the paths come in the order given.
  async send(id, files, done = 'Dropped') {
    for (const file of files) {
      const reason = refusal(file, this.limits);
      if (reason !== null) {
        this.say(reason, 'warning');
        continue;
      }
      this.say(`Sending ${file.name}…`, null);
      try {
        const kept = await upload(this.kernel, id, file, this.limits);
        const term = this.tabs.session?.id === id ? this.tabs.term : null;
        if (term === null) throw new Error('the terminal is no longer shown');
        term.paste(`${typedPath(kept.path)} `);
        this.say(`${done} ${file.name}: its path is typed at the cursor`, 'check');
      } catch (error) {
        this.say(`${file.name} could not be sent: ${error.reason ?? error.message}`, 'warning');
      }
    }
  }
}
