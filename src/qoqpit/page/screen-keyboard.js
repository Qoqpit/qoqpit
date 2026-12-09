// The page above the screen's keyboard. Where a phone's or a tablet's keyboard covers the
// lower part of the screen and the browser does not shrink the page for it, the page fits
// the part that is left (`--page-height`, moved down by `--page-top` where the browser
// moved the view): the terminal, its row of keys and the message field stay above the
// keyboard, and the terminal sends its smaller size to its program (terminal.js). While the
// page is zoomed in nothing changes. The function above `ScreenKeyboard` knows nothing of
// the page.

const ROUNDING = 1;

// The part of the page the keyboard leaves, { height, top } in pixels, from the browser's
// visual viewport and the layout's height; null while nothing covers the page.
export function pageLeft(viewport, layoutHeight) {
  if (viewport === null || Math.abs(viewport.scale - 1) > 0.01) return null;
  const height = Math.round(viewport.height);
  if (height >= Math.round(layoutHeight) - ROUNDING) return null;
  return { height, top: Math.max(0, Math.round(viewport.offsetTop)) };
}

export class ScreenKeyboard {
  constructor({ viewport = window.visualViewport ?? null, root = document.documentElement } = {}) {
    this.viewport = viewport;
    this.root = root;
    this.fit = () => this.apply();
    viewport?.addEventListener('resize', this.fit);
    viewport?.addEventListener('scroll', this.fit);
    addEventListener('resize', this.fit);
    this.apply();
  }

  apply() {
    const left = pageLeft(this.viewport, innerHeight);
    this.root.classList.toggle('screen-keyboard', left !== null);
    if (left === null) {
      this.root.style.removeProperty('--page-height');
      this.root.style.removeProperty('--page-top');
      return;
    }
    this.root.style.setProperty('--page-height', `${left.height}px`);
    this.root.style.setProperty('--page-top', `${left.top}px`);
  }
}
