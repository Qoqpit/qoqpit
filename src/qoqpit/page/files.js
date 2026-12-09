// The Files panel: Files in the session's head (`#open-files`) shows, beside its chat or its
// terminal, the tree of the folder the session works in, read on its place through
// `kernel.sessions.files.list`, and the file open in it (file-view.js), read through
// `kernel.sessions.files.read`. The session's folder is unfolded, and a folder unfolds one
// level at a time; what the repository ignores is dimmed, and a link that points outside
// the folder, or to nothing, is listed and not opened. While the panel is shown, the folders
// unfolded are read again every few seconds in one call, so that the files the agent adds
// appear, and the open file is marked once it changed; while the session's folder itself is
// not there, the panel says so once, above no tree, and reads it again only on Refresh. Its
// left edge drags its width; below
// the page's narrow width it takes the whole room, with a way back. Its head is the
// cockpit's, 44 pixels: Files and the folder's name, Refresh, Open in a window and Close;
// under it Open a file… (files-search.js). Open in a window opens a window of the page that
// shows this panel alone (`?session=<id>&files=window`), where Close closes the window.
// Whether it is open, its width, the open file and the folders unfolded are kept per
// session in this browser (`qoqpit.files`). A path in the agent's answer (`code` in
// `.msg.agent`) that names a file under the folder opens it here. A text file is edited in
// place (file-editor.js); the logic is in files-model.js.

import { FileSearch } from './files-search.js';
import { FileView } from './file-view.js';
import {
  FOLDER_ERRORS,
  POLL,
  ancestorsOf,
  changedSince,
  folded,
  folderMissing,
  keep,
  keptOf,
  nameOf,
  parentOf,
  pathIn,
  polledFolders,
  rootOf,
  treeRows,
  widthWithin,
  withoutGone,
} from './files-model.js';
import { icon } from './icons.js';

const LIST = 'kernel.sessions.files.list';
const READ = 'kernel.sessions.files.read';
const STEP = 16;
const LINK_TITLE = 'A link that points outside the session\'s folder, or to nothing; it is not opened';

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(className, name, label) {
  const button = element('button', `icon ${className}`);
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  return button;
}

// The kernel's refusal as a sentence.
function sentence(error) {
  const why = String(error.reason ?? error.message ?? 'The files could not be read');
  return `${why.charAt(0).toUpperCase()}${why.slice(1)}${/[.!?]$/.test(why) ? '' : '.'}`;
}

// The address of a window that shows the Files panel of the session `id` alone.
export function filesWindowAddress(id) {
  return `${location.pathname}?session=${encodeURIComponent(id)}&files=window`;
}

// Whether this window shows the Files panel alone.
export function filesAlone(address) {
  return new URL(address).searchParams.get('files') === 'window';
}

export class FilesPanel {
  constructor({ kernel, root, storage }) {
    this.kernel = kernel;
    this.storage = storage;
    this.button = root.querySelector('#open-files');
    this.button.prepend(icon('files'));
    this.button.addEventListener('click', () => this.toggle());
    this.aside = root.querySelector('#files');
    this.workspace = root.querySelector('#workspace');
    this.alone = filesAlone(location.href);
    document.body.classList.toggle('files-window', this.alone);
    this.session = null;
    this.root = null;
    this.state = keptOf(storage, '');
    this.unfolded = new Set();
    this.listings = new Map();
    this.content = null;
    this.changed = false;
    this.error = null;
    this.missing = false;
    this.ticket = 0;
    this.pending = 0;
    this.reads = 0;
    this.drawn = null;
    this.build();
    this.view = new FileView({ root: this.fileRoom, reload: () => this.read(), chooseRaw: (raw) => this.chooseRaw(raw), kernel: this.kernel, session: () => this.session?.id ?? null, folder: () => this.root });
    this.view.empty();
    this.watchChat(root.querySelector('#chat'));
    setInterval(() => this.tick(), POLL);
  }

