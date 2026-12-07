// A note as the frame shows it: the agent's HTML in the note style, drawn with the page's
// tokens in its theme, with what changed since an earlier version marked. Agents write a
// note's content, not its look, so the style's rules have no weight (:where) and a note's
// own style wins. Blocks are matched by their text, and within a block that changed, the
// words within each table cell or other block. Nothing here touches the page; the
// content is parsed into a document of its own, which runs no script and loads nothing.

const BLOCKS = 'p,li,h1,h2,h3,h4,h5,h6,tr,pre,blockquote,dt,dd,figcaption,summary,caption';
const LIMIT = 4_000_000; // pairs of blocks or words compared at most; past it, nothing is marked
export const FRAME_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";

export const NOTE_STYLE = [
  ':where(html){background:var(--surface);color:var(--text);color-scheme:var(--note-scheme)}',
  ':where(body){margin:0;padding:var(--space-9) var(--space-9) 48px;max-width:var(--chat-width);font:var(--text-base)/1.6 var(--font-sans)}',
  ':where(h1){font-size:var(--text-title);line-height:1.25;margin:0 0 var(--space-6)}',
  ':where(h2){font-size:var(--text-xl);line-height:1.3;margin:var(--space-9) 0 var(--space-4);padding-bottom:var(--space-2);border-bottom:1px solid var(--line)}',
  ':where(h3){font-size:var(--text-lg);margin:var(--space-8) 0 var(--space-3)}',
  ':where(h4,h5,h6){font-size:var(--text-base);margin:var(--space-7) 0 var(--space-2)}',
  ':where(p,ul,ol,dl,table,pre,blockquote,figure,details){margin:0 0 var(--space-6)}',
  ':where(ul,ol){padding-left:1.4em}:where(li){margin:var(--space-1) 0}',
  ':where(a){color:var(--accent);text-decoration:none}:where(a:hover){text-decoration:underline}',
  ':where(code,kbd,samp){font:.9em var(--font-mono);background:var(--hover);padding:.1em .35em;border-radius:var(--radius-sm)}',
  ':where(pre){background:var(--surface-side);padding:var(--space-6) var(--space-7);border:1px solid var(--line);border-radius:var(--radius-group);overflow:auto;line-height:var(--leading)}',
  ':where(pre code){background:none;padding:0}',
  ':where(table){border-collapse:collapse;width:100%;font-size:var(--text-md)}',
  ':where(th,td){border:1px solid var(--line);padding:var(--space-3) var(--space-5);text-align:left;vertical-align:top}',
  ':where(th){background:var(--surface-side);font-weight:600}',
  ':where(blockquote){margin-left:0;padding:var(--space-1) var(--space-8);border-left:3px solid var(--line);color:var(--text-muted)}',
  ':where(hr){border:0;border-top:1px solid var(--line);margin:var(--space-9) 0}',
  ':where(img,svg){max-width:100%;height:auto}:where(svg:not([fill])){fill:currentColor}',
  ':where(figcaption,.muted){color:var(--text-muted);font-size:var(--text-md)}',
  ':where(.card){border:1px solid var(--line);border-radius:var(--radius-dialog);padding:var(--space-7) var(--space-8) var(--space-2);margin:0 0 var(--space-7);background:var(--surface-raised)}',
  ':where(.tag){display:inline-block;padding:0 .6em;border-radius:var(--radius-pill);background:var(--hover);color:var(--text-muted);font-size:var(--text-xs);font-weight:600;line-height:1.6}',
  ':where(.tag.done){color:var(--state-idle)}:where(.tag.work){color:var(--state-working)}',
  ':where(.tag.wait){color:var(--state-waiting)}:where(.tag.stop){color:var(--danger)}',
].join('');

export const MARK_STYLE = [
  'ins.q-ins{background:var(--note-added);text-decoration:none;border-radius:2px}',
  'del.q-del{background:var(--note-removed-surface);color:var(--note-removed);text-decoration:line-through;user-select:none}',
  '.q-added,.q-changed{background:var(--note-changed);box-shadow:-6px 0 0 var(--note-changed),-9px 0 0 var(--note-changed-edge);border-radius:0 var(--radius-sm) var(--radius-sm) 0}',
  ':is(th,td).q-changed{box-shadow:inset 3px 0 var(--note-changed-edge);border-radius:0}',
  '.q-removed{color:var(--note-removed);text-decoration:line-through;opacity:.7;user-select:none}',
].join('');

