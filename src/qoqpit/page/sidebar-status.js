// What the sidebar shows above and by Settings: the indicators of `kernel.indicators.list`
// (those the plugins add, such as the disk and the memory of the kernel's computer, then the
// kernel's spending), each a meter with its figures in the tooltip and its warning in words; a warning sign by
// Settings while `kernel.problems.list` names a problem, with the list in its tooltip, that
// opens Settings where the first one is; and an Update button once the page's files on the
// server (`kernel.page.version`) are newer than the ones this page runs. Update reloads only
// on a press, and is off, with the reason shown, while a message is being written or sent
// or a voice conversation is open. Under it, a Restart button once the kernel's code on
// disk is newer than what it runs (`kernel.restart.status`); it keeps the sessions, and is
// off while a message is being sent or a voice conversation is open. The page's own problems, such as a broken voice on this
// device, come from `local()` and are listed with the kernel's.

import { icon } from './icons.js';

export const STATUS_TOPICS = ['kernel.plugins.changed', 'kernel.copies.changed', 'kernel.sessions.changed'];
export const INDICATOR_POLL = 10000;
export const PROBLEM_POLL = 30000;
export const VERSION_POLL = 60000;
const PROBLEM_SETTINGS = ['kernel.voice'];

// Why the page cannot be updated now, or null when it can.
export function updateRefusal({ writing, sending, talking }) {
  if (talking) return 'Leave the voice conversation to update';
  if (sending) return 'Wait until the message is sent to update';
  if (writing) return 'Send or clear the message to update';
  return null;
}

// Why the kernel cannot be restarted now, or null when it can. A message being written
// stays, since the page is not reloaded.
export function restartRefusal({ sending, talking }) {
  if (talking) return 'Leave the voice conversation to restart';
  if (sending) return 'Wait until the message is sent to restart';
  return null;
}

// The problems as the warning sign's tooltip lists them, one to a line.
export function problemLines(problems) {
  return problems.map(({ title, reason }) => (reason ? `${title}: ${reason}` : title)).join('\n');
}

// The Settings page that shows the first problem, or the plugins' page when it has none.
export function problemPage(problems, pages) {
  const page = problems[0]?.page;
  return pages.includes(page) ? page : 'plugins';
}

export class SidebarStatus {
  constructor({ kernel, root, settings, store, chat, submissions, voice, frame, local = () => [] }) {
    Object.assign(this, { kernel, settings, store, chat, submissions, voice, frame, local });
    this.list = root.querySelector('#indicators');
    this.sign = root.querySelector('#problems');
    this.update = root.querySelector('#update-page');
    this.reason = root.querySelector('#update-reason');
    this.restart = root.querySelector('#restart-app');
    this.restartReason = root.querySelector('#restart-reason');
    this.restartNeeded = false;
    this.restarting = false;
    this.restartFailure = null;
    this.problems = [];
    this.version = null;
    this.newer = false;
    this.sign.append(icon('warning'));
    this.sign.addEventListener('click', () => this.openProblem());
    this.update.prepend(icon('refresh'));
    this.update.addEventListener('click', () => this.reload());
    this.restart.prepend(icon('refresh'));
    this.restart.addEventListener('click', () => this.restartKernel());
    chat.box.addEventListener('input', () => this.drawUpdate());
    kernel.onReady(() => {
      this.restarting = false;
      this.refresh();
    });
    for (const topic of STATUS_TOPICS) kernel.on(topic, () => this.readProblems());
    // Why: any setting, a plugin's own among them, may change what an indicator shows.
    store.onChange(() => this.readIndicators());
    kernel.on('kernel.plugins.changed', () => this.readIndicators());
    store.onChange((key) => (key === null || PROBLEM_SETTINGS.includes(key)) && this.readProblems());
    frame.onChange(() => !frame.collapsed && this.readIndicators());
    document.addEventListener('visibilitychange', () => !document.hidden && this.refresh());
    setInterval(() => this.readIndicators(), INDICATOR_POLL);
    setInterval(() => this.readProblems(), PROBLEM_POLL);
    setInterval(() => this.readVersion(), VERSION_POLL);
    setInterval(() => this.readRestart(), VERSION_POLL);
    // Why: what is sent or spoken changes without an event of its own here.
    setInterval(() => {
      if (this.newer) this.drawUpdate();
      if (this.restartNeeded) this.drawRestart();
    }, 1000);
  }

  refresh() {
    this.readIndicators();
    this.readProblems();
    this.readVersion();
    this.readRestart();
  }

