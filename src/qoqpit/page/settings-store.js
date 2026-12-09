// The settings as the kernel describes them, kept current by its events, and what the
// settings window draws for each: its page and its control. Nothing here knows the page,
// and nothing names a single setting: every control comes from a setting's description.

export const SETTINGS_TOPICS = ['kernel.settings.changed', 'kernel.plugins.changed'];
export const KERNEL_PAGE = 'kernel';
const KERNEL_LABEL = 'General';
const SEGMENTS = 3;

// The pages of the generated settings: the kernel's own first, then one for each plugin
// with settings to draw, named after the plugin, in the order the kernel lists plugins.
// A page holds its listed settings, the smaller `order` first, then in the order declared,
// and the same settings in their sections, each section where its first setting is.
export function settingPages(settings, plugins) {
  const owners = new Map();
  for (const setting of settings) {
    if (!setting.listed) continue;
    if (!owners.has(setting.owner)) owners.set(setting.owner, []);
    owners.get(setting.owner).push(setting);
  }
  const known = new Map(plugins.map((plugin) => [plugin.id, plugin]));
  const order = [KERNEL_PAGE, ...plugins.map((plugin) => plugin.id)];
  const rank = (owner) => (order.includes(owner) ? order.indexOf(owner) : order.length);
  return [...owners.keys()]
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
    .map((owner) => {
      const listed = owners.get(owner).map((setting, index) => [setting, index])
        .sort(([a, i], [b, j]) => a.order - b.order || i - j)
        .map(([setting]) => setting);
      return {
        id: owner,
        label: owner === KERNEL_PAGE ? KERNEL_LABEL : known.get(owner)?.name ?? owner,
        about: owner === KERNEL_PAGE ? '' : known.get(owner)?.description ?? '',
        kinds: known.get(owner)?.kinds ?? [],
        settings: listed,
        sections: sectioned(listed),
      };
    });
}

// The settings in their sections: the untitled one first, then each titled one in the order
// of its first setting.
export function sectioned(settings) {
  const sections = new Map([['', []]]);
  for (const setting of settings) {
    const title = setting.section ?? '';
    if (!sections.has(title)) sections.set(title, []);
    sections.get(title).push(setting);
  }
  return [...sections].filter(([, each]) => each.length > 0).map(([title, each]) => ({ title, settings: each }));
}

// Whether a search for `query` finds `texts`: every word of it in one of them, in any case.
export function found(query, texts) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const haystack = texts.filter(Boolean).join(' ').toLowerCase();
  return words.every((word) => haystack.includes(word));
}

// What a search looks in for a setting: its label, description and section, and the labels
// of a list's fields.
export function settingTexts(setting) {
  return [setting.label, setting.description, setting.section, ...(setting.items?.fields ?? []).map((field) => field.label)];
}

// The control a setting is changed with, from its description alone: a choice of up to
// three is a segmented control, a longer one a list, an offered string a list of what its
// method finds, and an offered list of strings those found, each ticked or not; an
// offered setting that is also typed (`typed`) types another value in the same control.
export function control(setting) {
  if (setting.secret) return { kind: 'secret', isSet: setting.isSet };
  if (setting.offered && setting.items) return { kind: 'many', value: setting.value };
  if (setting.items) return { kind: 'list' };
  if (setting.choices !== null) {
    const labels = setting.choiceLabels ?? setting.choices.map(String);
    return {
      kind: 'choice',
      segmented: setting.choices.length <= SEGMENTS,
      options: setting.choices.map((value, index) => ({ index: String(index), label: labels[index] })),
      chosen: String(setting.choices.findIndex((choice) => choice === setting.value)),
    };
  }
  if (setting.offered) return { kind: 'offered', value: setting.value };
  if (setting.type === 'boolean') return { kind: 'switch', checked: setting.value === true };
  if (setting.type === 'integer' || setting.type === 'number') {
    return {
      kind: 'number',
      min: setting.minimum,
      max: setting.maximum,
      step: setting.type === 'integer' ? '1' : 'any',
      value: String(setting.value),
    };
  }
  return { kind: 'text', value: setting.value };
}

// The entry of an offered setting that is also typed which opens its field.
export const OTHER = 'qoqpit:other';

