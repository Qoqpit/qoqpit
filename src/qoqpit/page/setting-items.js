// A setting whose value is a JSON list, as the kernel describes it (`items`): its items read
// from the value and written back, what a row says about each, and the place an item gives.
// Nothing here knows the page, and nothing names a single setting.

// The items of the setting's value, each an object of its fields' texts, or `error` when the
// value is not a list of that shape, so that the page offers a reset instead of guessing.
export function readItems(setting) {
  const form = setting.items;
  const text = String(setting.value ?? '').trim();
  if (text === '') return { items: [], error: null };
  let value;
  try {
    value = JSON.parse(text);
  } catch {
    return { items: [], error: 'The stored value is not JSON.' };
  }
  const [first] = form.fields;
  if (form.shape === 'strings') {
    if (!Array.isArray(value) || value.some((each) => typeof each !== 'string')) return wrong(form);
    return { items: value.map((each) => ({ [first.name]: each })), error: null };
  }
  if (form.shape === 'keyed') {
    if (!isObject(value) || Object.values(value).some((each) => !isObject(each))) return wrong(form);
    return { items: Object.entries(value).map(([key, each]) => ({ ...texts(form, each), [first.name]: key })), error: null };
  }
  if (!Array.isArray(value) || value.some((each) => !isObject(each))) return wrong(form);
  return { items: value.map((each) => texts(form, each)), error: null };
}

// The value to store for `items`: a field left empty is left out when it is optional, and a
// number field holds a number, so that the kernel says why one does not fit.
export function writeItems(setting, items) {
  const form = setting.items;
  const [first, ...rest] = form.fields;
  if (form.shape === 'strings') return JSON.stringify(items.map((item) => item[first.name]));
  if (form.shape === 'keyed') {
    return JSON.stringify(Object.fromEntries(items.map((item) => [item[first.name], values(rest, item)])));
  }
  return JSON.stringify(items.map((item) => values(form.fields, item)));
}

// Why `item` cannot be kept among `items` (the others), or null: a field that is needed is
// empty, a number is not one, or the key of a keyed list or the place is taken.
export function itemProblem(form, item, items) {
  for (const field of form.fields) {
    const text = (item[field.name] ?? '').trim();
    if (text === '' && !field.optional) return `${field.label} is needed.`;
    if (text !== '' && field.number && !Number.isFinite(Number(text))) return `${field.label} should be a number.`;
  }
  const named = form.place ? form.fields.find((field) => form.place.includes(`{${field.name}}`)) : form.fields[0];
  const taken = (item[named?.name] ?? '').trim();
  if ((form.shape === 'keyed' || form.place) && named && items.some((other) => (other[named.name] ?? '').trim() === taken)) {
    return `Another ${form.item} has the ${named.label} ${taken}.`;
  }
  return null;
}

// The id of the place `item` gives, or null when its items give none.
export function placeOf(form, item) {
  if (!form.place) return null;
  return form.place.replace(/\{([^}]+)\}/g, (_, name) => (item[name] ?? '').trim());
}

// What a row says about an item: its first field, then the others that are set, by label.
export function itemSummary(form, item) {
  const [first, ...rest] = form.fields;
  const detail = rest.filter((field) => (item[field.name] ?? '') !== '').map((field) => `${field.label} ${item[field.name]}`);
  return { title: item[first.name] ?? '', detail: detail.join(' · ') };
}

// Every item that gives a place, by the place's id: its setting and its index there.
export function placeItems(settings) {
  const found = new Map();
  for (const setting of settings) {
    if (!setting.items?.place) continue;
    readItems(setting).items.forEach((item, index) => found.set(placeOf(setting.items, item), { setting, index, item }));
  }
  return found;
}

function wrong(form) {
  const shape = { strings: 'a list of texts', objects: 'a list', keyed: 'a list by name' }[form.shape];
  return { items: [], error: `The stored value is not ${shape} of ${form.item}s.` };
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function texts(form, object) {
  return Object.fromEntries(form.fields.map((field) => [field.name, object[field.name] === undefined || object[field.name] === null ? '' : String(object[field.name])]));
}

function values(fields, item) {
  const entries = [];
  for (const field of fields) {
    const text = (item[field.name] ?? '').trim();
    if (text === '' && field.optional) continue;
    entries.push([field.name, field.number && text !== '' ? Number(text) : text]);
  }
  return Object.fromEntries(entries);
}
