// Fork the conversation (forks.py): Fork… in the head's menu (head-menu.js), and Fork the
// conversation in the message field's plus (compose-plus.js), open a short form for a new
// session that goes on from a copy of the shown session's conversation, with its agent, model
// and kind, in its folder or in a new Git worktree with a folder and branch of its own. Once
// made, the new session is shown; it comes right after its original in the list. A fork that
// failed says why in the form, at the field it concerns, and that nothing was made.

import { randomId } from './api.js';
import { element } from './chat-elements.js';
import { homeShort } from './compose.js';
import { icon } from './icons.js';
import { errorText } from './sidebar.js';

// A fork's name, as the kernel gives it when none is named.
export function copyName(name) {
  return `${name.slice(0, 193)} (copy)`;
}

// The branch of a fork's worktree, named after the fork as the kernel names it
// (forks.py `branch_name`).
export function branchName(name) {
  const words = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  return words.slice(0, 60).replace(/-+$/, '') || 'copy';
}

// What the form says the fork keeps of `session`: its agent `harness`, its model and its kind
// of agent `kind`, by their names.
export function keptLine(session, { harness, kind }) {
  const model = session.model ?? 'its default model';
  if (!kind) return `A new session goes on from here with the same agent and model: ${harness}, ${model}.`;
  return `A new session goes on from here with the same agent, model and kind: ${harness}, ${model}, ${kind}.`;
}

// The line under the worktree's folder: the branch it gets and where that starts.
export function branchLine(name, base) {
  const from = base ? `from ${base}` : 'from the current commit of the folder';
  return `A new branch ${branchName(name)} starts ${from}.`;
}

// A refused fork as the form shows it: its title by the step that failed, why, and whether
// anything was left; with the field it concerns and the hint under that field.
export function refusalShown(error) {
  const data = error?.data ?? {};
  const reason = data.reason ?? errorText(error);
  const title = data.step === 'worktree' ? 'Could not create the worktree.' : 'Could not fork the conversation.';
  const said = sentence(reason);
  const advice = data.field === 'folder' ? ' Choose another folder.' : '';
  const left = data.left ? '' : ' Nothing was created.';
  return { title, text: `${said}${advice}${left}`, field: data.field ?? null, hint: data.hint ?? null };
}

// `text` as a sentence: a capital first and a full stop last.
function sentence(text) {
  return text.charAt(0).toUpperCase() + text.slice(1).replace(/\.?$/, '.');
}

