// The page's keyboard shortcuts: the one table of what each key does, matched by the key's
// place on the keyboard (`event.code`), so that a key works on every layout, and named as
// the keyboard in use shows it. On a Mac a place key goes with ⌘, elsewhere with Control;
// the other keys go with Option or Alt. Option or Alt with P, O, T, D, Y, B and F belongs
// to the agents' terminals, with I, E, U, N and the backquote it is a dead key on a Mac,
// and with A, C, E, L, N, O, S, X and Z it types a Polish letter, so none of them is used,
// but for F, the cockpit's key of Focus mode, which acts only outside the terminal and
// has a second key that acts in it too; nor Control with a letter, which a terminal and
// the browser need.

export const SECTION = 'Section';

// Each entry: its id, what it does, its keys ({ mods: 'mod', 'alt' or '', code, last,
// terminal }), and a note. `last` makes a run of keys, from `code` to `last`, told by their
// place; `terminal: false` leaves a key to the terminal while it has the focus.
export const SHORTCUTS = [
  {
    title: 'Anywhere',
    note: 'Not while typing in a field other than the message field or the terminal, nor while a window is open.',
    entries: [
      { id: 'place', label: 'Go to the session at that place in the list', keys: [{ mods: 'mod', code: 'Digit1', last: 'Digit9' }], note: 'Hold the key to see the places.' },
      { id: 'next', label: 'Next view of the session', keys: [{ mods: 'alt', code: 'KeyV' }] },
      { id: 'chat', label: 'Chat view', keys: [{ mods: 'alt', code: 'KeyH' }] },
      { id: 'terminal', label: 'Terminal view', keys: [{ mods: 'alt', code: 'KeyG' }] },
      { id: 'both', label: 'Chat and terminal view', keys: [{ mods: 'alt', code: 'KeyJ' }] },
      { id: 'note', label: 'Chat and note view', keys: [{ mods: 'alt', code: 'KeyM' }] },
      { id: 'tab', label: 'Go to the terminal tab at that place', keys: [{ mods: 'alt', code: 'Digit1', last: 'Digit9' }], note: 'While the terminal view shows a session\'s terminals as tabs.' },
      { id: 'box', label: 'Go to the message field', keys: [{ mods: 'alt', code: 'KeyK' }] },
      { id: 'files', label: 'Open a file of the session\'s folder', keys: [{ mods: 'alt', code: 'KeyQ' }], note: 'Opens Files with the keyboard in its Open a file… field.' },
      { id: 'alone', label: 'Show the session alone, without the sidebar, or the sidebar again', keys: [{ mods: 'alt', code: 'Backslash' }] },
      { id: 'full', label: 'Show the terminal alone, full, or everything again', keys: [{ mods: 'alt', code: 'Digit0' }] },
      { id: 'focus', label: 'Focus mode: the session alone on the full screen, or everything again', keys: [{ mods: 'alt', code: 'KeyF', terminal: false }, { mods: 'alt', code: 'Quote' }], note: 'The first key not in the terminal, where it is the agent\'s. Esc leaves it too.' },
      { id: 'create', label: 'New session', keys: [{ mods: 'alt', code: 'Equal' }] },
      { id: 'settings', label: 'Open or close Settings', keys: [{ mods: 'alt', code: 'Comma' }] },
      { id: 'shortcuts', label: 'Show the keyboard shortcuts', keys: [{ mods: 'alt', code: 'Slash' }] },
    ],
  },
  {
    title: 'Voice',
    note: 'In the message field too; in the terminal only with Option or Alt.',
    entries: [
      { id: 'talk', label: 'Start or end the conversation with the session', keys: [{ mods: 'alt', code: 'KeyR' }, { mods: 'alt', code: SECTION }] },
      { id: 'read', label: 'Read the last answer aloud, or stop reading', keys: [{ mods: 'alt', code: 'KeyW' }] },
      { id: 'dictate', label: 'Dictate into the message field, or stop', keys: [{ mods: '', code: SECTION }] },
    ],
  },
  {
    title: 'Message field',
    note: '',
    entries: [
      { id: null, label: 'Send the message', keys: [{ mods: '', code: 'Enter' }] },
      { id: null, label: 'New line', keys: [{ mods: 'shift', code: 'Enter' }] },
      { id: null, label: 'Stop the agent', keys: [{ mods: '', code: 'Escape' }] },
      { id: null, label: 'Earlier messages you sent', keys: [{ mods: '', code: 'ArrowUp' }, { mods: '', code: 'ArrowDown' }] },
      { id: null, label: 'Jump to the newest message', keys: [{ mods: 'alt', code: 'ArrowDown' }] },
    ],
  },
  {
    title: 'Selected text in the chat',
    note: 'While the actions show beside text selected in a message.',
    entries: [
      { id: null, label: 'Go to the actions for the selected text', keys: [{ mods: '', code: 'Tab' }] },
      { id: null, label: 'Hide the actions', keys: [{ mods: '', code: 'Escape' }] },
    ],
  },
  {
    title: 'Terminal',
    note: 'Text selected by dragging is copied when the drag ends, unless that is turned off in General.',
    entries: [
      { id: null, label: 'Open the link under the pointer in a new tab', keys: [{ mods: 'mod', code: 'Click' }] },
      { id: null, label: 'Select where the program in the terminal takes the mouse', keys: [{ mods: 'select', code: 'Drag' }] },
    ],
  },
];

