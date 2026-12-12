// The New session form's Kind of agent, a select the page draws: none, or a kind of agent
// ready to start (`kernel.agentKinds.list`), each with its icon and a line on what it does,
// read each time the list opens; a kind that names its harness chooses that agent's card,
// which the person may change again. Also the folder's error under its field when the form
// is sent without one, the full path a relative folder or one under `~` starts in, taken from
// the place's home folder, in the help under the field, and the warning sign of the banner
// that says a start was refused.
// The functions above `NewSessionForm` hold its logic and know nothing of the page.

import { showFieldError } from './dialogs.js';
import { icon } from './icons.js';
import { Menu } from './menu.js';
import { kindIcon } from './session-mark.js';

export const NO_KIND = { id: '', name: 'None', description: 'No role instructions' };

// The kinds offered: none first, then each kind ready to start, `chosen` (a kind's id, or
// '' for none) checked.
export function kindChoices(kinds, chosen) {
  const ready = kinds.filter((kind) => kind.state === 'ready');
  return [NO_KIND, ...ready].map((kind) => ({
    kind,
    label: kind.name,
    description: kind.description ?? kind.use ?? null,
    current: kind.id === chosen,
  }));
}

// The name a session starts with: the typed one after its kind's, or as typed when there
// is no kind; none when nothing is typed, so the kernel names the session.
export function sessionName(kind, typed) {
  const name = typed.trim();
  return name && kind ? `${kind}: ${name}` : name;
}

// The agent card a kind chooses: its own harness while that card is offered, else none.
export function kindHarness(kind, offered) {
  return kind.harness && offered.includes(kind.harness) ? kind.harness : null;
}

// The help under the Folder field: where a session starts when the folder sent (`typed`) is
// not the full path the kernel gives for it (`full`), else the field's own help (`plain`).
export function folderHelp(typed, full, plain) {
  return full && full !== typed.trim() ? `Starts in ${full}` : plain;
}

// Show that help in the form; without a full path, the field's own help again.
export function showFolderHelp(form, typed = '', full = null) {
  const help = form.querySelector('#folder-help');
  help.dataset.plain ??= help.textContent;
  help.textContent = folderHelp(typed, full, help.dataset.plain);
}

export class NewSessionForm {
  constructor({ kernel, root }) {
    this.kernel = kernel;
    this.dialog = root.querySelector('#create-dialog');
    this.form = this.dialog.querySelector('form');
    this.button = this.form.querySelector('.kind-select');
    this.kind = this.form.elements.kind;
    this.folder = this.form.elements.folder;
    this.kinds = [];
    this.menu = new Menu(this.dialog);
    this.show(NO_KIND);
    this.form.querySelector('.start-error').prepend(icon('warning'));
    this.button.addEventListener('click', () => this.open());
    // The kind is off while the form is, as its other fields are while a start awaits.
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
      // The kinds last read are offered.
    }
    if (!this.dialog.open || this.button.disabled) return;
    const items = kindChoices(this.kinds, this.kind.value).map(({ kind, ...row }) => ({
      ...row,
      mark: kindIcon(kind.icon),
      action: () => {
        this.show(kind);
        this.chooseHarness(kind);
        this.button.focus();
      },
    }));
    this.menu.show({ anchor: this.button, label: 'Kind of agent', items, fit: true });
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

  // Check the card of the kind's own harness, and let the form read that agent's models.
  chooseHarness(kind) {
    const cards = [...this.form.querySelectorAll('[name="harness"]')];
    const harness = kindHarness(kind, cards.filter((card) => !card.disabled).map((card) => card.value));
    const card = cards.find((each) => each.value === harness);
    if (!card || card.checked) return;
    card.checked = true;
    card.dispatchEvent(new Event('change', { bubbles: true }));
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
