// An agent's words as formatted Markdown. marked turns them into HTML, with raw HTML and
// pictures kept as text; the result is then cleaned to the tags and attributes listed
// here, so that nothing in a message runs, loads or styles itself on the page.

import { Marked } from './vendor/marked.js';

// An answer's blocks of code are coloured once drawn, each drawing anew (code-colours.js).
export { colourCode } from './code-colours.js';

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ESCAPES[c]);

const marked = new Marked({
  gfm: true,
  renderer: {
    html: ({ text, block }) => (block ? `<p>${escapeHtml(text.trim())}</p>\n` : escapeHtml(text)),
    image: ({ text, href }) => escapeHtml(text || href),
  },
});

// The tags kept, each with the attributes it keeps; any other tag is taken off and its
// text kept, except those whose content is never text.
const ALLOWED = {
  a: ['href', 'title'],
  blockquote: [], br: [], code: ['class'], del: [], em: [], hr: [], li: [], ol: ['start'],
  p: [], pre: [], strong: [], ul: [],
  h1: [], h2: [], h3: [], h4: [], h5: [], h6: [],
  table: [], thead: [], tbody: [], tr: [], th: ['align'], td: ['align'],
  input: ['type', 'checked', 'disabled'],
};
const DROPPED = new Set(['script', 'style', 'iframe', 'object', 'embed', 'svg', 'math', 'template', 'noscript', 'textarea', 'select']);
const SAFE_LINK = /^(https?:|mailto:)/i;

export function clean(html) {
  const template = document.createElement('template');
  template.innerHTML = html;
  cleanChildren(template.content);
  return template.content;
}

function cleanChildren(parent) {
  for (const node of [...parent.childNodes]) {
    if (node.nodeType === Node.ELEMENT_NODE) cleanElement(node);
    else if (node.nodeType !== Node.TEXT_NODE) node.remove();
  }
}

function cleanElement(node) {
  const tag = node.localName;
  if (DROPPED.has(tag)) {
    node.remove();
    return;
  }
  cleanChildren(node);
  if (!(tag in ALLOWED) || (tag === 'input' && node.getAttribute('type') !== 'checkbox')) {
    node.replaceWith(...node.childNodes);
    return;
  }
  for (const { name } of [...node.attributes]) {
    if (!ALLOWED[tag].includes(name)) node.removeAttribute(name);
  }
  if (tag === 'a') {
    if (!SAFE_LINK.test((node.getAttribute('href') ?? '').trim())) node.removeAttribute('href');
    node.setAttribute('target', '_blank');
    node.setAttribute('rel', 'noopener noreferrer');
  }
  if (tag === 'input') node.setAttribute('disabled', '');
  if (tag === 'code' && !/^language-[\w+-]+$/.test(node.getAttribute('class') ?? '')) node.removeAttribute('class');
}

// The Markdown as a fragment of cleaned elements, ready to be put on the page.
export function markdown(text) {
  return clean(marked.parse(text, { async: false }));
}

// An agent's answer: its Markdown with each block of code in a card, under a head that
// names the language its fence gives (`text` for none), where chat-copy.js puts Copy. The
// card is whole from the first drawing, so what is added to it later leaves the chat's
// height as it was. The name is a label, left out of a selection's text.
export function answer(text) {
  const words = markdown(text);
  for (const pre of words.querySelectorAll('pre')) {
    const language = /^language-([\w+-]+)$/.exec(pre.querySelector(':scope > code')?.className ?? '')?.[1];
    const card = document.createElement('div');
    card.className = 'code-block';
    const head = document.createElement('div');
    head.className = 'code-head';
    const name = document.createElement('span');
    name.className = 'code-language';
    name.textContent = language ?? 'text';
    name.setAttribute('aria-hidden', 'true');
    head.append(name);
    pre.replaceWith(card);
    card.append(head, pre);
  }
  return words;
}
