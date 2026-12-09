// Stand-ins for the browser's listening and speaking, put in place before the page loads,
// so that the page's own browser implementations (voice.js) run against them. The test
// says what is heard with `__voice.hear(text, final)` and reads what was spoken from
// `__voice.spoken` and the tones played from `__voice.tones`; an utterance ends by itself
// after `__voice.speakFor` milliseconds. Listening opens the microphone at once, unless the
// test sets `__voice.refuse` to the error the browser refuses it with ('not-allowed').
(() => {
  const voice = { recognitions: [], spoken: [], cancels: 0, speakFor: 60, current: null, keyAt: null, cancelledAt: null, refuse: null };
  addEventListener('keydown', () => { voice.keyAt = performance.now(); }, true);

  class StandInRecognition {
    constructor() {
      this.lang = '';
      this.continuous = false;
      this.interimResults = false;
      this.results = [];
      this.started = false;
      this.over = false;
      voice.recognitions.push(this);
    }

    start() {
      this.started = true;
      const refuse = voice.refuse;
      setTimeout(() => {
        if (this.over) return;
        if (refuse === null) {
          this.onaudiostart?.();
          return;
        }
        this.onerror?.({ error: refuse });
        this.end();
      }, 0);
    }

    abort() {
      this.end();
    }

    stop() {
      this.end();
    }

    end() {
      if (this.over) return;
      this.over = true;
      this.onend?.();
    }
  }

  voice.listening = () => voice.recognitions.filter((r) => r.started && !r.over);
  voice.hear = (text, final) => {
    const recognition = voice.listening().at(-1);
    const result = Object.assign([{ transcript: text, confidence: 0.9 }], { isFinal: final });
    const last = recognition.results.length - 1;
    const at = last >= 0 && !recognition.results[last].isFinal ? last : last + 1;
    recognition.results[at] = result;
    recognition.onresult({ resultIndex: at, results: recognition.results });
  };

  const voices = [
    { voiceURI: 'pl-zosia', name: 'Zosia', lang: 'pl-PL', localService: true, default: false },
    { voiceURI: 'en-samantha', name: 'Samantha', lang: 'en-US', localService: true, default: true },
  ];
  const synthesis = new EventTarget();
  synthesis.getVoices = () => voices;
  synthesis.speak = (utterance) => {
    voice.spoken.push({ text: utterance.text, lang: utterance.lang, voice: utterance.voice?.name ?? null, rate: utterance.rate });
    voice.current = utterance;
    setTimeout(() => {
      if (voice.current !== utterance) return;
      voice.current = null;
      utterance.onend?.();
    }, voice.speakFor);
  };
  synthesis.cancel = () => {
    voice.cancels += 1;
    voice.cancelledAt = performance.now();
    const utterance = voice.current;
    voice.current = null;
    utterance?.onerror?.({ error: 'interrupted' });
  };
  class StandInUtterance {
    constructor(text) {
      this.text = text;
    }
  }
  // The conversation's tones: each note started is kept by its frequency in `tones`.
  voice.tones = [];
  const ramp = () => {};
  class StandInAudioContext {
    constructor() {
      this.currentTime = 0;
      this.destination = {};
    }

    resume() {
      return Promise.resolve();
    }

    createOscillator() {
      const note = { frequency: { value: 0 }, connect: () => {}, stop: () => {} };
      note.start = () => voice.tones.push(note.frequency.value);
      return note;
    }

    createGain() {
      return { gain: { setValueAtTime: ramp, linearRampToValueAtTime: ramp, exponentialRampToValueAtTime: ramp }, connect: () => {} };
    }
  }
  window.AudioContext = StandInAudioContext;
  Object.defineProperty(window, 'speechSynthesis', { value: synthesis, configurable: true });
  window.SpeechSynthesisUtterance = StandInUtterance;
  window.SpeechRecognition = StandInRecognition;
  window.__voice = voice;
})();
