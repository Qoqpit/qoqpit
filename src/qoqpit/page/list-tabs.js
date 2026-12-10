// The sidebar's tabs as the cockpit's: a row as wide as its tabs which, when they do not fit,
// scrolls sideways with no bar (the wheel turns it too), fades at a side that hides tabs, and
// brings a tab into view when it becomes the chosen one.

const MARGIN = 28;

// Which sides of a row scrolled `left` of `width` with `shown` in view hide tabs.
export function hiddenSides(left, width, shown) {
  return { left: left > 1, right: left < width - shown - 1 };
}

// Where to scroll a row so that the tab from `start` to `end` is in view with a margin, or
// null where it is.
export function scrollFor(start, end, left, shown) {
  if (start < left + MARGIN) return Math.max(0, start - MARGIN);
  if (end > left + shown - MARGIN) return end - shown + MARGIN;
  return null;
}

export class ListTabs {
  constructor({ root }) {
    this.bar = root.querySelector('.list-tabs');
    this.bar.addEventListener('scroll', () => this.fade(), { passive: true });
    this.bar.addEventListener('wheel', (event) => this.wheel(event), { passive: false });
    new ResizeObserver(() => this.fade()).observe(this.bar);
    new MutationObserver(() => this.fit()).observe(this.bar, { subtree: true, childList: true, characterData: true, attributeFilter: ['aria-current', 'hidden'] });
    this.chosen = null;
    this.fit();
  }

  fit() {
    const { bar } = this;
    const tab = bar.querySelector('.screen-tab[aria-current="page"]') ?? bar.querySelector('.list-tab[aria-current="page"]');
    if (tab !== this.chosen) {
      this.chosen = tab;
      if (tab !== null) this.reveal(tab);
    }
    this.fade();
  }

  fade() {
    const { bar } = this;
    const sides = hiddenSides(bar.scrollLeft, bar.scrollWidth, bar.clientWidth);
    bar.classList.toggle('fade-l', sides.left);
    bar.classList.toggle('fade-r', sides.right);
  }

  reveal(tab) {
    const { bar } = this;
    if (bar.scrollWidth <= bar.clientWidth) return;
    const at = tab.getBoundingClientRect();
    const start = at.left - bar.getBoundingClientRect().left + bar.scrollLeft;
    const left = scrollFor(start, start + at.width, bar.scrollLeft, bar.clientWidth);
    if (left !== null) bar.scrollLeft = left;
  }

  wheel(event) {
    const { bar } = this;
    if (Math.abs(event.deltaY) <= Math.abs(event.deltaX) || bar.scrollWidth <= bar.clientWidth) return;
    event.preventDefault();
    bar.scrollLeft += event.deltaY;
  }
}