const ENTRIES = SHORTCUTS.flatMap((group) => group.entries).filter((entry) => entry.id !== null);
const NAMES = { Click: 'click', Drag: 'drag', Equal: '=', Comma: ',', Slash: '/', Backslash: '\\', Quote: "'", Enter: 'Enter', Escape: 'Esc', ArrowUp: '↑', ArrowDown: '↓', [SECTION]: '§' };
// `select` is the key that makes a drag select where a program takes the mouse.
const SIGNS = { mac: { mod: '⌘', alt: '⌥', shift: '⇧', select: '⌥' }, other: { mod: 'Ctrl+', alt: 'Alt+', shift: 'Shift+', select: 'Shift+' } };
const ARIA = { mac: { mod: 'Meta', alt: 'Alt', shift: 'Shift' }, other: { mod: 'Control', alt: 'Alt', shift: 'Shift' } };

export function isMac(nav = navigator) {
  return /Mac|iPhone|iPad/.test(nav.userAgentData?.platform ?? nav.platform);
}

let mac = isMac();
let layout = new Map();

// The keyboard in use, for the names of keys: whether it is a Mac's, and what each key
// types on its layout, where the browser tells it.
export function useKeyboard(onMac, map) {
  mac = onMac;
  layout = map ?? new Map();
}

export function readLayout(nav = navigator) {
  const reading = nav.keyboard?.getLayoutMap?.();
  return reading ? reading.then((map) => new Map(map), () => null) : Promise.resolve(null);
}

// The § key: where a Mac's browser tells it by its place (IntlBackslash), and elsewhere
// by what it types, which is all a keyboard without it can say.
function sameKey(code, event) {
  if (code !== SECTION) return event.code === code;
  return event.key === '§' || event.key === '±' || (mac && event.code === 'IntlBackslash');
}

function digits(spec) {
  const first = Number(spec.code.slice(-1));
  const last = Number(spec.last.slice(-1));
  return Array.from({ length: last - first + 1 }, (_, i) => `Digit${first + i}`);
}

function held(spec, event) {
  const mod = mac ? event.metaKey : event.ctrlKey;
  const other = mac ? event.ctrlKey : event.metaKey;
  return !other && mod === (spec.mods === 'mod') && event.altKey === (spec.mods === 'alt') && event.shiftKey === (spec.mods === 'shift');
}

// The shortcut a key press is, { id, place }, or null.
export function shortcutOf(event) {
  if (event.type !== 'keydown' || event.isComposing || event.keyCode === 229) return null;
  for (const entry of ENTRIES) {
    for (const spec of entry.keys) {
      if (!held(spec, event)) continue;
      if (spec.last !== undefined) {
        const place = digits(spec).indexOf(event.code);
        if (place >= 0) return { id: entry.id, place: place + 1, plain: false };
      } else if (sameKey(spec.code, event)) {
        const shortcut = { id: entry.id, place: null, plain: spec.mods === '' };
        return spec.terminal === false ? { ...shortcut, terminal: false } : shortcut;
      }
    }
  }
  return null;
}

