// What the orb (voice-orb.js) shows of the conversation mode of voice-talk.js, which knows
// nothing of the page.

// What the orb shows of the conversation mode: the session's name; the orb's `phase`
// (ready while muted, listening, hearing while words come, sending, thinking while the
// agent works on the turn, speaking); `said`, what was heard or the part being read,
// quoted; `status`, the step in words; `state`, the phase in words for a screen reader;
// what a press on the orb does (`press`, none while it waits); and the error.
export function talkView(talk) {
  const { phase, muted } = talk;
  const quote = (text) => (text === '' ? '' : `“${text}”`);
  const heard = talk.heard;
  const note = talk.reading?.title ?? null;
  const queued = talk.last?.delivery === 'queued';
  const listening = talk.held === null ? 'Listening…' : 'Paused the note. Say “go on” or “stop”';
  const shown = {
    listening: muted
      ? { phase: 'ready', status: 'Muted. Press the ball to talk', press: 'Talk' }
      : { phase: heard === '' ? 'listening' : 'hearing', status: listening, said: quote(heard), press: heard === '' ? 'Pause listening' : 'Send now' },
    sending: { phase: 'sending', status: 'Sending…', said: quote(talk.last?.text ?? '') },
    answering: { phase: 'thinking', status: queued ? 'Queued until the agent is free' : 'Thinking…' },
    speaking: {
      phase: 'speaking',
      status: note === null ? 'Speaking. Speak or press a key to stop' : `Reading “${note}”. Speak to pause it`,
      said: quote(talk.reader.piece ?? ''),
      press: 'Stop reading',
    },
  }[phase] ?? { phase: 'ready', status: '' };
  const states = {
    ready: 'Muted',
    listening: 'Listening',
    hearing: 'Hearing you',
    sending: 'Sending your turn',
    thinking: queued ? 'Your turn waits until the agent is free' : 'The agent is working',
    speaking: note === null ? 'Speaking the answer' : `Reading the note “${note}”`,
  };
  const state = phase === 'off' ? '' : states[shown.phase];
  return { name: talk.session?.name ?? '', said: '', press: null, muted, ...shown, state, error: talk.error };
}
