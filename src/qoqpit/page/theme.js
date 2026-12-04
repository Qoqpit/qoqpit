// Runs before the page is drawn, so the chosen theme shows from the first frame.
// The choice is this browser's: "system" (the default), "light" or "dark".
(() => {
  const KEY = 'qoqpit.theme';
  const dark = matchMedia('(prefers-color-scheme: dark)');
  const apply = () => {
    let choice = 'system';
    try { choice = localStorage.getItem(KEY) || 'system'; } catch { /* storage may be off */ }
    const root = document.documentElement;
    root.dataset.themeChoice = choice;
    root.dataset.theme = choice === 'dark' || (choice !== 'light' && dark.matches) ? 'dark' : 'light';
  };
  apply();
  dark.addEventListener('change', apply);
  addEventListener('storage', (event) => { if (event.key === KEY) apply(); });
  document.addEventListener('qoqpit:theme', apply);
})();
