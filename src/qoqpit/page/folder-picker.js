import { icon } from './icons.js';

function button(name, choose) {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = 'small ghost';
  node.textContent = name;
  node.addEventListener('click', choose);
  return node;
}

export class FolderPicker {
  constructor(kernel, dialog, form) {
    this.kernel = kernel;
    this.dialog = dialog;
    this.place = form.elements.place;
    this.folder = form.elements.folder;
    this.browse = form.querySelector('.folder-browse');
    this.panel = form.querySelector('.folder-picker');
    this.heading = this.panel.querySelector('h3');
    this.locations = this.panel.querySelector('.folder-locations');
    this.path = this.panel.querySelector('.folder-path');
    this.status = this.panel.querySelector('.folder-status');
    this.error = this.panel.querySelector('.folder-error');
    this.entries = this.panel.querySelector('.folder-entries');
    this.use = this.panel.querySelector('.folder-use');
    this.cancel = this.panel.querySelector('.folder-cancel');
    this.placeId = '';
    this.picked = null;
    this.listing = null;
    this.request = 0;
    this.browse.prepend(icon('folder'));
    this.browse.addEventListener('click', () => this.open());
    this.cancel.addEventListener('click', () => this.close(this.browse));
    this.use.addEventListener('click', () => this.read(this.listing.folder, true));
    this.place.addEventListener('change', () => this.draw());
    this.folder.addEventListener('input', () => { this.picked = null; });
    dialog.addEventListener('close', () => this.close());
    dialog.addEventListener('cancel', (event) => {
      if (this.panel.hidden) return;
      event.preventDefault();
      this.close(this.browse);
    });
  }

  selection() {
    return this.picked ?? undefined;
  }

  draw() {
    if (this.place.value !== this.placeId) {
      if (this.picked !== null) this.folder.value = '';
      this.picked = null;
      this.placeId = this.place.value;
      this.close();
    }
    this.browse.disabled = this.place.disabled || !this.placeId;
    if (this.browse.disabled && !this.panel.hidden) this.close();
  }

  open() {
    if (!this.panel.hidden) {
      this.close(this.browse);
      return;
    }
    this.heading.textContent = `Folders on ${this.place.selectedOptions[0].textContent}`;
    this.panel.hidden = false;
    this.browse.setAttribute('aria-expanded', 'true');
    this.cancel.focus();
    this.read(null);
  }

  close(focus) {
    this.request += 1;
    this.listing = null;
    this.panel.hidden = true;
    this.browse.setAttribute('aria-expanded', 'false');
    this.locations.replaceChildren();
    this.entries.replaceChildren();
    this.path.textContent = '';
    focus?.focus();
  }

  async read(folder, choose = false) {
    const request = ++this.request;
    const place = this.place.value;
    const current = () => this.request === request && this.dialog.open &&
      !this.panel.hidden && this.place.value === place;
    this.use.disabled = true;
    this.status.textContent = 'Loading folders…';
    this.status.hidden = false;
    this.error.hidden = true;
    try {
      const listing = await this.kernel.call('kernel.places.folders', { place, folder });
      if (!current()) return;
      if (choose) {
        this.folder.value = listing.folder;
        this.folder.dispatchEvent(new Event('input', { bubbles: true }));
        this.picked = listing.folder;
        this.close(this.folder);
      } else {
        this.show(listing);
      }
    } catch (error) {
      if (current()) {
        this.error.textContent = error.reason ?? error.message ?? 'Unable to load folders.';
        this.error.hidden = false;
      }
    } finally {
      if (current()) {
        this.status.hidden = true;
        this.use.disabled = this.listing === null;
      }
    }
  }

  show(listing) {
    const focused = this.panel.contains(document.activeElement);
    this.listing = listing;
    this.heading.textContent = `Folders on ${listing.computer}`;
    this.path.textContent = listing.folder;
    this.locations.replaceChildren(...listing.locations.map(({ name, path }) =>
      button(name, () => this.read(path))));
    const entries = listing.children.map(({ name, path }) => button(name, () => this.read(path)));
    if (listing.parent !== null) {
      entries.unshift(button('Parent folder', () => this.read(listing.parent)));
    }
    this.entries.replaceChildren(...entries);
    if (focused) this.path.focus();
  }
}