  build() {
    this.edge = element('div', 'files-edge');
    this.edge.setAttribute('role', 'separator');
    this.edge.setAttribute('aria-orientation', 'vertical');
    this.edge.setAttribute('aria-label', 'Width of the files panel');
    this.edge.tabIndex = 0;
    this.edge.addEventListener('pointerdown', (event) => this.drag(event));
    this.edge.addEventListener('keydown', (event) => this.edgeKey(event));
    const head = element('header', 'files-head');
    const back = iconButton('files-back', 'back', 'Back to the session');
    const reload = iconButton('files-refresh', 'refresh', 'Refresh');
    reload.addEventListener('click', () => this.reload());
    const apart = iconButton('files-apart', 'external', 'Open in a window');
    apart.addEventListener('click', () => this.openApart());
    const close = iconButton('files-close', 'close', this.alone ? 'Close the window' : 'Close the files panel');
    back.addEventListener('click', () => this.toggle(false));
    close.addEventListener('click', () => (this.alone ? window.close() : this.toggle(false)));
    this.folder = element('span', 'files-root');
    head.append(back, element('h2', 'files-heading', 'Files'), this.folder, reload, apart, close);
    this.search = new FileSearch({
      kernel: this.kernel,
      session: () => this.session,
      open: (path) => this.open(path),
      describe: sentence,
    });
    this.errorLine = element('p', 'files-error');
    this.errorLine.setAttribute('role', 'alert');
    this.errorLine.hidden = true;
    this.tree = element('div', 'files-tree');
    this.tree.setAttribute('role', 'tree');
    this.tree.setAttribute('aria-label', 'Files of the session');
    this.tree.addEventListener('click', (event) => this.activate(event.target.closest('.files-row')));
    this.tree.addEventListener('keydown', (event) => this.treeKey(event));
    this.fileRoom = element('section', 'files-file');
    this.fileRoom.setAttribute('aria-label', 'Open file');
    const body = element('div', 'files-body');
    const list = element('div', 'files-list');
    list.append(this.errorLine, this.tree);
    body.append(list, this.fileRoom);
    this.aside.append(this.edge, head, this.search.node, body);
  }

  // Show the panel of `session`, or none for null or a plain terminal; called on every
  // drawing of the sidebar.
  show(session) {
    const next = session?.plain ? null : session ?? null;
    const root = rootOf(next);
    const same = next?.id === this.session?.id && root === this.root;
    this.session = next;
    if (!same) this.begin(root);
    this.draw();
  }

  // A new session, or its folder moved: what was read of the last one is dropped.
  begin(root) {
    this.root = root;
    this.ticket += 1;
    this.pending = 0;
    this.listings.clear();
    this.content = null;
    this.changed = false;
    this.error = null;
    this.missing = false;
    this.drawn = null;
    this.state = keptOf(this.storage, this.session?.id ?? '');
    this.unfolded = new Set(this.state.folders);
    this.view.empty();
    this.search.reset();
    this.scan();
    if (this.shown) this.load();
  }

  load() {
    this.refresh();
    if (this.state.file !== null && this.content === null) this.read();
  }

  keepState() {
    if (this.session === null) return;
    keep(this.storage, this.session.id, { ...this.state, folders: [...this.unfolded] });
  }

  get shown() {
    return this.session !== null && (this.state.open || this.alone);
  }

  toggle(open = !this.state.open) {
    if (this.session === null || this.alone || open === this.state.open) return;
    const inside = this.aside.contains(document.activeElement);
    this.state.open = open;
    this.keepState();
    this.draw();
    if (open) this.load();
    else if (inside) this.button.focus();
  }

  draw() {
    this.button.hidden = this.session === null;
    this.button.setAttribute('aria-pressed', String(this.shown));
    this.aside.hidden = !this.shown;
    this.aside.style.width = this.state.width === null ? '' : `${this.state.width}px`;
    this.edge.setAttribute('aria-valuenow', String(Math.round(this.aside.getBoundingClientRect().width)));
    this.folder.textContent = this.root === null ? '' : nameOf(this.root.replace(/\/+$/, '')) || this.root;
    this.folder.title = this.root ?? '';
    this.drawTree();
  }

  // Refresh: the folders shown, the open file and the files Open a file… finds, read again.
  reload() {
    this.search.reset();
    this.refresh();
    if (this.state.file !== null) this.read();
  }

  // Open in a window: the page in a window of its own, showing this panel alone.
  openApart() {
    if (this.session === null) return;
    const width = Math.max(Math.round(this.aside.getBoundingClientRect().width), 720);
    window.open(filesWindowAddress(this.session.id), '_blank', `noopener,popup,width=${width},height=${window.outerHeight}`);
  }

  // Open a file…: the panel opened, and the keyboard in its field.
  find() {
    if (this.session === null) return;
    this.toggle(true);
    this.search.focus();
  }

  tick() {
    if (!this.shown || this.pending > 0 || this.missing || document.hidden || !this.aside.checkVisibility()) return;
    this.refresh();
  }