function normal(text) {
  return text.replace(/\s+/g, ' ').trim();
}

// The pairs of positions at which `a` and `b` hold the same item, in order, as many as
// can be; null when the two are too long to compare.
export function common(a, b) {
  const n = a.length;
  const m = b.length;
  if (n * m > LIMIT) return null;
  const table = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  const pairs = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      pairs.push([i, j]);
      i += 1;
      j += 1;
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      i += 1;
    } else {
      j += 1;
    }
  }
  return pairs;
}

// The runs between the pairs: what of `a` is gone and what of `b` came in its place.
function runs(pairs, n, m) {
  const found = [];
  let i = 0;
  let j = 0;
  for (const [a, b] of [...pairs, [n, m]]) {
    if (a > i || b > j) found.push({ gone: [i, a], came: [j, b] });
    i = a + 1;
    j = b + 1;
  }
  return found;
}

function leaves(root) {
  // Each row owns its descendants until the comparison reaches its individual cells.
  return [...root.querySelectorAll(BLOCKS)].filter((node) =>
    !root.contains(node.parentElement.closest('tr')) &&
    (node.localName === 'tr' || !node.querySelector(BLOCKS)));
}

function cellLayout(cell) {
  return `${cell.localName}:${cell.colSpan}:${cell.rowSpan}`;
}

function cellBlocks(cell) {
  const blocks = leaves(cell);
  if (!blocks.length || blocks.some((node) => node.localName === 'tr')) return blocks;
  const characters = (node) => node.textContent.replace(/\s/g, '').length;
  // Keep the block diff when these blocks account for all the text in the cell.
  return blocks.reduce((total, node) => total + characters(node), 0) === characters(cell) ? blocks : [];
}

function cellKey(cell) {
  const blocks = cellBlocks(cell);
  const text = blocks.length ? readText(cell, blocks).text : cell.textContent;
  return [cellLayout(cell), normal(text), blocks.map(blockValue)];
}

function blockValue(node) {
  return node.localName === 'tr'
    ? [...node.cells].map(cellKey)
    : normal(node.textContent);
}

function blockKey(node) {
  return JSON.stringify(blockValue(node));
}

function markCell(cell, previous) {
  const now = cellBlocks(cell);
  const was = cellBlocks(previous);
  if (now.length && was.length) {
    const textChanged = markWords(cell, normal(readText(previous, was).text), now);
    return markBlocks(cell, now, was) > 0 || textChanged;
  }
  return markWords(cell, normal(previous.textContent));
}

function markBlock(node, previous) {
  if (node.localName !== 'tr') return markWords(node, normal(previous.textContent));
  const now = [...node.cells];
  const was = previous.cells;
  // When the grid changed, mark the row without guessing which columns correspond.
  if (!was || now.length !== was.length ||
    now.some((cell, index) => cellLayout(cell) !== cellLayout(was[index]))) {
    node.classList.add('q-changed');
    return true;
  }
  let changed = false;
  for (const [index, cell] of now.entries()) {
    if (markCell(cell, was[index])) changed = true;
  }
  return changed;
}

function words(text) {
  return [...text.matchAll(/\S+/g)].map((match) => ({ word: match[0], from: match.index, to: match.index + match[0].length }));
}

function readText(block, excluded) {
  const skip = new Set(excluded);
  const walker = block.ownerDocument.createTreeWalker(
    block, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (skip.has(node)) return NodeFilter.FILTER_REJECT;
        return node.nodeType === Node.TEXT_NODE ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
      },
    },
  );
  const nodes = [];
  let text = '';
  while (walker.nextNode()) {
    nodes.push({ node: walker.currentNode, at: text.length });
    text += walker.currentNode.data;
  }
  return { nodes, text };
}

