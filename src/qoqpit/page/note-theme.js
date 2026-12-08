// The theme a note's frame is drawn in, beside the chat (notes.js), on the note's own page
// (note-page.js), as an earlier version (note-history.js) and in the editor
// (note-editor.js): the page's tokens in its theme, with the text sizes following this
// device's text size of notes, which theme.js gives as --note-text-scale, in place of the
// page's own --text-scale.

import { themeOf, tokenNames } from './screen-host.js';

// The tokens of the page's `sheets` whose values are drawn from --text-scale, as declared.
export function scaledTokens(sheets) {
  const found = {};
  for (const sheet of sheets) {
    for (const rule of sheet.cssRules) {
      if (!rule.selectorText?.startsWith(':root')) continue;
      for (const property of rule.style) {
        const value = rule.style.getPropertyValue(property).trim();
        if (property.startsWith('--') && value.includes('var(--text-scale)')) found[property] = value;
      }
    }
  }
  return found;
}

// The name of the page's theme and the tokens a note is drawn with.
export function noteTheme(root = document.documentElement, sheets = document.styleSheets) {
  const { name, tokens } = themeOf(root, tokenNames(sheets), getComputedStyle(root));
  const scale = tokens['--note-text-scale'];
  return { name, tokens: scale ? { ...tokens, ...scaledTokens(sheets), '--text-scale': scale } : tokens };
}
