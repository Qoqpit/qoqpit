// A session's mark, as the cockpit draws it: the icon of its kind of agent with its harness's
// own mark on the corner, or for a session whose kind names no icon its harness's mark
// alone, and a frame around the harness's mark when it runs in PRoot. A kind names its icon
// from the set here; a harness's mark is the drawing its plugin gives, else the letters of
// the harness's name on the corner of the plain icon. A plain terminal (plain-terminals.js)
// has a mark of its own, with no harness. The functions above `sessionMark` hold its logic
// and know nothing of the page.

const SVG = 'http://www.w3.org/2000/svg';

// The kinds' icons, by the name a kind gives in its file: line drawings on a 24-unit grid.
export const KIND_ICONS = {
  assistant: ['M12 4c.6 4.2 2.6 6.4 7 8-4.4 1.6-6.4 3.8-7 8-.6-4.2-2.6-6.4-7-8 4.4-1.6 6.4-3.8 7-8z'],
  book: ['M5 5.5A2.5 2.5 0 0 1 7.5 3H19v13H7.5A2.5 2.5 0 0 0 5 18.5z', 'M5 18.5A2.5 2.5 0 0 0 7.5 21H19v-5'],
  brain: ['M12 6a3 3 0 0 0-5.9-.8A3.5 3.5 0 0 0 4 11a3.5 3.5 0 0 0 1.8 6A3 3 0 0 0 12 18z', 'M12 6a3 3 0 0 1 5.9-.8A3.5 3.5 0 0 1 20 11a3.5 3.5 0 0 1-1.8 6A3 3 0 0 1 12 18', 'M9 10.5a3 3 0 0 0 3-2.5', 'M15 14a3 3 0 0 0-3 2'],
  chart: ['M4 20h16', 'M7 16v-5', 'M12 16V6', 'M17 16v-8'],
  chat: ['M4 5h16v11H10l-6 4z'],
  code: ['M9 7l-5 5 5 5', 'M15 7l5 5-5 5'],
  eye: ['M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z', 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z'],
  plan: ['M9 6h11', 'M9 12h11', 'M9 18h11', 'M4 6h1', 'M4 12h1', 'M4 18h1'],
  review: ['M14 3H6v18h12V7z', 'M14 3v4h4', 'M9 14l2 2 4-4'],
  search: ['M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z', 'M20 20l-4-4'],
  shield: ['M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z'],
  test: ['M9 3h6', 'M10 3v6l-5.6 9.6A1.6 1.6 0 0 0 5.8 21h12.4a1.6 1.6 0 0 0 1.4-2.4L14 9V3', 'M7.5 15h9'],
  wrench: ['M19.8 7.7A5 5 0 1 1 16.3 4.2l-1.8 1.8 3.5 3.5z', 'M11.5 12.5l-7 7'],
  write: ['M12 20h8', 'M16 4.5a2.1 2.1 0 0 1 3 3L8 18.5l-4 1 1-4z'],
};
// A session without a kind, or whose kind names no icon of the set: an agent at a prompt.
export const PLAIN = 'plain';
const PLAIN_PATHS = ['M4 6l5 5-5 5', 'M11 16h5'];
export const PROOT = 'Runs in PRoot with separate user settings';
// A plain terminal, which runs a shell and no agent: a terminal window.
export const TERMINAL = 'terminal';
export const TERMINAL_WORDS = 'Plain terminal, no agent';
const TERMINAL_PATHS = ['M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z', 'M7 9l3 3-3 3', 'M13 15h4'];

// The letters a harness without a mark of its own is marked with: the first letter of
// each of the first two words of its name.
export function markLetters(name) {
  const words = name.trim().split(/\s+/).filter((word) => word);
  const letters = words.slice(0, 2).map((word) => Array.from(word)[0].toLocaleUpperCase());
  return letters.join('') || '?';
}

// What the mark of `session` shows, from the names and marks the kernel gave: `names`
// has `harnesses` (id to name), and may have `marks` (harness id to the address of its
// plugin's mark, or null) and `kinds` (id to { name, icon }).
export function markOf(session, names) {
  if (session.plain) return { kind: TERMINAL_WORDS, icon: TERMINAL, harness: null, drawing: null, letters: '', proot: false };
  const kind = session.kind ? names.kinds?.get(session.kind) ?? null : null;
  const harness = names.harnesses.get(session.harness) ?? session.harness;
  return {
    kind: kind?.name ?? session.kind ?? null,
    icon: Object.hasOwn(KIND_ICONS, kind?.icon ?? '') ? kind.icon : PLAIN,
    harness,
    drawing: names.marks?.get(session.harness) ?? null,
    letters: markLetters(harness),
    proot: session.runInProot === true,
  };
}

// The mark in words, one line each: its kind, its harness, and PRoot.
export function markWords(mark) {
  return [mark.kind, mark.harness, mark.proot ? PROOT : null].filter((line) => line);
}

// The mark's words among a row's facts, for a screen reader only: the mark shows them.
export function markFacts(mark) {
  const facts = [['kind', mark.kind], ['harness', mark.harness], ['proot-words', mark.proot ? PROOT : null]];
  return facts.filter(([, text]) => text).map(([name, text]) => {
    const fact = document.createElement('span');
    fact.className = `${name} visually-hidden`;
    fact.textContent = text;
    return fact;
  });
}

function drawing(paths) {
  const svg = document.createElementNS(SVG, 'svg');
  for (const [name, value] of Object.entries({ viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' })) {
    svg.setAttribute(name, value);
  }
  for (const d of paths) {
    const path = document.createElementNS(SVG, 'path');
    path.setAttribute('d', d);
    svg.append(path);
  }
  return svg;
}

// A kind's icon by itself, as the New session form's Role shows it: the plain one for a kind
// that names none of the set, or for no kind.
export function kindIcon(name) {
  const svg = drawing(Object.hasOwn(KIND_ICONS, name ?? '') ? KIND_ICONS[name] : PLAIN_PATHS);
  svg.setAttribute('aria-hidden', 'true');
  return svg;
}

// A harness's drawing, from the address of its plugin's mark, in the colour of the text.
export function harnessDrawing(address) {
  const picture = document.createElement('span');
  picture.className = 'harness-drawing';
  picture.style.maskImage = `url(${JSON.stringify(address)})`;
  return picture;
}

// The mark drawn: its words are its tooltip, and the page gives them to a screen reader
// beside it, as the row's facts or the bar's label.
export function sessionMark(mark) {
  const node = document.createElement('span');
  node.className = 'session-mark';
  node.setAttribute('aria-hidden', 'true');
  node.dataset.icon = mark.icon;
  node.classList.toggle('proot', mark.proot);
  node.title = markWords(mark).join('\n');
  if (mark.icon === PLAIN && mark.drawing !== null) {
    node.classList.add('agent-only');
    node.append(harnessDrawing(mark.drawing));
    return node;
  }
  const paths = { [PLAIN]: PLAIN_PATHS, [TERMINAL]: TERMINAL_PATHS }[mark.icon] ?? KIND_ICONS[mark.icon];
  node.append(drawing(paths));
  if (mark.harness === null) return node;
  const corner = document.createElement('span');
  corner.className = 'harness-mark';
  if (mark.drawing === null) {
    corner.classList.add('letters');
    corner.textContent = mark.letters;
  } else {
    corner.append(harnessDrawing(mark.drawing));
  }
  node.append(corner);
  return node;
}
