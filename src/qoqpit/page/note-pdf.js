// PDF in a note's bar, beside the chat (notes.js) and on the note's own page (note-page.js),
// and on an earlier version shown from History (note-history.js): the kernel makes the PDF
// of the version shown on its own computer (kernel.notes.pdf), and the browser saves it
// under the note's title; when it cannot be made, the host's line says why.

import { icon } from './icons.js';
import { errorText } from './sidebar.js';

// The PDF the kernel `made`, its bytes in base64, as a file to save.
export function pdfFile(made) {
  const bytes = Uint8Array.from(atob(made.data), (char) => char.charCodeAt(0));
  return new File([bytes], made.name, { type: 'application/pdf' });
}

// Save `file` from the browser under its name.
export function save(file) {
  const url = URL.createObjectURL(file);
  const link = Object.assign(document.createElement('a'), { href: url, download: file.name, hidden: true });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

// The PDF button: `note()` gives the note shown, with its id and version, or null; `say`
// shows why the PDF could not be made, and '' clears it. With `bar`, it is an icon button of
// the note's bar (note-toolbar.js).
export function pdfButton({ kernel, note, say, className = 'small ghost', bar = false }) {
  const control = document.createElement('button');
  control.type = 'button';
  control.className = bar ? 'icon note-bar-tool' : className;
  if (bar) {
    control.append(icon('pdf'));
    control.setAttribute('aria-label', 'Save as PDF');
    control.title = 'Save as PDF';
  } else {
    control.textContent = 'PDF';
    control.title = 'Download as a PDF';
  }
  control.addEventListener('click', async () => {
    const shown = note();
    if (shown === null || control.disabled) return;
    control.disabled = true;
    control.setAttribute('aria-busy', 'true');
    say('');
    try {
      save(pdfFile(await kernel.call('kernel.notes.pdf', { id: shown.id, version: shown.version })));
    } catch (error) {
      say(`No PDF: ${error.data?.reason ?? errorText(error)}`);
    } finally {
      control.disabled = false;
      control.removeAttribute('aria-busy');
    }
  });
  return control;
}