// Mark the words of `block` that are not in `before`, and put back those gone, struck out.
// Whether anything in it changed.
export function markWords(block, before, excluded = []) {
  const doc = block.ownerDocument;
  const { nodes, text } = readText(block, excluded);
  const now = words(text);
  const was = words(before);
  const pairs = common(was.map((each) => each.word), now.map((each) => each.word));
  if (pairs !== null && pairs.length === now.length && pairs.length === was.length) return false;
  block.classList.add('q-changed');
  if (pairs === null) return true;
  if (nodes.length === 0) {
    const empty = doc.createTextNode('');
    block.append(empty);
    nodes.push({ node: empty, at: 0 });
  }
  const edits = runs(pairs, was.length, now.length).reverse();
  for (const { gone, came } of edits) {
    if (came[1] > came[0]) wrap(nodes, now[came[0]].from, now[came[1] - 1].to);
    if (gone[1] > gone[0]) {
      const at = came[0] < now.length ? now[came[0]].from : text.length;
      strike(nodes, at, was.slice(gone[0], gone[1]).map((each) => each.word).join(' '));
    }
  }
  return true;
}

function wrap(nodes, from, to) {
  for (const { node, at } of [...nodes].reverse()) {
    const start = Math.max(from, at) - at;
    const end = Math.min(to, at + node.data.length) - at;
    if (end <= start || node.data.slice(start, end).trim() === '') continue;
    const range = node.ownerDocument.createRange();
    range.setStart(node, start);
    range.setEnd(node, end);
    const mark = node.ownerDocument.createElement('ins');
    mark.className = 'q-ins';
    range.surroundContents(mark);
  }
}

function strike(nodes, offset, gone) {
  const { node, at } = nodes.findLast((each) => each.at <= offset) ?? nodes[0];
  const mark = node.ownerDocument.createElement('del');
  mark.className = 'q-del';
  mark.textContent = `${gone} `;
  const rest = node.splitText(Math.min(Math.max(offset - at, 0), node.data.length));
  rest.before(mark);
}

// Mark in `doc` what changed since `previous`: blocks added, blocks changed with their words,
// and blocks gone, put back struck out. The number of blocks marked.
export function markChanges(doc, previous) {
  return markBlocks(doc.body, leaves(doc.body), leaves(previous.body));
}

function markBlocks(root, now, was) {
  const pairs = common(was.map(blockKey), now.map(blockKey));
  if (pairs === null) return 0;
  let marked = 0;
  for (const { gone, came } of runs(pairs, was.length, now.length)) {
    const removed = was.slice(...gone);
    const added = now.slice(...came);
    added.forEach((node, index) => {
      if (index < removed.length) {
        if (markBlock(node, removed[index])) marked += 1;
      } else {
        node.classList.add('q-added');
        marked += 1;
      }
    });
    for (const node of removed.slice(added.length)) {
      const copy = root.ownerDocument.importNode(node, true);
      copy.classList.add('q-removed');
      if (came[1] < now.length) now[came[1]].before(copy);
      else if (now.length > 0) now[now.length - 1].after(copy);
      else root.append(copy);
      marked += 1;
    }
  }
  return marked;
}

function styleOf(doc, text) {
  const style = doc.createElement('style');
  style.textContent = text;
  return style;
}

// The frame's document: `content` in the note style, with the page's `tokens` of its
// `theme`, and, given an earlier version's content, what changed since marked.
export function noteDocument(content, { previous = null, theme = 'light', tokens = {} } = {}) {
  const parser = new DOMParser();
  const doc = parser.parseFromString(content, 'text/html');
  const policy = doc.createElement('meta');
  policy.httpEquiv = 'Content-Security-Policy';
  policy.content = FRAME_POLICY;
  const values = Object.entries(tokens).map(([name, value]) => `${name}:${value};`).join('');
  const root = `:root{${values}--note-scheme:${theme === 'dark' ? 'dark' : 'light'}}`;
  doc.head.prepend(policy, styleOf(doc, root + NOTE_STYLE));
  doc.documentElement.dataset.theme = theme;
  for (const link of doc.querySelectorAll('a[href]:not([href^="#"])')) {
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
  }
  let marked = 0;
  if (previous !== null && previous !== content) {
    marked = markChanges(doc, parser.parseFromString(previous, 'text/html'));
    if (marked > 0) doc.head.append(styleOf(doc, MARK_STYLE));
  }
  return { html: `<!doctype html>${doc.documentElement.outerHTML}`, marked };
}
