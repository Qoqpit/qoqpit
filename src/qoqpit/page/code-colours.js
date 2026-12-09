// The colours of code by its language, for the Files panel's text (file-view.js) and the
// code of the chat's answers and steps: highlight.js from vendor/highlight, loaded the first
// time a grammar is needed. Once a grammar is loaded, a block is coloured as it is drawn;
// a long one is drawn in parts of whole lines (`.code-part`, each laid out alone) and
// coloured by a worker (code-colour-worker.js), a part each frame, so that the page
// never waits on it. Colouring changes the colour of the words and nothing of their text
// or size, so a copy gives the code as written and the chat's height stays as it was drawn.

import { EMBEDDED, GRAMMARS, languageOf } from './files-model.js';

// The longest code coloured as it is drawn; a longer one goes to the worker.
const AT_ONCE = 20_000;
// The longest code coloured at all.
export const BLOCK_LIMIT = 2 * 1024 * 1024;
// The lines of a long block's part, as the worker colours them.
const PART_LINES = 100;

let core = null;
let loadedCore = null;
const grammars = new Map();
const ready = new Set();
let worker;
let asked = 0;
const answers = new Map();

// The words a fence names a language by that are no file's extension.
const FENCE_NAMES = {
  shell: 'bash', console: 'bash', 'c++': 'cpp', docker: 'dockerfile', golang: 'go', make: 'makefile',
  node: 'javascript', patch: 'diff', python3: 'python', toml: 'ini',
};

// The grammar of a block of code whose fence names `word` (`ts`, `python`, `sh`), or null.
export function grammarOf(word) {
  const name = String(word).toLowerCase();
  if (GRAMMARS.has(name)) return name;
  return FENCE_NAMES[name] ?? languageOf(`code.${name}`);
}

// The grammars `language` needs: those it embeds, then its own.
export function grammarsOf(language) {
  return [...(EMBEDDED[language] ?? []), language];
}

// highlight.js with the grammar of `language` and those it embeds registered.
export async function highlighter(language) {
  core ??= import('./vendor/highlight/core.js').then((module) => {
    loadedCore = module.default.newInstance();
    return loadedCore;
  });
  const hljs = await core;
  for (const name of grammarsOf(language)) {
    if (!grammars.has(name)) {
      grammars.set(name, import(`./vendor/highlight/languages/${name}.js`).then((module) => {
        hljs.registerLanguage(name, module.default);
        ready.add(name);
      }));
    }
    await grammars.get(name);
  }
  return hljs;
}

// highlight.js when it holds `language` already, else null.
function loaded(language) {
  return loadedCore !== null && grammarsOf(language).every((name) => ready.has(name)) ? loadedCore : null;
}

// highlight.js's HTML as elements: its spans with their classes, and text; anything else
// it could hold is kept as text.
export function coloured(html) {
  const template = document.createElement('template');
  template.innerHTML = html;
  for (const node of [...template.content.querySelectorAll('*')].reverse()) {
    const kept = node.localName === 'span' && [...node.classList].every((name) => /^[\w-]+$/.test(name));
    if (!kept) {
      node.replaceWith(...node.childNodes);
      continue;
    }
    for (const { name } of [...node.attributes]) if (name !== 'class') node.removeAttribute(name);
  }
  return template.content;
}

// Colours each block of code under `root` whose fence names a language highlight.js knows;
// the others stay plain. Gives back `root` at once.
export function colourCode(root) {
  for (const code of root.querySelectorAll('pre > code[class^="language-"]')) {
    colourText(code, grammarOf(/^language-(\S+)/.exec(code.className)[1]));
  }
  return root;
}

// Colours the text of `node`, an element holding text only, by `language`'s grammar: now
// when the grammar is loaded, else once it is, and by the worker when the text is long.
// Nothing is coloured for a null language, and a text changed meanwhile stays as it is.
export function colourText(node, language) {
  const text = node.textContent;
  if (language === null || node.dataset.language || text.length > BLOCK_LIMIT) return;
  if (text.length > AT_ONCE) {
    colourLong(node, text, language);
    return;
  }
  const paint = (hljs) => {
    if (node.textContent !== text || node.dataset.language) return;
    node.replaceChildren(coloured(hljs.highlight(text, { language, ignoreIllegals: true }).value));
    node.dataset.language = language;
  };
  const hljs = loaded(language);
  if (hljs !== null) paint(hljs);
  else highlighter(language).then(paint, () => {});
}

// A long block is split into its parts at once, as it is drawn, so that colouring a part
// later lays out that part alone.
function colourLong(node, text, language) {
  worker ??= startWorker();
  if (worker === null) return;
  const parts = linesIn(text, PART_LINES).map((lines) => {
    const part = document.createElement('span');
    part.className = 'code-part';
    part.textContent = lines;
    return part;
  });
  node.replaceChildren(...parts);
  node.dataset.language = language;
  asked += 1;
  answers.set(asked, (html) => {
    if (html.length === parts.length) putParts(parts, html);
  });
  worker.postMessage({ id: asked, text, language, grammars: grammarsOf(language), lines: PART_LINES });
}

// `text` in parts of `lines` lines, each but the last ending with its line break; a last
// part left empty is dropped.
export function linesIn(text, lines) {
  const found = [];
  let start = 0;
  let count = 0;
  for (let at = text.indexOf('\n'); at !== -1; at = text.indexOf('\n', at + 1)) {
    count += 1;
    if (count < lines) continue;
    found.push(text.slice(start, at + 1));
    start = at + 1;
    count = 0;
  }
  if (start < text.length || found.length === 0) found.push(text.slice(start));
  return found;
}

function startWorker() {
  try {
    const started = new Worker(new URL('./code-colour-worker.js', import.meta.url), { type: 'module' });
    started.addEventListener('message', ({ data }) => {
      const answer = answers.get(data.id);
      answers.delete(data.id);
      if (Array.isArray(data.parts)) answer?.(data.parts);
    });
    return started;
  } catch {
    return null;
  }
}

// Gives each part its colours, one each frame, so that a frame lays out one part only; a
// part whose text is not the coloured one's stays plain.
function putParts(parts, html) {
  let next = 0;
  const step = () => {
    const part = coloured(html[next]);
    if (parts[next].textContent === part.textContent) parts[next].replaceChildren(part);
    next += 1;
    if (next < parts.length) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
