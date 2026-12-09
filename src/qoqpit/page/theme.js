// Runs before the page is drawn, so the theme and the text sizes show from the first frame.
// They are settings of the kernel (kernel.theme, and for this device kernel.textSize and
// kernel.noteTextSize, the notes' own, which follows the text size when not chosen);
// appearance.js keeps their last values in this browser for this script to apply at once,
// and hands them over with a "qoqpit:apply" event, which also serves a browser without
// storage. Until the kernel's theme is first read, the theme the page chose before the
// kernel kept it (qoqpit.theme) applies. After each change the page gets a
// "qoqpit:appearance" event on its document. The browser's bars, and a telephone's around
// the page kept on its home screen as an app, take the colour of the sidebar in the theme
// shown (`theme-color`).
(() => {
  const THEME = 'qoqpit.themeSetting';
  const EARLIER = 'qoqpit.theme';
  const SIZE = 'qoqpit.textSize';
  const NOTE = 'qoqpit.noteTextSize';
  const BASE = 14;
  const BARS = { light: '#f7f7f7', dark: '#171717' };
  const dark = matchMedia('(prefers-color-scheme: dark)');
  const read = (key) => {
    try { return localStorage.getItem(key); } catch { return null; }
  };
  const given = { theme: read(THEME) ?? read(EARLIER), textSize: read(SIZE), noteTextSize: read(NOTE) };
  const sizeOf = (asked, otherwise) => (Number(asked) >= 8 && Number(asked) <= 40 ? Number(asked) : otherwise);
  const apply = () => {
    const choice = given.theme || 'system';
    const size = sizeOf(given.textSize, BASE);
    const noteSize = sizeOf(given.noteTextSize, size);
    const root = document.documentElement;
    root.dataset.themeChoice = choice;
    root.dataset.theme = choice === 'dark' || (choice !== 'light' && dark.matches) ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', BARS[root.dataset.theme]);
    root.dataset.textSize = String(size);
    root.style.setProperty('--text-scale', String(size / BASE));
    root.dataset.noteTextSize = String(noteSize);
    root.style.setProperty('--note-text-scale', String(noteSize / BASE));
    document.dispatchEvent(new Event('qoqpit:appearance'));
  };
  apply();
  dark.addEventListener('change', apply);
  addEventListener('storage', (event) => {
    if (event.key === THEME) given.theme = event.newValue;
    else if (event.key === SIZE) given.textSize = event.newValue;
    else if (event.key === NOTE) given.noteTextSize = event.newValue;
    else return;
    apply();
  });
  document.addEventListener('qoqpit:apply', (event) => {
    Object.assign(given, event.detail);
    apply();
  });
})();
