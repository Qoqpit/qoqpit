// The question a session's agent waits on, as the chat shows it: its card with the agent's
// own choices, and the quick answers to a simple question that ends the agent's last
// message. The view is question-view.js; the kernel sends the answer.

export const ANSWER = 'kernel.sessions.answer';
export const QUICK_ANSWERS = 'kernel.quickAnswers';
export const WAITING_PLACEHOLDER = 'A message you send now waits until the question above is answered';
const LONGEST_OPTION = 60;
const MOST_OPTIONS = 4;
const MOST_WORDS = 6;
const ASKING_WORDS = /^(?:should|shall|do|does|did|can|could|would|will|is|are|was|were|have|has|may|must|want)\b/i;
const YES_NO = { czy: ['Tak', 'Nie'] };
const LISTED = /^\s*(?:[-*•]|\d+[.)])\s+(.+)$/;

// The card of the question `session` waits on, or null. Its choices keep the agent's
// words and order; the highlighted one is the first that allows only what is asked, and
// a permission alone has one.
export function questionCard(session) {
  const question = session?.state === 'waiting' ? session.question ?? null : null;
  if (question === null) return null;
  const permission = question.asks === 'permission';
  const primary = permission ? question.choices.findIndex((choice) => !choice.wider) : -1;
  return {
    id: question.id,
    permission,
    heading: permission ? 'Permission requested' : 'Question',
    title: question.title,
    text: question.text,
    action: question.action,
    typed: question.typed,
    choices: question.choices.map((choice, index) => ({
      label: choice.label,
      detail: choice.detail,
      wider: choice.wider,
      index,
      primary: index === primary,
    })),
  };
}

// What the card says once a press is refused: the kernel's reason, which says that
// nothing was sent, or that the words wait unsent in the terminal.
export function refusalNote(error) {
  return error?.data?.reason ?? error?.message ?? 'The answer was not sent.';
}

// The quick answers to the agent's last message, when it is the conversation's newest
// message and ends with a simple question: yes or no, or two to four short options named
// in a list just above or below the question, or after a colon in it. None otherwise.
export function quickAnswers(events) {
  const last = [...events].reverse().find((event) => event.kind === 'message');
  if (last === undefined || last.sender.kind !== 'agent') return [];
  const lines = last.text.trim().split('\n').map((line) => line.trim()).filter(Boolean);
  const asked = lines.findLastIndex((line) => line.endsWith('?'));
  if (asked === -1) return [];
  const below = lines.slice(asked + 1);
  if (below.length > 0) return listed(below);
  const above = [];
  for (let at = asked - 1; at >= 0 && LISTED.test(lines[at]); at -= 1) above.unshift(lines[at]);
  if (above.length > 0) return listed(above);
  return inline(lastSentence(plain(lines[asked])));
}

function listed(lines) {
  const options = lines.map((line) => LISTED.exec(line)?.[1]);
  if (options.some((option) => option === undefined)) return [];
  return named(options.map((option) => plain(option).split(/\s+[—–-]\s+|:\s/)[0]));
}

function inline(question) {
  const colon = question.lastIndexOf(':');
  if (colon !== -1) {
    const options = question.slice(colon + 1, -1).split(/\s*,\s*(?:or\s+)?|\s+or\s+/i);
    return options.length > 1 ? named(options) : [];
  }
  if (/\bor\b/i.test(question)) return [];
  const first = question.split(/\s+/)[0].toLowerCase();
  if (YES_NO[first]) return YES_NO[first];
  return ASKING_WORDS.test(question) ? ['Yes', 'No'] : [];
}

function named(options) {
  const shown = options.map((option) => option.trim().replace(/[.?!]+$/, '')).filter(Boolean);
  const short = shown.every((option) => option.length <= LONGEST_OPTION && option.split(/\s+/).length <= MOST_WORDS);
  const distinct = new Set(shown.map((option) => option.toLowerCase())).size === shown.length;
  return shown.length >= 2 && shown.length <= MOST_OPTIONS && short && distinct ? shown : [];
}

function plain(text) {
  return text.replace(/[*_`]/g, '').replace(/\s+/g, ' ').trim();
}

function lastSentence(text) {
  const sentences = text.split(/(?<=[.!?])\s+/);
  return sentences.at(-1);
}

// Whether quick answers are offered, as the person set them; on until the settings are read.
export function quickAnswersOn(settings) {
  return settings?.get(QUICK_ANSWERS)?.value !== false;
}
