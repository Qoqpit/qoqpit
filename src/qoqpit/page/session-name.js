// Renaming a session in place, in its row or in the header: its name becomes a field,
// Enter keeps the new name, Escape leaves the old one, and an empty name is refused. The
// kernel tells every open page the new name through `kernel.sessions.changed`, or for a
// plain terminal (plain-terminals.js) `kernel.plainTerminals.changed`.

export const NAME_LIMIT = 200;
export const EMPTY_NAME = 'A session needs a name';

// What a rename asks of the kernel: `name`, the name to keep, null when it did not change,
// or `refused`, the reason it cannot be kept.
export function renaming(value, current) {
  const name = value.trim();
  if (name === '') return { refused: EMPTY_NAME };
  return { name: name === current ? null : name };
}

// One field, open for one session at a time. The part that owns it draws `input` in place
// of the session's name while `id` is that session's, inside `keep`, which keeps the
// field's focus and the text being written when the drawing moves it; `redraw` asks it to.
export class NameField {
  constructor({ kernel, redraw, describe = (error) => error.message }) {
    this.kernel = kernel;
    this.redraw = redraw;
    this.describe = describe;
    this.id = null;
    this.moving = false;
    this.input = document.createElement('input');
    this.input.className = 'rename';
    this.input.maxLength = NAME_LIMIT;
    this.input.autocomplete = 'off';
    this.input.spellcheck = false;
    this.input.addEventListener('keydown', (event) => this.key(event));
    this.input.addEventListener('input', () => this.refuse(null));
    this.input.addEventListener('blur', () => this.moving || this.finish(true, false));
  }

  open(session, value = session.name, reason = null) {
    this.id = session.id;
    this.name = session.name;
    this.method = session.plain ? 'kernel.plainTerminals.rename' : 'kernel.sessions.rename';
    this.input.value = value;
    this.input.setAttribute('aria-label', `New name for ${session.name}`);
    this.refuse(reason);
    this.keep(() => this.redraw());
    this.input.focus();
    if (reason === null) this.input.select();
  }

  keep(draw) {
    const focused = document.activeElement === this.input;
    const { selectionStart, selectionEnd } = this.input;
    this.moving = true;
    try {
      draw();
    } finally {
      this.moving = false;
    }
    if (focused && this.input.isConnected) {
      this.input.focus();
      this.input.setSelectionRange(selectionStart, selectionEnd);
    }
  }

  key(event) {
    event.stopPropagation();
    if (event.code === 'Enter' || event.code === 'NumpadEnter') {
      event.preventDefault();
      this.finish(true, true);
    } else if (event.code === 'Escape') {
      event.preventDefault();
      this.finish(false, true);
    }
  }

  // Keep the name written, or leave the old one. Leaving the field keeps a new name and
  // drops an empty one; Enter on an empty name keeps the field open and says why.
  async finish(keep, stay) {
    if (this.id === null) return;
    const value = this.input.value;
    const wanted = renaming(value, this.name);
    if (keep && wanted.refused && stay) {
      this.refuse(wanted.refused);
      return;
    }
    const { method } = this;
    const session = { id: this.id, name: this.name, plain: method === 'kernel.plainTerminals.rename' };
    this.close();
    if (!keep || !wanted.name) return;
    try {
      await this.kernel.call(method, { id: session.id, name: wanted.name });
    } catch (error) {
      if (this.id === null) this.open(session, value, this.describe(error));
    }
  }

  refuse(reason) {
    this.input.toggleAttribute('aria-invalid', reason !== null);
    this.input.title = reason ?? '';
    this.input.placeholder = reason ?? '';
  }

  // Close the field without keeping anything, as when its session is no longer shown.
  close() {
    if (this.id === null) return;
    this.id = null;
    this.keep(() => this.redraw());
  }
}
