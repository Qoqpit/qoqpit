// What a person says in a voice conversation about the session's notes, which knows nothing
// of the page: asking for a note to be read, in English or Polish, by its title or the note
// open beside the chat; and, over a note's reading that their voice paused, asking it to go
// on or to stop. Each is recognised only as the whole of what was just said, and a request
// that names no note of the session is the agent's, so that a sentence that only mentions a
// note is sent to the agent as it is.

const PLEASE = /^(?:please|proszę)\s+|\s+(?:please|proszę)$/g;
const ASKING = /^(?:(?:can|could|would|will)\s+you\s+|(?:czy\s+)?(?:możesz|mógłbyś|mogłabyś)\s+)/;
// "read the note", "read me the note called Release checklist", "read the Release checklist
// note", "przeczytaj notatkę Release checklist", "przeczytaj mi na głos notatkę".
const ASKED = [
  /^read(?:\s+(?:me|us))?(?:\s+(?:out|aloud))?\s+(?:the|this|that|my|a)?\s*(?:whole\s+)?note(?:\s+(?:called|named|titled))?(?:\s+(.+))?$/,
  /^read(?:\s+(?:me|us))?(?:\s+(?:out|aloud))?\s+(?:the\s+)?(.+?)\s+note(?:\s+(?:out|aloud))?$/,
  /^(?:prze|od)?czyta(?:j|ć)(?:\s+mi)?(?:\s+na\s+głos)?\s+(?:tę\s+|tą\s+)?notatkę(?:\s+(?:o\s+nazwie|pod\s+tytułem|zatytułowaną))?(?:\s+(.+?))?(?:\s+na\s+głos)?$/,
];
const GO_ON = new Set([
  'go on', 'continue', 'keep reading', 'keep going', 'carry on', 'resume', 'go ahead', 'read on',
  'go on reading', 'continue reading',
  'dalej', 'czytaj dalej', 'kontynuuj', 'kontynuuj czytanie', 'mów dalej', 'czytaj', 'dalej proszę',
]);
const STOP = new Set([
  'stop', 'stop reading', 'enough', 'that is enough', "that's enough", 'thanks', 'thank you', 'skip it',
  'stop it', 'no more',
  'przestań', 'przestań czytać', 'wystarczy', 'koniec', 'zatrzymaj', 'dość', 'nie czytaj',
  'dziękuję', 'dzięki', 'nie czytaj dalej',
]);

// The words as said, lower case, without the marks speech recognition adds around them.
function said(text) {
  return String(text).toLowerCase().replace(/[“”„"«».,!?…:;]+/g, ' ').replace(/\s+/g, ' ').trim()
    .replace(PLEASE, '').trim().replace(ASKING, '');
}

// Whether `text` asks for a note to be read: `{ title }`, the title said ('' for the note
// open beside the chat), or null.
export function noteAsked(text) {
  const words = said(text);
  for (const pattern of ASKED) {
    const found = words.match(pattern);
    if (found !== null) return { title: (found[1] ?? '').trim() };
  }
  return null;
}

// What `text`, said over a paused reading, asks of it: 'on', 'stop', or null for anything
// else, which goes to the agent as a turn.
export function followUp(text) {
  const words = said(text);
  if (GO_ON.has(words)) return 'on';
  if (STOP.has(words)) return 'stop';
  return null;
}

const wordsOf = (text) => said(text).match(/[\p{L}\p{N}]+/gu) ?? [];

// The note of `held` ({ id, title }, the session's) that `title` names: the one whose title
// it says exactly, else the one alone in sharing most of its words with it, at least half
// of them; with no title, the note `open` beside the chat, else the session's only note.
// Null when none is named, and the words then go to the agent.
export function chooseNote(held, open, title) {
  if (title === '') return held.find((note) => note.id === open) ?? (held.length === 1 ? held[0] : null);
  const wanted = wordsOf(title);
  const exact = held.find((note) => wordsOf(note.title).join(' ') === wanted.join(' '));
  if (exact !== undefined) return exact;
  let best = null;
  let score = 0;
  for (const note of held) {
    const own = new Set(wordsOf(note.title));
    const shared = wanted.filter((word) => own.has(word)).length / Math.max(wanted.length, own.size);
    if (shared > score) [best, score] = [note, shared];
    else if (shared === score) best = null;
  }
  return score >= 0.5 ? best : null;
}
