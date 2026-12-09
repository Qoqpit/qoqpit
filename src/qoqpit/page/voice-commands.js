// The spoken commands of the voice conversation, one list for Auto, for a turn of Manual and
// for a note being read, which knows nothing of the page. Each is recognised only as the
// whole of a phrase heard, in Polish or in English, whatever its case and punctuation, and
// is never sent to the agent; inside a longer sentence its words are only words. Over a note
// the person's voice paused, the wider words of voice-notes.js go on with it or stop it too.

import { base } from './voice-model.js';
import { followUp } from './voice-notes.js';

// The words of each command, the first of each language the one the orb names.
export const COMMANDS = [
  {
    id: 'send',
    label: 'Send the turn now',
    description: 'Sends what you said without waiting for the pause.',
    words: { pl: ['Koniec przekazu'], en: ['Over'] },
  },
  {
    id: 'add',
    label: 'Add to the queue',
    description: 'While the agent works, what you say next waits until it is done.',
    words: { pl: ['Dodaj jeszcze'], en: ['Add more'] },
  },
  {
    id: 'stop',
    label: 'Stop',
    description: 'Stops what is happening: a note or the answer being read, or the agent at work; what you say next is the new message.',
    words: { pl: ['Zatrzymaj', 'Zatrzymaj przetwarzanie'], en: ['Stop', 'Stop processing'] },
  },
  {
    id: 'on',
    label: 'Go on reading',
    description: 'Reads on the note your voice paused, from where it stopped.',
    words: { pl: ['Dalej'], en: ['Go on'] },
  },
];

const bare = (text) => String(text).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();

// The command a phrase is, or null: its words and nothing more. Going on reads only a note
// the person's voice paused (`held`); without one, its words go to the agent.
export function commandOf(text, held = false) {
  const said = bare(text);
  const found = COMMANDS.find(({ words }) => [...words.pl, ...words.en].some((each) => bare(each) === said))?.id ?? null;
  if (found !== null) return found !== 'on' || held ? found : null;
  return held ? followUp(text) : null;
}

// A command's words in the language listened in: Polish, or else English.
export function commandWords(id, language) {
  const { words } = COMMANDS.find((command) => command.id === id);
  return (words[base(language)] ?? words.en)[0];
}
