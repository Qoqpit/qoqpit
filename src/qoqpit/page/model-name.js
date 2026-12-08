// A model as a person says it ("Sonnet 5.5") and its reasoning effort ("High"), for a
// session's header and its row. An id of no known family is shown as it is; its raw form
// goes into the tooltip.

const FAMILY = '(opus|sonnet|haiku|fable)';
// The region, vendor and version a cloud adds; the kernel's `prices.REGION` and
// `prices.VERSION` take off the same, so a cloud's id of the model asked for is no warning.
const DRESSING = [
  /^(?:eu|us|us-gov|apac|au|jp|global)\./, /^anthropic\./,
  /-v\d+(?::\d+)?$/, /@\d{8}$/, /-\d{8}$/, /-latest$/,
];
const capital = (word) => word.charAt(0).toUpperCase() + word.slice(1);
const version = (major, minor) => (major ? ` ${major}${minor ? `.${minor}` : ''}` : '');
const words = (tail) => tail.split('-').filter(Boolean).map((word) => ` ${capital(word)}`).join('');
// A family after its vendor's word ("<vendor>-sonnet-5-5", "<vendor>-3-5-sonnet"), a GPT
// or an o-series model.
const NAMES = [
  [new RegExp(`^${FAMILY}$`), (found) => capital(found[1])],
  [/^opusplan$/, () => 'Opus (plan mode)'],
  [new RegExp(`^[a-z]+-${FAMILY}(?:-(\\d+)(?:[-.](\\d+))?)?$`), (found) => capital(found[1]) + version(found[2], found[3])],
  [new RegExp(`^[a-z]+-(\\d+)(?:[-.](\\d+))?-${FAMILY}$`), (found) => capital(found[3]) + version(found[1], found[2])],
  [/^gpt-(\d+(?:\.\d+)?)((?:-[a-z]+)*)$/, (found) => `GPT-${found[1]}${words(found[2])}`],
  [/^(o\d+)((?:-[a-z]+)*)$/, (found) => found[1] + found[2].replaceAll('-', ' ')],
];
const EFFORTS = { xhigh: 'Extra high' };
// What a family is for, as a menu of models says it under its name.
const ABOUT = {
  Opus: 'Most capable, for hard work',
  Sonnet: 'Fast and capable, for everyday work',
  Haiku: 'Quickest, for small edits',
};

// The name of the model `id`, however a gateway dresses it (a region and vendor prefix, a
// version suffix, a date, a path), with " 1M" for a one-million-token window; null without
// an id.
export function modelName(id) {
  const raw = String(id ?? '').trim();
  if (!raw) return null;
  const wide = /\[1m\]$/i.test(raw) ? ' 1M' : '';
  let bare = raw.replace(/\[1m\]$/i, '').toLowerCase().split('/').pop();
  for (const dressing of DRESSING) bare = bare.replace(dressing, '');
  for (const [pattern, name] of NAMES) {
    const found = pattern.exec(bare);
    if (found) return name(found) + wide;
  }
  return raw;
}

// The line under a model's name in a menu: what its family is for, else its id where the
// name hides it, else null.
export function modelAbout(id, name = modelName(id)) {
  const family = /^(Opus|Sonnet|Haiku)\b/.exec(modelName(id) ?? '')?.[1];
  if (family) return ABOUT[family];
  return id && id !== name ? id : null;
}

export function effortName(effort) {
  return effort ? EFFORTS[effort] ?? capital(effort) : '';
}

// What the header says of a session's model: the model of its newest reply, or the one
// asked for before the first, with the effort its harness recorded for that reply, or the
// one it started with; the raw id and any warning of another model having answered in
// the tooltip. Null with neither a model nor an effort to name.
export function modelLine(session) {
  const id = session?.answered ?? session?.model ?? null;
  if (id === null && session?.effort) return { text: `Default model · ${effortName(session.effort)}`, title: '', warning: false };
  if (id === null) return null;
  return {
    text: [modelName(id), effortName(session.effort)].filter(Boolean).join(' · '),
    title: session.warning ? `${id}\n${session.warning}` : id,
    warning: Boolean(session.warning),
  };
}
