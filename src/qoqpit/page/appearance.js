// The page's own settings, the theme and this device's text sizes, followed from the
// kernel: each value is kept in this browser and handed to theme.js, which applies it at
// once and again before the next page is drawn.

export const APPEARANCE = {
  'kernel.theme': ['theme', 'qoqpit.themeSetting'],
  'kernel.textSize': ['textSize', 'qoqpit.textSize'],
  'kernel.noteTextSize': ['noteTextSize', 'qoqpit.noteTextSize'],
};
export const EARLIER_THEME = 'qoqpit.theme';
const THEME = 'kernel.theme';

// Keep the values of the settings `keys` from `store` in `storage` and call `apply` with
// those that moved, by their names in theme.js.
export function keepAppearance(store, storage, keys, apply) {
  const moved = {};
  for (const key of keys) {
    const info = store.get(key);
    if (!(key in APPEARANCE) || info === null) continue;
    const [name, kept] = APPEARANCE[key];
    const value = String(info.value);
    if (storage.getItem(kept) !== value) {
      storage.setItem(kept, value);
      moved[name] = value;
    }
  }
  if (Object.keys(moved).length > 0) apply(moved);
}

// The theme this browser chose before the kernel kept it, to give the kernel once: only
// a light or dark one, and only while the kernel's theme was never chosen. Null when there
// is none; one the kernel's theme overrides is forgotten.
export function earlierTheme(storage, theme) {
  const earlier = storage.getItem(EARLIER_THEME);
  if (earlier === null) return null;
  if (!theme.isSet && (earlier === 'light' || earlier === 'dark')) return earlier;
  storage.removeItem(EARLIER_THEME);
  return null;
}

// Follow the kernel's appearance settings. A theme chosen in this browser before the
// kernel kept it becomes the kernel's when the kernel has none; until the kernel has it,
// the page keeps showing it.
export function followAppearance(store, storage, apply = (moved) => document.dispatchEvent(new CustomEvent('qoqpit:apply', { detail: moved }))) {
  let giving = false;
  store.onChange((key) => {
    const theme = store.get(THEME);
    if (key === null && theme !== null && !giving) {
      const earlier = earlierTheme(storage, theme);
      if (earlier !== null) {
        giving = true;
        store.write(THEME, earlier).then((info) => {
          giving = false;
          storage.removeItem(EARLIER_THEME);
          store.put(info);
        }, () => { giving = false; });
      }
    }
    const keys = key === null ? Object.keys(APPEARANCE) : [key];
    keepAppearance(store, storage, giving ? keys.filter((name) => name !== THEME) : keys, apply);
  });
}
