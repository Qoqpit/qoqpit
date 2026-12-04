// Runs before the page is drawn, so the theme and the text size show from the first frame.
// Both are settings of the kernel (kernel.theme, and kernel.textSize for this device);
// appearance.js keeps their last values in this browser for this script to apply at once,
// and hands them over with a "qoqpit:apply" event, which also serves a browser without
// storage. Until the kernel's theme is first read, the theme the page chose before the
// kernel kept it (qoqpit.theme) applies. After each change the page gets a
// "qoqpit:appearance" event on its document.
(() => {
  const THEME = 'qoqpit.themeSetting';
  const EARLIER = 'qoqpit.theme';
  const SIZE = 'qoqpit.textSize';
  const BASE = 14;
  const dark = matchMedia('(prefers-color-scheme: dark)');
  const read = (key) => {
    try { return localStorage.getItem(key); } catch { return null; }
  };
  const given = { theme: read(THEME) ?? read(EARLIER), textSize: read(SIZE) };
  const apply = () => {
    const choice = given.theme || 'system';
    const asked = Number(given.textSize);
    const size = asked >= 8 && asked <= 40 ? asked : BASE;
    const root = document.documentElement;
    root.dataset.themeChoice = choice;
    root.dataset.theme = choice === 'dark' || (choice !== 'light' && dark.matches) ? 'dark' : 'light';
    root.dataset.textSize = String(size);
    root.style.setProperty('--text-scale', String(size / BASE));
    document.dispatchEvent(new Event('qoqpit:appearance'));
  };
  apply();
  dark.addEventListener('change', apply);
  addEventListener('storage', (event) => {
    if (event.key === THEME) given.theme = event.newValue;
    else if (event.key === SIZE) given.textSize = event.newValue;
    else return;
    apply();
  });
  document.addEventListener('qoqpit:apply', (event) => {
    Object.assign(given, event.detail);
    apply();
  });
})();
