// What every dialog shares: a close button at its top right, and a field's error under the
// field, its edge red.

import { icon } from './icons.js';

// The close button of each dialog in `root`, last in its order.
export function addCloseButtons(root) {
  for (const dialog of root.querySelectorAll('dialog.dialog')) addCloseButton(dialog);
}

// The close button of `dialog`, once: it does what the dialog's Cancel does, so a dialog its
// Cancel keeps open while it works stays open.
export function addCloseButton(dialog) {
  if (dialog.querySelector(':scope > .close')) return;
  const cancel = dialog.querySelector('.cancel');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'icon close';
  button.title = 'Close';
  button.setAttribute('aria-label', 'Close');
  button.append(icon('close'));
  button.addEventListener('click', () => cancel.disabled || cancel.click());
  dialog.append(button);
}

// Show `text` under `field`, in its `.field` wrapper's `.field-error`, or clear it with null.
export function showFieldError(field, text) {
  const error = field.closest('.field').querySelector('.field-error');
  error.hidden = text === null;
  error.textContent = text ?? '';
  if (text === null) field.removeAttribute('aria-invalid');
  else field.setAttribute('aria-invalid', 'true');
}
