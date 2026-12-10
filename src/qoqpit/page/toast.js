// The toast: a few words on what just happened, the cockpit's ink pill at the bottom centre
// of the window, with a check for a thing done and Undo where it can be undone. It leaves
// after a while, at once when Undo is pressed, or on Escape.

import { icon } from './icons.js';

export const TOAST_TIME = 5000;

let timer = null;

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !document.getElementById('toast').hidden) hideToast();
});

// Show `text`, with the icon named `icon` before it and, given `undo`, an Undo button that
// calls it.
export function showToast(text, { icon: name = null, undo = null, time = TOAST_TIME } = {}) {
  const toast = document.getElementById('toast');
  const words = document.createElement('span');
  words.textContent = text;
  const parts = name === null ? [words] : [icon(name), words];
  if (undo !== null) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Undo';
    button.addEventListener('click', () => {
      hideToast();
      undo();
    });
    parts.push(button);
  }
  toast.replaceChildren(...parts);
  toast.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(hideToast, time);
}

export function hideToast() {
  clearTimeout(timer);
  document.getElementById('toast').hidden = true;
}