export class ForkForm {
  // `harnesses()` gives the harnesses that copy a conversation (side-chat.js), `names(session)`
  // the names of its agent and kind ({ harness, kind }), `trusts(session)` whether its harness
  // takes workspace trust on Start, and `choose(id)` shows a session.
  constructor({ kernel, root, harnesses, names, trusts = () => false, choose }) {
    Object.assign(this, { kernel, harnesses, names, trusts, choose });
    this.dialog = root.querySelector('#fork-dialog');
    this.form = this.dialog.querySelector('form');
    this.refusal = this.form.querySelector('.fork-refusal');
    this.folderField = this.form.querySelector('.fork-folder');
    this.folderError = this.form.querySelector('#fork-folder-error');
    this.branch = this.form.querySelector('#fork-branch');
    this.trust = this.form.querySelector('#fork-trust');
    this.button = this.form.querySelector('[type="submit"]');
    this.session = null;
    this.options = null;
    this.opening = 0;
    const { name, folder } = this.form.elements;
    for (const choice of this.form.querySelectorAll('[name="workspace"]')) choice.addEventListener('change', () => this.draw());
    name.addEventListener('input', () => this.draw());
    folder.addEventListener('input', () => this.showField(null));
    this.form.querySelector('.cancel').addEventListener('click', () => this.dialog.close());
    this.form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.submit();
    });
  }

  // The head menu's item for `session`: Fork…, where its harness copies a conversation.
  items(session) {
    if (session.plain || session.state === 'ended' || !this.harnesses().includes(session.harness)) return [];
    return [{ label: 'Fork…', icon: 'branch', action: () => this.open(session) }];
  }

  // The message field's plus's row for `session` (compose-plus.js): Fork the conversation,
  // as the cockpit offers it, where the head's menu offers Fork… and not while the session
  // waits for an answer.
  offers(session) {
    if (session.state === 'waiting' || this.items(session).length === 0) return [];
    return [{ label: 'Fork the conversation', icon: 'branch', action: () => this.open(session) }];
  }

  async open(session) {
    const opening = ++this.opening;
    Object.assign(this, { session, options: null, busy: false, key: randomId() });
    const { workspace, folder, name } = this.form.elements;
    workspace.value = 'folder';
    folder.value = '';
    name.value = copyName(session.name);
    this.form.querySelector('#fork-lead').textContent = keptLine(session, this.names(session));
    this.form.querySelector('#fork-shared').textContent = `${homeShort(session.folder)}, shared with the original`;
    this.showRefusal(null);
    this.button.disabled = false;
    this.draw();
    this.dialog.showModal();
    name.focus();
    name.select();
    try {
      const options = await this.kernel.call('kernel.sessions.forkOptions', { id: session.id });
      if (opening !== this.opening) return;
      this.options = options;
      folder.value = options.suggested ?? '';
    } catch (error) {
      if (opening !== this.opening) return;
      this.showRefusal(refusalShown(error));
      this.button.disabled = true;
    }
    this.draw();
  }

  // The worktree's choice as the kernel offers it, and its folder and branch once chosen.
  draw() {
    const { workspace, name } = this.form.elements;
    const worktree = this.form.querySelector('[name="workspace"][value="worktree"]');
    const own = this.form.querySelector('#fork-own');
    const { options } = this;
    worktree.disabled = this.busy || !options?.worktree;
    own.textContent = options === null || options.worktree ? 'Its own folder and branch' : sentence(options.reason);
    if (worktree.disabled && workspace.value === 'worktree') workspace.value = 'folder';
    this.folderField.hidden = workspace.value !== 'worktree';
    this.trust.hidden = this.folderField.hidden || !this.trusts(this.session);
    this.branch.textContent = branchLine(name.value.trim() || copyName(this.session?.name ?? ''), options?.base);
  }

  async submit() {
    if (this.busy || this.session === null || this.button.disabled) return;
    const { workspace, folder, name } = this.form.elements;
    const named = name.value.trim() || copyName(this.session.name);
    const params = { id: this.session.id, name: named, operationKey: this.key };
    if (workspace.value === 'worktree') {
      Object.assign(params, { workspace: 'worktree', branch: branchName(named) });
      if (this.trusts(this.session)) params.trustWorkspace = true;
      if (folder.value.trim()) params.folder = folder.value.trim();
    }
    const opening = this.opening;
    this.busy = true;
    this.button.disabled = true;
    this.button.textContent = 'Forking…';
    this.showRefusal(null);
    try {
      const made = await this.kernel.call('kernel.sessions.fork', params);
      if (opening !== this.opening) return;
      this.dialog.close();
      this.choose(made.id);
    } catch (error) {
      if (opening === this.opening) this.showRefusal(refusalShown(error));
    } finally {
      this.busy = false;
      this.button.disabled = false;
      this.button.textContent = 'Fork';
      this.draw();
    }
  }

  showRefusal(shown) {
    this.refusal.hidden = shown === null;
    this.showField(shown?.field === 'folder' ? shown.hint : null);
    if (shown === null) return;
    const words = element('div', 'fork-refusal-words');
    words.append(element('p', 'fork-refusal-title', shown.title), element('p', 'fork-refusal-text', shown.text));
    this.refusal.replaceChildren(icon('warning'), words);
  }

  // The folder field's own error, in place of the line on its branch; null clears it.
  showField(hint) {
    const { folder } = this.form.elements;
    if (hint === null) folder.removeAttribute('aria-invalid');
    else folder.setAttribute('aria-invalid', 'true');
    this.folderError.hidden = hint === null;
    this.folderError.textContent = hint ?? '';
    this.branch.hidden = hint !== null;
  }
}
