import { problemRow } from './setting-row.js';

export const COPY_TOPICS = ['kernel.copies.changed'];
const REPOSITORY = 'git-copy.repository';
const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

export class CopySettings {
  constructor({ kernel, settings }) {
    this.kernel = kernel;
    this.settings = settings;
    kernel.on('kernel.copies.changed', () => this.update());
    kernel.onReady(() => this.update());
    settings.store.onChange((key) => {
      if (key === REPOSITORY) this.update();
    });
  }

  page() {
    return { id: 'backups', label: 'Backups', icon: 'save', render: (body) => this.render(body), keys: [REPOSITORY] };
  }

  render(body) {
    if (this.settings.store.get(REPOSITORY)) body.append(this.settings.settingRows([REPOSITORY]));
    this.status = element('div', 'set-card copy-status');
    this.status.setAttribute('role', 'status');
    this.status.append(row('Checking backup status…'));
    body.append(this.status);
    this.update();
  }

  async update() {
    const target = this.status;
    if (!target?.isConnected || !this.settings.dialog.open) return;
    const reading = Symbol();
    this.reading = reading;
    try {
      const state = await this.kernel.call('kernel.copies.status');
      if (target.isConnected && this.reading === reading) draw(target, state);
    } catch (error) {
      if (target.isConnected && this.reading === reading) {
        target.replaceChildren(row('Backup status unavailable', error.reason ?? error.message));
      }
    }
  }
}

function draw(target, state) {
  const rows = [];
  if (!state.configured) rows.push(problemRow({ title: 'Backup destination not set', reason: 'Qoqpit\'s data lives only on this computer until you set one.' }));
  else if (state.lastSuccess === null) rows.push(row('Waiting for the first successful copy'));
  else {
    rows.push(row('Last successful copy', DATE.format(new Date(state.lastSuccess))));
    rows.push(row('Secrets', state.secretsIncluded ? 'Encrypted in the last copy' : 'Omitted from the last copy'));
  }
  if (state.lastFailure !== null) rows.push(problemRow({ title: 'Backup failed', reason: state.lastFailure }, 'copy-failure'));
  if (state.omitted.length) {
    const omitted = row('Omitted files');
    const files = element('ul', 'copy-omitted');
    files.append(...state.omitted.map((name) => element('li', '', name)));
    omitted.firstElementChild.append(files);
    rows.push(omitted);
  }
  target.replaceChildren(...rows);
}

function row(label, detail, detailClass = '') {
  const line = element('div', 'set-row');
  const text = element('div', 'set-text');
  text.append(element('span', 'set-label', label));
  if (detail !== undefined) text.append(element('p', detailClass, detail));
  line.append(text);
  return line;
}

function element(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined) node.textContent = value;
  return node;
}
