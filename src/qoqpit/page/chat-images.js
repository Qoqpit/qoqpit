// The chat's pictures: those the person sent and those a tool gave the agent, which the
// conversation's events hold (`images`), and the image files an answer names (markdown.js
// `pictureNames`), each read through `kernel.sessions.chat.image` from the kernel or from the
// session's computer, never from another site. A thumbnail has its final box from the first
// drawing (`--thumb-width` by `--thumb-height`), and its picture is read only once it comes
// near the view, so that the chat neither jumps nor reads a long history's pictures at once.
// A click, Enter or Space opens it over the page (picture-viewer.js), among the others beside
// it, and Esc or a click outside closes it; one that cannot be shown is its name with the
// reason in quiet text, never a broken picture. Its alternative text is its words or its file
// name. A picture at another site's address stays a link, marked as not loaded.

import { element } from './chat-elements.js';
import { icon } from './icons.js';
import { REMOTE_PICTURE } from './markdown.js';
import { PictureViewer } from './picture-viewer.js';

const READ = 'kernel.sessions.chat.image';
const KEPT = 200; // pictures read, kept for the chat's drawing again
const NEAR = '400px 0px'; // how near the view a thumbnail is read

const UNITS = ['KB', 'MB', 'GB'];

// A size in bytes as people read it: `18 KB`, `4.2 MB`.
export function sizeText(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  let size = bytes / 1024;
  let unit = 0;
  while (size >= 1024 && unit < UNITS.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size < 10 && unit > 0 ? size.toFixed(1) : Math.round(size)} ${UNITS[unit]}`;
}

// A path's file name, and the folder it is in ('' for none).
export function fileName(path) {
  return path.split('/').filter(Boolean).pop() ?? path;
}

export function folderName(path) {
  const parts = path.split('/');
  return parts.slice(0, -1).join('/');
}

// The line a run of steps shows for the pictures the agent looked at.
export function lookedLine(count) {
  return count === 1 ? 'Looked at 1 image' : `Looked at ${count} images`;
}

// What a reading of a picture shows: its address, or why it is not shown.
export function shownPicture(read) {
  if (read.large || read.data === null) return { reason: `${sizeText(read.size)}, too large to show here` };
  return { src: `data:${read.mime};base64,${read.data}`, size: read.size };
}

// Why a picture could not be read, from the kernel's refusal.
export function refusalReason(error) {
  return error?.reason ?? error?.message ?? 'cannot be read';
}

// The details the viewer shows beside a picture's name: its folder, size in pixels and bytes.
export function pictureDetails({ folder = '', width = 0, height = 0, size = null }) {
  const parts = [folder, width > 0 && height > 0 ? `${width} × ${height}` : '', size === null ? '' : sizeText(size)];
  return parts.filter(Boolean).join(' · ');
}

export class ChatPictures {
  // `session()` is the session shown; `openFile(path)`, when given, opens a file of its
  // folder in Files.
  constructor({ kernel, session, openFile = null, root = document.body }) {
    this.kernel = kernel;
    this.session = session;
    this.openFile = openFile;
    this.root = root;
    this.read = new Map();
    this.viewer = null;
    this.waiting = new WeakMap();
    this.near = new IntersectionObserver((entries) => {
      for (const { target, isIntersecting } of entries) {
        if (!isIntersecting) continue;
        this.near.unobserve(target);
        this.load(target);
      }
    }, { rootMargin: NEAR });
  }

  // The pictures a message holds, as thumbnails.
  ofEvent(event) {
    const id = this.session()?.id;
    return this.gallery((event.images ?? []).map((image, index) => this.thumbnail(
      { id, event: event.id, index, size: image.size, large: image.large },
      `Image ${index + 1}`,
      null,
    )));
  }

  // The pictures of the steps of a run: those each tool gave the agent, under the path it
  // looked at.
  looked(seen) {
    const id = this.session()?.id;
    return this.gallery(seen.map(({ event, index, image, caption }, at) => this.thumbnail(
      { id, event: event.id, index, size: image.size, large: image.large },
      caption || `Image ${at + 1}`,
      caption || null,
    )), 'msg-images looked-images');
  }

  // The image files an answer names (`pictureNames`), as thumbnails under it.
  named(names) {
    const id = this.session()?.id;
    return this.gallery(names.map(({ path, label }) => this.thumbnail({ id, path }, label === path ? fileName(path) : label, null, path)));
  }

  gallery(thumbnails, className = 'msg-images') {
    if (thumbnails.length === 0) return null;
    const node = element('div', className);
    node.append(...thumbnails);
    return node;
  }

  thumbnail(source, label, caption, path = null) {
    const frame = element('figure', 'msg-picture');
    const button = element('button', 'msg-image');
    button.type = 'button';
    button.title = path ?? label;
    button.setAttribute('aria-label', `Open ${label}`);
    const image = element('img', 'msg-image-picture');
    image.alt = label;
    image.decoding = 'async';
    button.append(image);
    frame.append(button);
    if (caption !== null) frame.append(element('figcaption', 'msg-image-caption', caption));
    button.addEventListener('click', () => this.show(button));
    this.waiting.set(button, { source, label, path, frame, image });
    this.near.observe(button);
    return frame;
  }

  // Read a thumbnail's picture, once; what the kernel refuses becomes its name and reason.
  async load(button) {
    const known = this.waiting.get(button);
    if (known === undefined) return;
    const { source, label, path, frame, image } = known;
    const read = await this.reading(source);
    if (read.reason !== undefined) {
      frame.replaceWith(this.missing(path ?? label, read.reason));
      return;
    }
    image.addEventListener('error', () => frame.replaceWith(this.missing(path ?? label, 'cannot be shown as a picture')), { once: true });
    image.src = read.src;
    button.dataset.loaded = '';
    known.size = read.size;
  }

  reading(source) {
    const key = JSON.stringify([source.id, source.event ?? null, source.index ?? null, source.path ?? null]);
    let read = this.read.get(key);
    if (read === undefined) {
      read = source.large
        ? Promise.resolve({ reason: `${sizeText(source.size)}, too large to show here` })
        : this.kernel.call(READ, source.path === undefined
          ? { id: source.id, event: source.event, index: source.index }
          : { id: source.id, path: source.path }).then(shownPicture, (error) => ({ reason: refusalReason(error) }));
      this.read.set(key, read);
      if (this.read.size > KEPT) this.read.delete(this.read.keys().next().value);
    }
    return read;
  }

  missing(name, reason) {
    const line = element('p', 'msg-image-missing');
    const note = element('span', 'msg-image-note');
    note.append(icon('image'), element('code', 'msg-image-name', name), element('span', 'msg-image-reason', `· ${reason}`));
    line.append(note);
    return line;
  }

  // Open the picture of `button` over the page, among the others shown beside it.
  show(button) {
    const all = [...(button.closest('.msg-images')?.querySelectorAll('.msg-image[data-loaded]') ?? [])];
    if (!all.includes(button)) return;
    this.viewer ??= new PictureViewer(this.root, { hint: true });
    this.viewer.show(all.map((each) => this.picture(each)), all.indexOf(button));
  }

  picture(button) {
    const { label, path, image, size } = this.waiting.get(button);
    const where = path ?? label;
    const details = pictureDetails({ folder: path === null ? '' : folderName(path), width: image.naturalWidth, height: image.naturalHeight, size });
    const open = path !== null && this.openFile !== null ? () => this.openFile(path) : null;
    return { src: image.currentSrc || image.src, label, name: fileName(where), details, open };
  }
}

// Mark the links an answer's pictures at other sites' addresses became as not loaded.
export function markRemote(root) {
  for (const link of root.querySelectorAll(`a[title="${REMOTE_PICTURE}"]`)) {
    link.classList.add('msg-remote-picture');
    link.append(icon('external'));
    link.after(element('span', 'msg-remote-note', ` · ${REMOTE_PICTURE.toLowerCase()}`));
  }
  return root;
}