  // Read only while someone can see them.
  get seen() {
    return !document.hidden && !this.frame.collapsed;
  }

  async readIndicators() {
    if (!this.seen) return;
    try {
      const { indicators } = await this.kernel.call('kernel.indicators.list');
      this.drawIndicators(indicators);
    } catch {
      // The kernel is away; the indicators drawn last stay until the next reading.
    }
  }

  drawIndicators(indicators) {
    this.list.replaceChildren(...indicators.map((each) => indicatorLine(each)));
    this.list.hidden = indicators.length === 0;
  }

  async readProblems() {
    try {
      const { problems } = await this.kernel.call('kernel.problems.list');
      this.problems = [...problems, ...this.local()];
    } catch {
      return;
    }
    this.settings.showProblems(this.problems);
    const lines = problemLines(this.problems);
    const count = this.problems.length === 1 ? '1 problem' : `${this.problems.length} problems`;
    this.sign.hidden = this.problems.length === 0;
    this.sign.title = `${count}, click to open Settings:\n${lines}`;
    this.sign.setAttribute('aria-label', `${count}: ${lines.replaceAll('\n', '; ')}. Open Settings`);
  }

  openProblem() {
    this.settings.open(problemPage(this.problems, this.settings.pageIds()));
  }

  async readVersion() {
    try {
      const { version } = await this.kernel.call('kernel.page.version');
      if (this.version === null) this.version = version;
      this.newer = version !== this.version;
    } catch {
      return;
    }
    this.drawUpdate();
  }

  refusal() {
    return updateRefusal({
      writing: this.chat.box.value.trim() !== '',
      sending: this.submissions.running.size > 0,
      talking: Boolean(this.voice.talk?.on),
    });
  }

  drawUpdate() {
    const refusal = this.newer ? this.refusal() : null;
    this.update.hidden = !this.newer;
    this.update.disabled = refusal !== null;
    this.update.title = refusal ?? 'A newer version of the page is ready; load it';
    this.reason.hidden = refusal === null;
    this.reason.textContent = refusal ?? '';
  }

  reload() {
    if (this.refusal() !== null) {
      this.drawUpdate();
      return;
    }
    location.reload();
  }

  async readRestart() {
    try {
      const { needed, possible } = await this.kernel.call('kernel.restart.status');
      this.restartNeeded = needed && possible;
    } catch {
      return;
    }
    if (!this.restartNeeded) this.restartFailure = null;
    this.drawRestart();
  }

  drawRestart() {
    const refusal = restartRefusal({
      sending: this.submissions.running.size > 0,
      talking: Boolean(this.voice.talk?.on),
    });
    const reason = refusal ?? this.restartFailure;
    this.restart.hidden = !this.restartNeeded;
    this.restart.disabled = refusal !== null || this.restarting;
    this.restart.lastChild.textContent = this.restarting ? 'Restarting…' : 'Restart';
    this.restart.title = reason ?? 'The app has newer code; restart it to use it. Sessions stay.';
    this.restartReason.hidden = !this.restartNeeded || reason === null;
    this.restartReason.textContent = reason ?? '';
  }

  async restartKernel() {
    if (this.restarting) return;
    this.restarting = true;
    this.restartFailure = null;
    this.drawRestart();
    try {
      await this.kernel.call('kernel.restart.run');
    } catch (error) {
      this.restarting = false;
      this.restartFailure = error.message;
      this.drawRestart();
    }
  }
}

// One indicator: its label and figure, a bar when it has one, and its warning in words.
function indicatorLine({ id, label, value, detail, share, level, meaning }) {
  const line = element('div', 'indicator');
  line.dataset.id = id;
  line.dataset.level = level;
  line.title = meaning ? `${meaning}. ${detail}` : detail;
  line.setAttribute('role', 'group');
  line.setAttribute('aria-label', [`${label} ${value}`, meaning].filter(Boolean).join(', '));
  const head = element('div', 'indicator-head');
  head.append(element('span', 'indicator-label', label), element('span', 'indicator-value', value));
  line.append(head);
  if (share !== null && share !== undefined) {
    const bar = element('div', 'indicator-bar');
    bar.setAttribute('aria-hidden', 'true');
    const fill = element('span', 'indicator-fill');
    fill.style.width = `${Math.round(Math.min(1, Math.max(0, share)) * 100)}%`;
    bar.append(fill);
    line.append(bar);
  }
  if (meaning) line.append(element('span', 'indicator-meaning', meaning));
  return line;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