  // Read `folders` again, by default all those shown, in one call.
  async refresh(folders = polledFolders(this.unfolded, this.state.file)) {
    if (this.session === null) return;
    const { ticket, reads } = this;
    this.pending += 1;
    try {
      const found = await this.kernel.call(LIST, { id: this.session.id, folders });
      if (ticket !== this.ticket) return;
      for (const listing of found.folders) this.listings.set(listing.path, listing);
      this.error = null;
      this.missing = false;
    } catch (error) {
      if (ticket !== this.ticket) return;
      this.error = sentence(error);
      this.missing = folderMissing(error);
    } finally {
      if (ticket === this.ticket) this.pending -= 1;
    }
    const left = withoutGone(this.unfolded, this.listings);
    if (left.size !== this.unfolded.size) {
      this.unfolded = left;
      this.keepState();
    }
    // A reading of the file that ended meanwhile may be newer than this listing.
    if (this.content !== null && reads === this.reads) {
      const changed = changedSince(this.content, this.listings.get(parentOf(this.content.path)));
      if (changed !== this.changed) this.view.mark(changed);
      this.changed = changed;
    }
    this.drawTree();
  }

  async read() {
    const path = this.state.file;
    if (this.session === null || path === null) return;
    const { ticket } = this;
    const current = () => ticket === this.ticket && this.state.file === path;
    this.view.loading(path);
    try {
      const content = await this.kernel.call(READ, { id: this.session.id, path });
      if (!current()) return;
      this.content = content;
      this.changed = false;
      this.view.show(content, { raw: this.state.raw, changed: false });
    } catch (error) {
      if (!current()) return;
      this.content = null;
      // A folder that is not there is said once, above the tree.
      if (folderMissing(error)) this.view.empty();
      else this.view.failed(path, sentence(error));
    } finally {
      this.reads += 1;
    }
  }

  // Open the file at `path` in the panel, its folders unfolded.
  open(path) {
    if (this.session === null) return;
    for (const folder of ancestorsOf(path)) if (folder !== '') this.unfolded.add(folder);
    this.state = { ...this.state, open: this.alone ? this.state.open : true, file: path };
    this.content = null;
    this.changed = false;
    this.keepState();
    this.draw();
    this.refresh();
    this.read();
  }

  chooseRaw(raw) {
    this.state.raw = raw;
    this.keepState();
    if (this.content !== null) this.view.show(this.content, { raw, changed: this.changed });
  }

  unfold(path) {
    this.unfolded.add(path);
    this.keepState();
    this.drawTree();
    if (!this.listings.has(path)) this.refresh([path]);
  }

  fold(path) {
    this.unfolded = folded(this.unfolded, path);
    this.keepState();
    this.drawTree();
  }

  drawTree() {
    if (!this.shown) return;
    this.errorLine.textContent = this.error ?? '';
    this.errorLine.hidden = this.error === null;
    const rows = treeRows(this.listings, this.unfolded, this.error !== null);
    const drawn = JSON.stringify([rows, this.state.file]);
    if (drawn === this.drawn) return;
    this.drawn = drawn;
    const focused = this.tree.contains(document.activeElement) ? document.activeElement.dataset.path : undefined;
    this.tree.replaceChildren(...rows.map((row) => this.rowOf(row)));
    const items = [...this.tree.querySelectorAll('[role="treeitem"]')];
    const chosen = items.find((item) => item.dataset.path === focused) ?? items.find((item) => item.dataset.path === this.state.file) ?? items[0];
    if (chosen) chosen.tabIndex = 0;
    if (focused !== undefined) chosen?.focus();
  }

  rowOf(row) {
    if (row.kind === 'empty' && row.depth === 0) return this.emptyFolder();
    if (row.kind !== 'entry') {
      const words = { loading: 'Reading…', truncated: 'Not every entry is listed', empty: 'Empty folder', error: FOLDER_ERRORS[row.error] ?? 'Cannot be read' }[row.kind];
      const note = element('div', `files-note ${row.kind}`, words);
      note.style.setProperty('--depth', row.depth);
      return note;
    }
    const { entry } = row;
    const item = element('div', `files-row ${entry.kind}`);
    item.setAttribute('role', 'treeitem');
    item.setAttribute('aria-level', String(row.depth + 1));
    item.dataset.path = entry.path;
    item.dataset.kind = entry.kind;
    item.tabIndex = -1;
    item.style.setProperty('--depth', row.depth);
    const titles = [entry.path];
    const chevron = element('span', 'files-chevron');
    if (entry.kind === 'folder') {
      item.setAttribute('aria-expanded', String(row.open));
      chevron.append(icon('fold'));
    }
    item.append(chevron, icon(entry.kind === 'folder' ? 'folder' : entry.kind === 'link' ? 'link' : 'file'), element('span', 'files-name', entry.name));
    if (entry.kind === 'link') {
      item.setAttribute('aria-disabled', 'true');
      titles.push(LINK_TITLE);
    }
    if (entry.ignored) {
      item.classList.add('ignored');
      titles.push('Ignored by the repository');
    }
    if (entry.path === this.state.file) {
      item.classList.add('current');
      item.setAttribute('aria-selected', 'true');
    }
    item.title = titles.join('\n');
    return item;
  }

