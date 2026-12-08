// The New session form's Role, a select the page draws: none, or a kind of agent ready to
// start (`kernel.agentKinds.list`), each with its icon and a line on what it does, read
// each time the list opens; and the folder's error under its field when the form is sent
// without one. The functions above `NewSessionForm` hold its logic and know nothing of the
// page.

import { showFieldError } from './dialogs.js';
import { Menu } from './menu.js';
import { kindIcon } from './session-mark.js';

export const NO_ROLE = { id: '', name: 'None', description: "The agent with no role's instructions" };

// The roles offered: none first, then each kind ready to start, `chosen` (a kind's id, or
// '' for none) checked.
export function roleChoices(kinds, chosen) {
  const ready = kinds.filter((kind) => kind.state === 'ready');
  return [NO_ROLE, ...ready].map((kind) => ({
    kind,
    label: kind.name,
    description: kind.description ?? kind.use ?? null,
    current: kind.id === chosen,
  }));
}

export class NewSessionForm {
  constructor({ kernel, root }) {
    this.kernel = kernel;
    this.dialog = root.querySelector('#create-dialog');
    this.form = this.dialog.querySelector('form');
    this.button = this.form.querySelector('.role-select');
    this.kind = this.form.elements.kind;
    this.folder = this.form.elements.folder;
    this.kinds = [];
    this.menu = new Menu(this.dialog);
    this.show(NO_ROLE);
    this.button.addEventListener('click', () => this.open());
    // The role is off while the form is, as its other fields are while a start awaits.
    new MutationObserver(() => { this.button.disabled = this.kind.disabled; })
      .observe(this.kind, { attributes: true, attributeFilter: ['disabled'] });
    this.dialog.addEventListener('submit', (event) => this.checkFolder(event), true);
    this.folder.addEventListener('input', () => showFieldError(this.folder, null));
  }

  async open() {
    if (this.menu.open) return this.menu.close();
    try {
      ({ agentKinds: this.kinds } = await this.kernel.call('kernel.agentKinds.list'));
    } catch {
      // The roles last read are offered.
    }
    if (!this.dialog.open || this.button.disabled) return;
    const items = roleChoices(this.kinds, this.kind.value).map(({ kind, ...row }) => ({
      ...row,
      mark: kindIcon(kind.icon),
      action: () => {
        this.show(kind);
        this.button.focus();
      },
    }));
    this.menu.show({ anchor: this.button, label: 'Role', items, fit: true });
  }

  show(kind) {
    this.kind.value = kind.id;
    const name = document.createElement('span');
    name.className = 'select-name';
    name.textContent = kind.name;
    const about = document.createElement('span');
    about.className = 'select-sub';
    about.textContent = kind.description ?? kind.use ?? '';
    this.button.replaceChildren(kindIcon(kind.icon), name, about);
  }

  // A form sent without a folder says so under the field, before anything is asked of the
  // kernel; a start awaiting its result has its folder already.
  checkFolder(event) {
    if (this.folder.disabled || this.folder.value.trim() !== '') return;
    event.preventDefault();
    event.stopPropagation();
    showFieldError(this.folder, 'Enter a folder.');
    this.folder.focus();
  }
}
