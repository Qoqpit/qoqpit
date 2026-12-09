// A note's pictures at full size over the window, from the frame beside the chat
// (notes.js), on the note's own page (note-page.js) and of an earlier version: a click on
// a picture opens it among the others of the note, ← and →, the buttons at the sides or a
// swipe go to the next and the previous with "3 of 7", and Esc, Close or a click beside
// the picture close it. The frame still runs no script; the page reaches into it
// (sandbox="allow-same-origin") only to find its pictures and hear a click on one. The
// chat's pictures (chat-images.js) open in one of their own, `hint` saying how it closes: a
// picture with a `name` shows it above, with its `details`, and one with `open`, Open in
// files.

import { icon } from './icons.js';

const SWIPE = 40; // px a swipe moves sideways at least
const POINTER = 'img,svg{cursor:zoom-in}a img,a svg,svg svg{cursor:inherit}';

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(name, label, className, action) {
  const control = element('button', `icon ${className}`);
  control.type = 'button';
  control.title = label;
  control.setAttribute('aria-label', label);
  control.append(icon(name));
  control.addEventListener('click', action);
  return control;
}

const named = (node, tag) => node.tagName.toLowerCase() === tag;

// The pictures of a note's document, in order: its images and its outermost drawings.
export function picturesOf(doc) {
  return [...doc.querySelectorAll('img,svg')].filter((node) => named(node, 'img') || !node.parentElement?.closest('svg'));
}

// What the viewer shows for the picture `node`: an image's own source, or a drawing as an
// image of its own, in the colour and font the note shows it in, with its proportions
// (`ratio`), so that it grows to fill the window as an image is shown at its own size.
export function pictureOf(node) {
  if (named(node, 'img')) return { src: node.currentSrc || node.src, label: node.alt, ratio: null };
  const style = node.ownerDocument.defaultView.getComputedStyle(node);
  const box = node.getBoundingClientRect();
  const copy = node.cloneNode(true);
  copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  for (const [name, size] of [['width', box.width], ['height', box.height]]) {
    if (!/^\d+(\.\d+)?(px)?$/.test(copy.getAttribute(name) ?? '')) copy.setAttribute(name, String(Math.round(size)));
  }
  copy.setAttribute('color', style.color);
  if (!copy.hasAttribute('fill')) copy.setAttribute('fill', 'currentColor');
  if (!copy.hasAttribute('font-family')) copy.setAttribute('font-family', style.fontFamily);
  const text = new XMLSerializer().serializeToString(copy);
  const label = node.getAttribute('aria-label') ?? node.querySelector('title')?.textContent ?? '';
  const ratio = box.width > 0 && box.height > 0 ? box.width / box.height : 1;
  return { src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`, label, ratio };
}

// Where a sideways swipe from `start` to `end` goes: 1 to the next, -1 to the previous, 0
// when it is not one.
export function swipeStep(start, end) {
  const dx = end.x - start.x;
  if (Math.abs(dx) < SWIPE || Math.abs(dx) < Math.abs(end.y - start.y)) return 0;
  return dx < 0 ? 1 : -1;
}

export class PictureViewer {
  constructor(root = document.body, { hint = false } = {}) {
    this.pictures = [];
    this.index = 0;
    this.dialog = element('dialog', 'picture-viewer');
    this.dialog.setAttribute('aria-label', 'Picture');
    this.count = element('p', 'picture-viewer-count');
    this.count.setAttribute('aria-live', 'polite');
    const close = iconButton('close', 'Close', 'picture-viewer-close', () => this.dialog.close());
    this.name = element('p', 'picture-viewer-name');
    this.title = element('strong', 'picture-viewer-title');
    this.details = element('span', 'picture-viewer-details');
    this.name.append(this.title, this.details);
    this.reveal = element('button', 'picture-viewer-open');
    this.reveal.type = 'button';
    this.reveal.append(icon('external'), 'Open in files');
    this.reveal.addEventListener('click', () => {
      this.dialog.close();
      this.pictures[this.index]?.open?.();
    });
    const top = element('div', 'picture-viewer-top');
    top.append(this.name, this.count, this.reveal, close);
    this.stage = element('div', 'picture-viewer-stage');
    this.image = element('img', 'picture-viewer-image');
    this.image.draggable = false;
    this.caption = element('p', 'picture-viewer-caption');
    this.plate = element('figure', 'picture-viewer-plate');
    this.plate.append(this.image);
    this.previous = iconButton('back', 'Previous picture', 'picture-viewer-previous', () => this.go(this.index - 1));
    this.next = iconButton('forward', 'Next picture', 'picture-viewer-next', () => this.go(this.index + 1));
    this.stage.append(this.previous, this.plate, this.next);
    this.dialog.append(top, this.stage, this.caption);
    if (hint) {
      const said = element('p', 'picture-viewer-hint');
      said.append(element('kbd', 'picture-viewer-key', 'Esc'), ' or a click outside the picture closes it');
      this.dialog.append(said);
    }
    this.dialog.addEventListener('click', (event) => {
      if (event.target === this.dialog || event.target === this.stage || event.target === top) this.dialog.close();
    });
    this.dialog.addEventListener('keydown', (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (step === undefined) return;
      event.preventDefault();
      this.go(this.index + step);
    });
    this.dialog.addEventListener('pointerdown', (event) => {
      this.start = { x: event.clientX, y: event.clientY };
    });
    this.dialog.addEventListener('pointerup', (event) => {
      const step = this.start ? swipeStep(this.start, { x: event.clientX, y: event.clientY }) : 0;
      this.start = null;
      if (step === 0) return;
      this.swiped = true;
      this.go(this.index + step);
    });
    this.dialog.addEventListener('click', (event) => {
      if (!this.swiped) return;
      this.swiped = false;
      event.stopImmediatePropagation();
    }, true);
    root.append(this.dialog);
  }

  // Open the pictures of the note in `frame` when one is clicked, each time it is drawn.
  watch(frame) {
    frame.addEventListener('load', () => {
      const doc = frame.contentDocument;
      if (doc === null || doc.body === null) return;
      const style = doc.createElement('style');
      style.textContent = POINTER;
      doc.head.append(style);
      doc.addEventListener('click', (event) => {
        if (event.target.closest?.('a')) return;
        const pictures = picturesOf(doc);
        const hit = pictures.findIndex((picture) => picture.contains(event.target));
        if (hit < 0) return;
        event.preventDefault();
        this.show(pictures.map(pictureOf), hit);
      });
    });
  }

  // Show `pictures`, from pictureOf, at `index`.
  show(pictures, index) {
    this.pictures = pictures;
    this.go(index);
    if (!this.dialog.open) this.dialog.showModal();
    this.dialog.focus();
  }

  go(index) {
    if (index < 0 || index >= this.pictures.length) return;
    this.index = index;
    const { src, label, ratio = null, name = '', details = '', open = null } = this.pictures[index];
    const many = this.pictures.length > 1;
    this.image.src = src;
    this.image.classList.toggle('drawing', ratio !== null);
    this.image.style.setProperty('--ratio', String(ratio ?? 1));
    this.image.alt = label || `Picture ${index + 1}`;
    this.caption.textContent = name ? '' : label;
    this.caption.hidden = !label || Boolean(name);
    this.title.textContent = name;
    this.details.textContent = details;
    this.name.hidden = !name;
    this.reveal.hidden = open === null;
    this.count.textContent = many ? `${index + 1} of ${this.pictures.length}` : '';
    this.previous.hidden = !many;
    this.next.hidden = !many;
    this.previous.disabled = index === 0;
    this.next.disabled = index === this.pictures.length - 1;
  }
}
