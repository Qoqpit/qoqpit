// A tool call in a few words, as the line under Working shows the latest one: the tool and
// the most telling part of its input, whole; the view cuts it to fit. A harness's `exec` that runs
// code that calls its tools (`tools.exec_command({cmd: …})`): the first tool it calls is named
// with what it was given, a web search by what it looks for. Knows nothing of the page.

const KEYS = ['command', 'cmd', 'file_path', 'pattern', 'query', 'url', 'path', 'description', 'prompt', 'input'];
const SHELLS = new Set(['-c', '-lc']);
const INNER = /\b(?:command|cmd|file_path|path|pattern|url|query)"?\s*:\s*"((?:[^"\\]|\\.)*)"/;
const CALLED = /\btools\.(\w+)\s*\(/;
const QUOTED = '("(?:[^"\\\\]|\\\\.)*"|\'(?:[^\'\\\\]|\\\\.)*\'|`(?:[^`\\\\]|\\\\.)*`)';
const GIVEN = ['cmd', 'command', 'q', 'query', 'pattern', 'ref_id', 'url', 'file_path', 'path', 'message', 'prompt'];
const PATCHED = /^\*\*\* (?:Update|Add|Delete) File: (.+)$/m;
const LITERAL = new RegExp(QUOTED);

export function toolWords(event) {
  let input = event.text;
  try {
    input = JSON.parse(event.text);
  } catch {
    // Not JSON: the text itself.
  }
  const code = typeof input === 'object' && input !== null && typeof input.input === 'string' ? input.input : null;
  const called = code === null ? null : codeCall(code);
  if (called !== null) return called;
  let words = typeof input === 'string' ? inner(input) : '';
  if (typeof input === 'object' && input !== null) {
    const key = KEYS.find((name) => typeof input[name] === 'string' || Array.isArray(input[name]));
    const value = key === undefined ? Object.values(input).find((each) => typeof each === 'string') ?? '' : input[key];
    words = Array.isArray(value) ? commandLine(value) : key === 'input' ? inner(value) : value;
  }
  return { tool: event.tool ?? 'Tool', words: oneLine(words) };
}

// The first tool that code calls, with what it gave it: its command, its file, what it looks
// for; a patch by the file it changes. Null for code that calls no tool.
export function codeCall(code) {
  const found = CALLED.exec(code);
  if (found === null) return null;
  const name = found[1];
  const rest = code.slice(found.index + found[0].length);
  const patched = PATCHED.exec(rest);
  let words = patched === null ? argument(rest) : patched[1];
  if (words === null) words = unquoted(LITERAL.exec(code)?.[1]) ?? '';
  const searching = name === 'web__run' && /\bsearch_query\b/.test(rest);
  const tool = searching ? 'web search' : name.split('__').at(-1);
  return { tool: name === 'web__run' && !searching ? 'web' : tool, words: oneLine(words) };
}

function argument(rest) {
  for (const key of GIVEN) {
    const found = new RegExp(`\\b${key}"?\\s*:\\s*${QUOTED}`).exec(rest);
    if (found !== null) return unquoted(found[1]);
  }
  return null;
}

function unquoted(literal) {
  if (literal === undefined) return null;
  const body = literal.slice(1, -1);
  if (literal.startsWith('`')) return body;
  try {
    return JSON.parse(literal.startsWith('"') ? literal : `"${body.replace(/\\'/g, "'").replace(/"/g, '\\"')}"`);
  } catch {
    return body;
  }
}

// Code that calls a tool, as an agent may send its tool call: that call's command or path.
function inner(code) {
  const found = INNER.exec(code);
  if (found === null) return code;
  try {
    return JSON.parse(`"${found[1]}"`);
  } catch {
    return found[1];
  }
}

function commandLine(parts) {
  const texts = parts.filter((part) => typeof part === 'string');
  return texts.length === 3 && SHELLS.has(texts[1]) ? texts[2] : texts.join(' ');
}

function oneLine(words) {
  return words.replace(/\s+/g, ' ').trim();
}
