// The sidebar's frame: its width, dragged at its right edge or changed with the arrow keys
// there, between MIN_WIDTH and MAX_WIDTH, and whether it is collapsed to nothing, by the
// button at the end of the sidebar's top, or at the start of the session's head while the
// sidebar is hidden, or its key (shortcuts.js). Both are kept in this browser
// (`qoqpit.sidebarWidth`, `qoqpit.sidebarCollapsed`). In a narrow window, a telephone's, the
// page shows one thing at a time: the sidebar takes the whole screen while nothing else is
// shown (`setEmpty`), else it opens over the content from the head's button, and a choice
// in it, Escape or its own button closes it again, while the Sessions and Notes tabs, which
// change only its list, leave it open; that leaves what is kept for a wider window as it was.

export const MIN_WIDTH = 200;
export const MAX_WIDTH = 480;
export const NARROW = '(max-width: 600px)';
export const WIDTH_KEY = 'qoqpit.sidebarWidth';
export const COLLAPSED_KEY = 'qoqpit.sidebarCollapsed';
const STEP = 16;
// What closes the sidebar opened over the content: a choice that shows something else in
// the main area. The Sessions and Notes tabs are not among them: they show their list in
// the sidebar itself.
const CHOICES = '.row-main, .note-row-main, .screen-tab, #new-session, #open-settings, .place-line';

// The width the sidebar takes, within its bounds and half of the window's.
export function sidebarWidth(width, room) {
  return Math.round(Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, room / 2, width)));
}

export class SidebarFrame {
  constructor({ root, storage }) {
    this.root = root;
    this.sidebar = root.querySelector('.sidebar');
    this.storage = storage;
    this.narrow = matchMedia(NARROW);
    this.kept = storage.getItem(COLLAPSED_KEY) === 'true';
    this.over = false;
    this.empty = false;
    this.handlers = [];
    this.build();
    const width = Number(storage.getItem(WIDTH_KEY));
    if (width > 0) this.resize(width);
    this.narrow.addEventListener('change', () => this.place());
    window.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && this.over && !document.querySelector('dialog[open]')) this.toggle();
    });
    this.sidebar.addEventListener('click', (event) => {
      if (this.over && event.target.closest?.(CHOICES)) this.toggle();
    });
    this.draw();
  }

  build() {
    this.edge = document.createElement('div');
    this.edge.className = 'sidebar-edge';
    this.edge.setAttribute('role', 'separator');
    this.edge.setAttribute('aria-orientation', 'vertical');
    this.edge.setAttribute('aria-label', 'Width of the sidebar');
    this.edge.setAttribute('aria-valuemin', String(MIN_WIDTH));
    this.edge.setAttribute('aria-valuemax', String(MAX_WIDTH));
    this.edge.tabIndex = 0;
    this.edge.addEventListener('pointerdown', (event) => this.drag(event));
    this.edge.addEventListener('keydown', (event) => this.edgeKey(event));
    this.sidebar.append(this.edge);
  }

  // `handler` is called after the sidebar was collapsed, brought back or moved over.
  onChange(handler) {
    this.handlers.push(handler);
  }

  get collapsed() {
    return this.narrow.matches ? !(this.over || this.empty) : this.kept;
  }

  // Whether the main area shows nothing, no session and no screen; in a narrow window the
  // sidebar then takes the screen and cannot be closed.
  setEmpty(empty) {
    if (empty === this.empty) return;
    this.empty = empty;
    if (!empty) this.over = false;
    this.draw();
  }

  // Collapse the sidebar or bring it back; in a narrow window, open it over the content
  // or close it, unless there is nothing to show in its place.
  toggle() {
    if (this.narrow.matches) {
      if (this.empty) return;
      this.over = !this.over;
    } else {
      this.kept = !this.kept;
      this.storage.setItem(COLLAPSED_KEY, String(this.kept));
    }
    this.draw();
  }

  place() {
    this.over = false;
    this.draw();
  }

  draw() {
    const narrow = this.narrow.matches;
    const body = this.root;
    body.classList.toggle('session-alone', this.collapsed);
    body.classList.toggle('sidebar-narrow', narrow);
    body.classList.toggle('sidebar-over', narrow && !this.collapsed);
    body.classList.toggle('nothing-shown', narrow && this.empty);
    for (const handler of this.handlers) handler();
  }

  drag(event) {
    if (event.button !== 0 || this.narrow.matches) return;
    event.preventDefault();
    const left = this.sidebar.getBoundingClientRect().left;
    this.edge.setPointerCapture(event.pointerId);
    this.root.classList.add('sidebar-resizing');
    const move = (moved) => this.resize(moved.clientX - left);
    const done = () => {
      this.edge.removeEventListener('pointermove', move);
      this.root.classList.remove('sidebar-resizing');
      this.keep();
    };
    this.edge.addEventListener('pointermove', move);
    this.edge.addEventListener('lostpointercapture', done, { once: true });
  }

  edgeKey(event) {
    const step = { ArrowLeft: -STEP, ArrowRight: STEP }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    this.resize(this.sidebar.getBoundingClientRect().width + step);
    this.keep();
  }

  resize(width) {
    this.width = sidebarWidth(width, window.innerWidth);
    this.root.style.setProperty('--sidebar-width', `${this.width}px`);
    this.root.classList.add('sidebar-sized');
    this.edge.setAttribute('aria-valuenow', String(this.width));
  }

  keep() {
    if (this.width !== undefined) this.storage.setItem(WIDTH_KEY, String(this.width));
  }
}