// Whether a shortcut acts where the key was pressed: on the page, in the message field
// (`box`), in the terminal, where only keys with a modifier act and not those left to it,
// in another field, where none does, or with the settings window or another window open.
export function actsIn(shortcut, where) {
  if (where === 'page' || where === 'box') return true;
  if (where === 'terminal') return !shortcut.plain && shortcut.terminal !== false;
  if (where === 'settings') return shortcut.id === 'settings' || shortcut.id === 'shortcuts';
  return false;
}

// The key that shows the places while it is held: ⌘ on a Mac, Control elsewhere.
export function placeModifier(event) {
  return mac ? event.key === 'Meta' : event.key === 'Control';
}

export function placeHeld(event) {
  return mac ? event.metaKey : event.ctrlKey;
}

function keyName(code) {
  const typed = layout.get(code);
  if (typed && typed.trim()) return typed.length === 1 ? typed.toUpperCase() : typed;
  return NAMES[code] ?? code.replace(/^(Key|Digit)/, '');
}

// A key as the keyboard in use shows it: ⌥H on a Mac, Alt+H elsewhere.
export function keyLabel(spec) {
  const sign = spec.mods ? SIGNS[mac ? 'mac' : 'other'][spec.mods] : '';
  const name = spec.last === undefined ? keyName(spec.code) : `${keyName(spec.code)}…${keyName(spec.last)}`;
  return sign + name;
}

// The keys of a shortcut one by one, each in its own key cap: ⌥ and H, or Alt and H.
export function keyParts(spec) {
  const sign = spec.mods ? SIGNS[mac ? 'mac' : 'other'][spec.mods].replace(/\+$/, '') : '';
  const name = spec.last === undefined ? keyName(spec.code) : `${keyName(spec.code)}…${keyName(spec.last)}`;
  return sign ? [sign, name] : [name];
}

// The keys of a shortcut, as the table gives them.
export function keysOf(id) {
  return ENTRIES.find((entry) => entry.id === id)?.keys ?? [];
}

// The keys of a shortcut, as a tooltip names them.
export function keysText(id) {
  return keysOf(id).map(keyLabel).join(' or ');
}

// `text` with its shortcut, as a control's tooltip says it: `Chat (⌥H)`.
export function withKeys(text, id) {
  const keys = keysText(id);
  return keys ? `${text} (${keys})` : text;
}

// A key for `aria-keyshortcuts`; a place key with its place.
export function ariaKeys(id, place = null) {
  return keysOf(id).map((spec) => {
    const sign = spec.mods ? `${ARIA[mac ? 'mac' : 'other'][spec.mods]}+` : '';
    return sign + (place === null ? keyName(spec.code) : String(place));
  }).join(' ');
}

// A control's tooltip with its shortcut, and the shortcut for a screen reader.
export function hint(node, text, id) {
  node.title = withKeys(text, id);
  const keys = ariaKeys(id);
  if (keys) node.setAttribute('aria-keyshortcuts', keys);
  else node.removeAttribute('aria-keyshortcuts');
}

// A session's row at `index` in the list: its place key in its tooltip, and the small
// number shown by its name while the key is held. Only the first nine have one.
export function markPlace(button, index) {
  if (index >= 9) return;
  const place = index + 1;
  const sign = SIGNS[mac ? 'mac' : 'other'].mod;
  button.title = `${button.title}${button.title ? ' ' : ''}(${sign}${place})`;
  button.setAttribute('aria-keyshortcuts', ariaKeys('place', place));
  const number = document.createElement('span');
  number.className = 'place-key';
  number.setAttribute('aria-hidden', 'true');
  number.textContent = String(place);
  button.append(number);
}

// The view after `current` among the ids of those a session has, round to the first.
export function nextView(ids, current) {
  return ids[(ids.indexOf(current) + 1) % ids.length] ?? null;
}

// The agent's last answer in a conversation's events, or null.
export function lastAnswer(events) {
  return events.findLast((event) => event.kind === 'message' && event.sender?.kind === 'agent' && !event.waiting) ?? null;
}