  // The session's folder with nothing in it: what will show here.
  emptyFolder() {
    const box = element('div', 'files-blank');
    box.append(icon('folder'), element('p', 'files-blank-title', 'This folder is empty'));
    box.append(element('p', 'files-blank-about', `Files the agent creates in ${this.folder.textContent} show up here.`));
    return box;
  }

  activate(item) {
    if (!item) return;
    const { path, kind } = item.dataset;
    if (kind === 'folder') {
      if (this.unfolded.has(path)) this.fold(path);
      else this.unfold(path);
    } else if (kind === 'file') {
      this.open(path);
    }
  }

  // The tree's keys: the arrows move and fold, Enter and Space open, Home and End go to the ends.
  treeKey(event) {
    const item = event.target.closest('.files-row');
    if (!item) return;
    const items = [...this.tree.querySelectorAll('.files-row')];
    const at = items.indexOf(item);
    const { path, kind } = item.dataset;
    let next = null;
    if (event.code === 'ArrowDown') next = items[at + 1];
    else if (event.code === 'ArrowUp') next = items[at - 1];
    else if (event.code === 'Home') next = items[0];
    else if (event.code === 'End') next = items.at(-1);
    else if (event.code === 'ArrowRight' && kind === 'folder') {
      if (!this.unfolded.has(path)) this.unfold(path);
      else next = items[at + 1];
    } else if (event.code === 'ArrowLeft') {
      if (kind === 'folder' && this.unfolded.has(path)) this.fold(path);
      else next = items.find((each) => each.dataset.path === parentOf(path));
    } else if (event.code === 'Enter' || event.code === 'Space') this.activate(item);
    else return;
    event.preventDefault();
    const focus = next ?? this.tree.querySelector(`[data-path="${CSS.escape(path)}"]`);
    if (!focus) return;
    for (const each of this.tree.querySelectorAll('.files-row')) each.tabIndex = each === focus ? 0 : -1;
    focus.focus();
  }

  // Drag the left edge for the width, within the workspace.
  drag(event) {
    if (event.button !== 0) return;
    event.preventDefault();
    const right = this.aside.getBoundingClientRect().right;
    this.edge.setPointerCapture(event.pointerId);
    document.body.classList.add('files-resizing');
    const move = (moved) => this.resize(right - moved.clientX);
    const done = () => {
      this.edge.removeEventListener('pointermove', move);
      document.body.classList.remove('files-resizing');
      this.keepState();
    };
    this.edge.addEventListener('pointermove', move);
    this.edge.addEventListener('lostpointercapture', done, { once: true });
  }

  edgeKey(event) {
    const step = { ArrowLeft: STEP, ArrowRight: -STEP }[event.code];
    if (step === undefined) return;
    event.preventDefault();
    this.resize(this.aside.getBoundingClientRect().width + step);
    this.keepState();
  }

  resize(width) {
    this.state.width = widthWithin(width, this.workspace.getBoundingClientRect().width);
    this.aside.style.width = `${this.state.width}px`;
    this.edge.setAttribute('aria-valuenow', String(this.state.width));
  }

  // The paths in the agent's answers that name a file under the session's folder open it.
  watchChat(chat) {
    this.chat = chat;
    let waiting = false;
    new MutationObserver(() => {
      if (waiting) return;
      waiting = true;
      queueMicrotask(() => {
        waiting = false;
        this.scan();
      });
    }).observe(chat, { childList: true, subtree: true });
    const opened = (event) => {
      const code = event.target.closest?.('code.file-link');
      if (!code || !chat.contains(code)) return;
      event.preventDefault();
      this.open(code.dataset.path);
    };
    chat.addEventListener('click', opened);
    chat.addEventListener('keydown', (event) => (event.code === 'Enter' || event.code === 'Space') && opened(event));
  }

  scan() {
    for (const code of this.chat.querySelectorAll('.msg.agent .msg-body.markdown code')) {
      const path = this.session === null || code.closest('pre') ? null : pathIn(code.textContent, this.root);
      code.classList.toggle('file-link', path !== null);
      if (path === null) {
        delete code.dataset.path;
        for (const name of ['role', 'tabindex', 'title']) code.removeAttribute(name);
        continue;
      }
      code.dataset.path = path;
      code.setAttribute('role', 'link');
      code.tabIndex = 0;
      code.title = `Open ${path} in Files`;
    }
  }
}
