// The worker that colours a long block of code for code-colours.js, away from the page: it
// loads highlight.js and the grammars it is told, colours the text, and gives the HTML back
// in the parts of whole lines the page drew the block in (`linesIn`), each closing the
// spans its last line break cuts through and the next opening them again, or
// `parts: null` when it could not.

let core = null;
const grammars = new Map();

async function highlighter(names) {
  core ??= import('./vendor/highlight/core.js').then((module) => module.default.newInstance());
  const hljs = await core;
  for (const name of names) {
    if (!grammars.has(name)) {
      grammars.set(name, import(`./vendor/highlight/languages/${name}.js`).then((module) => hljs.registerLanguage(name, module.default)));
    }
    await grammars.get(name);
  }
  return hljs;
}

// highlight.js's `html` in parts of `lines` lines; each part but the last ends with its
// line break, and a last part with no text is dropped.
export function parts(html, lines) {
  const found = [];
  const open = [];
  let part = '';
  let count = 0;
  for (const piece of html.split(/(<span[^>]*>|<\/span>|\n)/)) {
    if (piece === '\n') {
      count += 1;
      if (count < lines) {
        part += piece;
        continue;
      }
      found.push(part + '</span>'.repeat(open.length) + piece);
      part = open.join('');
      count = 0;
    } else {
      if (piece.startsWith('<span')) open.push(piece);
      else if (piece === '</span>') open.pop();
      part += piece;
    }
  }
  if (found.length === 0 || part.replace(/<[^>]*>/g, '') !== '') found.push(part);
  return found;
}

globalThis.addEventListener('message', async ({ data: { id, text, language, grammars: names, lines } }) => {
  try {
    const hljs = await highlighter(names);
    const html = hljs.highlight(text, { language, ignoreIllegals: true }).value;
    globalThis.postMessage({ id, parts: parts(html, lines) });
  } catch {
    globalThis.postMessage({ id, parts: null });
  }
});
