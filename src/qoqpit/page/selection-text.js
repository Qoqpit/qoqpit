// The text of a selection as the person sees it, for the bars over selected text in the
// chat (chat-selection.js) and in a note (note-selection.js): code exact, the rest as it
// flows on the screen, without what the place draws that is not its words (the times and
// buttons of a message, the change marks of a note). Nothing here knows the page.

// The page's own labels in a message: its times, buttons and icons.
export const LABELS = 'button, time, svg, [aria-hidden="true"]';

// Text taken from a selection without the blank lines the view's formatting adds before
// it or the space after it; the spaces that start its first line stay. An end inside code
// (`fromCode`, `toCode`) keeps every character there, blank lines and spaces included.
export function tidyPassage(text, { fromCode = false, toCode = false } = {}) {
  const started = fromCode ? text : text.replace(/^(?:[ \t]*\n)+/, '');
  return toCode ? started : started.replace(/\s+$/, '');
}

export function rangeOf(node) {
  const range = node.ownerDocument.createRange();
  range.selectNodeContents(node);
  return range;
}

// The part of `range` inside `node`.
export function clip(range, node) {
  const inside = rangeOf(node);
  if (range.compareBoundaryPoints(Range.START_TO_START, inside) > 0) inside.setStart(range.startContainer, range.startOffset);
  if (range.compareBoundaryPoints(Range.END_TO_END, inside) < 0) inside.setEnd(range.endContainer, range.endOffset);
  return inside;
}

// Whether the part of `range` between two points holds no text.
export function blank(range, from, to) {
  if (from === null || to === null) return true;
  const part = range.startContainer.ownerDocument.createRange();
  part.setStart(...from);
  part.setEnd(...to);
  return part.collapsed || part.toString().trim() === '';
}

// The blocks of code in `body` that `range` starts and ends in, or null for an end in
// other words; an end next to a block, with no text between, is in it, as the browser may
// put the end of a selection that takes a block's last character just after the block.
function codeEnds(range, body) {
  const blocks = [...body.querySelectorAll('pre')].filter((pre) => range.intersectsNode(pre));
  if (blocks.length === 0) return [null, null];
  const [first, last] = [blocks[0], blocks.at(-1)];
  const from = blank(range, [range.startContainer, range.startOffset], [first, 0]) ? first : null;
  const to = blank(range, [last, last.childNodes.length], [range.endContainer, range.endOffset]) ? last : null;
  return [from, to];
}

function without(part, leave) {
  for (const node of part.querySelectorAll(leave)) node.remove();
  return part;
}

// The text `range` selects in `body` as the person sees it: within one block of code, the
// characters selected, as they are; otherwise its part drawn apart, inside copies of the
// elements it sits in up to `body`, by `apart(part)`, which puts it out of sight where the
// words have their styles and answers what to read and what to take away after, and read
// as the browser shows it, so that code keeps its lines and spaces while the rest flows as
// on the screen. What `leave` names is left out.
export function seenText(range, body, { leave = LABELS, apart }) {
  const [from, to] = codeEnds(range, body);
  if (from !== null && from === to) return without(clip(range, from).cloneContents(), leave).textContent;
  let part = range.cloneContents();
  for (let node = range.commonAncestorContainer; node !== body && node !== null; node = node.parentNode) {
    if (node.nodeType !== Node.ELEMENT_NODE) continue;
    const wrap = node.cloneNode(false);
    wrap.append(part);
    part = wrap;
  }
  const { words, drawn } = apart(part);
  without(words, leave);
  try {
    return tidyPassage(words.innerText, { fromCode: from !== null, toCode: to !== null });
  } finally {
    drawn.remove();
  }
}
