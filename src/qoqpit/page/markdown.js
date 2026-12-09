// An agent's words as formatted Markdown. marked turns them into HTML, with raw HTML kept
// as text and a picture as its words, or a link for one at an address of another site, which
// is never loaded (chat-images.js shows the session's own under the text); the result is
// then cleaned to the tags and attributes listed here, so that nothing in a message runs,
// loads or styles itself on the page.

import { Marked } from './vendor/marked.js';

// An answer's blocks of code are coloured once drawn, each drawing anew (code-colours.js).
export { colourCode } from './code-colours.js';

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ESCAPES[c]);

const marked = new Marked({
  gfm: true,
  renderer: {
    html: ({ text, block }) => (block ? `<p>${escapeHtml(text.trim())}</p>\n` : escapeHtml(text)),
    image: ({ text, href }) => (REMOTE.test(href)
      ? `<a href="${escapeHtml(href)}" title="${REMOTE_PICTURE}">${escapeHtml(text || href)}</a>`
      : escapeHtml(text || href)),
  },
});

// The title of a link a picture at another site's address becomes, which the chat marks as
// not loaded.
export const REMOTE_PICTURE = 'Not loaded here; opens in the browser';
const REMOTE = /^https?:/i;
const PICTURE = /\.(png|jpe?g|gif|webp|svg|bmp)$/i;
const SCHEME = /^[a-z][a-z\d+.-]*:/i;
// Text that names no picture's file at all, most of a chat, is not read again.
const NAMED = /\.(png|jpe?g|gif|webp|svg|bmp)/i;
const BARE = /(?:^|[\s(])((?:~|\.{1,2})?\/?(?:[\w.@%+~-]+\/)+[\w.@%+~-]+\.(?:png|jpe?g|gif|webp|svg|bmp))(?=$|[\s.,;:!?)])/gi;

// A path a picture of the session's computer is named by, or null for an address of a site
// or what is not a picture: `file://` is taken off, and a link's escapes undone.
export function localPicture(where) {
  const path = String(where ?? '').trim().replace(/^file:\/\//i, '').split(/[?#]/)[0];
  if (!path || /\s/.test(path) || SCHEME.test(path) || !PICTURE.test(path)) return null;
  try {
    return decodeURI(path);
  } catch {
    return path;
  }
}

// The pictures of the session's computer an answer names, each once, in order, with the
// words it is named by: a Markdown picture, a link, a path written as code, or a bare path
// with a folder in it. The words of a picture or a link are not read for paths: those of a
// picture at another site's address often are its address.
export function pictureNames(text) {
  if (!NAMED.test(String(text))) return [];
  const found = new Map();
  const add = (path, label) => path !== null && !found.has(path) && found.set(path, label || path);
  const words = new WeakSet();
  const hide = (tokens) => tokens?.forEach((token) => { words.add(token); hide(token.tokens); });
  marked.walkTokens(marked.lexer(String(text)), (token) => {
    if (words.has(token)) return;
    if (token.type === 'image' || token.type === 'link') hide(token.tokens);
    if (token.type === 'image') add(localPicture(token.href), token.text);
    else if (token.type === 'link') add(localPicture(token.href), null);
    else if (token.type === 'codespan') add(localPicture(token.text), null);
    else if (token.type === 'text' && !token.tokens) for (const match of token.text.matchAll(BARE)) add(localPicture(match[1]), null);
  });
  return [...found].map(([path, label]) => ({ path, label }));
}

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