// The entries of an offered setting's list (`offered`), the one chosen and the value its
// typed field shows (`other`, null while the field is closed): the values found, the
// current one first where it is not among them, marked so while the values are known, and
// only the current one while they are being read. A typed setting ends the list with
// Other…, which a value not found chooses, shown in its field.
export function offeredOptions(values, current, typed = false) {
  const found = values ?? [];
  const known = found.some((each) => each.value === current);
  const own = found.map(({ value, label }) => ({ value, label }));
  if (typed && values !== null) {
    return { options: [...own, { value: OTHER, label: 'Other…' }], chosen: known ? current : OTHER, other: known ? null : current };
  }
  const missing = current !== '' && !known;
  const first = missing ? [{ value: current, label: values === null || typed ? current : `${current} (not found)` }] : [];
  return { options: [...first, ...own, ...(typed ? [{ value: OTHER, label: 'Other…' }] : [])], chosen: current, other: null };
}

// The entries of an offered list of strings (`many`): each value found, ticked when the
// stored list holds it, then each stored one not found, ticked and marked so while the
// values are known, unless the list is typed, where such a value is one typed by hand. A
// stored value that is not a list of strings ticks nothing.
export function tickedOptions(values, stored, typed = false) {
  let chosen;
  try {
    chosen = JSON.parse(String(stored ?? '').trim() || '[]');
  } catch {
    chosen = [];
  }
  if (!Array.isArray(chosen)) chosen = [];
  const found = values ?? [];
  const missing = chosen.filter((value) => typeof value === 'string' && !found.some((each) => each.value === value));
  return [
    ...found.map(({ value, label, mark }) => ({ value, label, mark: mark ?? null, ticked: chosen.includes(value) })),
    ...missing.map((value) => ({ value, label: values === null || typed ? value : `${value} (not found)`, mark: null, ticked: true })),
  ];
}

// The value to store from what the control holds: a choice by its place in the list, a
// number as typed, so that the kernel says why one does not fit, and an empty number field
// as no value, which the kernel refuses with its reason.
export function entered(setting, held) {
  const kind = control(setting).kind;
  if (kind === 'choice') return setting.choices[Number(held)];
  if (kind === 'switch') return held === true;
  if (kind === 'number') return held.trim() === '' ? null : Number(held);
  return held;
}

export function scopeNote(setting) {
  return setting.scope === 'device' ? 'This device only' : null;
}

export function errorText(error) {
  return error.reason ?? error.message;
}

// The settings and the plugins as the kernel last told them. A reading of either replaces
// it the moment it arrives: it comes over the same connection as the events, after every
// event published before it, so an event that arrives later applies on top.
export class SettingStore {
  constructor({ kernel, device }) {
    this.kernel = kernel;
    this.device = device;
    this.settings = new Map();
    this.plugins = [];
    this.loaded = false;
    this.synced = false;
    this.handlers = [];
    kernel.on('kernel.settings.changed', (change) => this.changed(change));
    kernel.on('kernel.plugins.changed', () => this.load());
    kernel.onReady(({ reload }) => (reload || !this.synced) && this.load());
  }

  // `handler` learns the key of each setting that changed, or null when all were read.
  onChange(handler) {
    this.handlers.push(handler);
  }

  async load() {
    this.synced = false;
    const reading = [
      this.kernel.call('kernel.settings.list', { device: this.device }).then(({ settings }) => {
        this.settings = new Map(settings.map((setting) => [setting.key, setting]));
        this.loaded = true;
        this.tell(null);
      }),
      this.kernel.call('kernel.plugins.list').then(({ plugins }) => {
        this.plugins = plugins;
        this.tell(null);
      }),
    ];
    try {
      await Promise.all(reading);
      this.synced = true;
    } catch {
      // The connection dropped; the next one reads again.
    }
  }

  get(key) {
    return this.settings.get(key) ?? null;
  }

  pages() {
    return settingPages([...this.settings.values()], this.plugins);
  }

  changed({ key, device, value, isSet }) {
    const setting = this.get(key);
    if (setting === null || (setting.scope === 'device' && device !== this.device)) return;
    this.put({ ...setting, value, isSet });
  }

  // A setting as a write or a reset returned it.
  put(setting) {
    this.settings.set(setting.key, setting);
    this.tell(setting.key);
  }

  tell(key) {
    for (const handler of this.handlers) handler(key);
  }

  write(key, value) {
    return this.kernel.call('kernel.settings.set', { key, value, device: this.device });
  }

  reset(key) {
    return this.kernel.call('kernel.settings.reset', { key, device: this.device });
  }
}
