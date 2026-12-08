// The colours of code by its language, for the Files panel's text (file-view.js) and the
// blocks of code in the chat's answers: highlight.js from vendor/highlight, loaded the
// first time a grammar is needed. Colouring changes the colour of the words and nothing of
// their size, so the chat's height stays as it was drawn.

import { COLOUR_LIMIT, EMBEDDED, GRAMMARS, languageOf } from './files-model.js';

let core = null;
const grammars = new Map();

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

// highlight.js with the grammar of `language` and those it embeds registered.
export async function highlighter(language) {
  core ??= import('./vendor/highlight/core.js').then((module) => module.default.newInstance());
  const hljs = await core;
  for (const name of [...(EMBEDDED[language] ?? []), language]) {
    if (!grammars.has(name)) {
      grammars.set(name, import(`./vendor/highlight/languages/${name}.js`).then((module) => hljs.registerLanguage(name, module.default)));
    }
    await grammars.get(name);
  }
  return hljs;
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

// Colours each block of code under `root` whose fence names a language highlight.js knows,
// once its grammar is loaded; the others stay plain. Gives back `root` at once.
export function colourCode(root) {
  for (const code of root.querySelectorAll('pre > code[class^="language-"]')) {
    const language = grammarOf(/^language-(\S+)/.exec(code.className)[1]);
    const text = code.textContent;
    if (language === null || text.length > COLOUR_LIMIT || code.dataset.language) continue;
    highlighter(language).then((hljs) => {
      if (code.textContent !== text) return;
      code.replaceChildren(coloured(hljs.highlight(text, { language, ignoreIllegals: true }).value));
      code.dataset.language = language;
    }, () => {});
  }
  return root;
}
