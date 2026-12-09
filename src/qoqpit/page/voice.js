// The browser's built-in speech, as the first implementation of the two interfaces of
// voice-model.js: listening through the Web Speech API's SpeechRecognition, where the
// browser has it, speaking through its speechSynthesis, and the conversation's tones through
// its Web Audio, made on this device. No key and no paid service;
// a later task can give other implementations of the same two interfaces. Listening runs
// the browser's own way; its on-device mode (`processLocally`, asked with `available()`)
// is not used, since a browser without it can fail at the very question. The level of the
// sound heard, for dictation's meter, is measured from the microphone where the browser lets
// the page open it (`getUserMedia`), and is left out where it does not.

// Why the microphone is not offered, or null when it is.
export function listeningAbsence(scope) {
  if (scope.SpeechRecognition === undefined && scope.webkitSpeechRecognition === undefined) {
    return 'this browser has no built-in listening.';
  }
  if (scope.isSecureContext === false) return 'the page is not served over HTTPS, so the browser does not let it listen.';
  return null;
}

export class BrowserListener {
  constructor(scope = window) {
    this.scope = scope;
    this.Recognition = scope.SpeechRecognition ?? scope.webkitSpeechRecognition;
    this.reason = listeningAbsence(scope);
    this.available = this.reason === null;
  }

  start({ language, onPartial, onPhrase, onEnd, onLevel = null, onStart = null }) {
    const recognition = new this.Recognition();
    let meter = null;
    let error = null;
    let stopped = false;
    recognition.lang = language;
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      let partial = '';
      for (let at = event.resultIndex; at < event.results.length; at += 1) {
        const result = event.results[at];
        if (result.isFinal) onPhrase(result[0].transcript);
        else partial += result[0].transcript;
      }
      onPartial(partial);
    };
    recognition.onaudiostart = () => onStart?.();
    recognition.onerror = (event) => { error = event.error; };
    recognition.onend = () => {
      meter?.stop();
      if (!stopped) onEnd(error);
    };
    try {
      recognition.start();
      if (onLevel !== null) meter = soundLevel(this.scope, onLevel);
    } catch {
      stopped = true;
      queueMicrotask(() => onEnd('not-allowed'));
    }
    return {
      stop: () => {
        meter?.stop();
        if (stopped) return;
        stopped = true;
        recognition.abort();
      },
    };
  }
}

// The level of the microphone's sound, from 0 to 1, given to `onLevel` on each frame while
// the browser lets the page open the microphone; nothing at all where it does not.
function soundLevel(scope, onLevel) {
  const devices = scope.navigator?.mediaDevices;
  const Context = scope.AudioContext ?? scope.webkitAudioContext;
  let over = false;
  let finish = () => {};
  if (!devices?.getUserMedia || Context === undefined) return { stop: () => {} };
  devices.getUserMedia({ audio: true }).then((stream) => {
    const tracks = () => stream.getTracks().forEach((track) => track.stop());
    if (over) return tracks();
    const audio = new Context();
    const analyser = audio.createAnalyser();
    analyser.fftSize = 512;
    audio.createMediaStreamSource(stream).connect(analyser);
    const samples = new Uint8Array(analyser.fftSize);
    let frame = 0;
    const measure = () => {
      analyser.getByteTimeDomainData(samples);
      let sum = 0;
      for (const sample of samples) sum += ((sample - 128) / 128) ** 2;
      onLevel(Math.min(1, 4 * Math.sqrt(sum / samples.length)));
      frame = scope.requestAnimationFrame(measure);
    };
    measure();
    finish = () => {
      scope.cancelAnimationFrame(frame);
      tracks();
      audio.close();
    };
  }).catch(() => {});
  return {
    stop: () => {
      over = true;
      finish();
      finish = () => {};
    },
  };
}

// The errors of an utterance that only say it was stopped.
const STOPPED = ['interrupted', 'canceled'];

export class BrowserSpeaker {
  constructor(scope = window) {
    this.synthesis = scope.speechSynthesis ?? null;
    this.Utterance = scope.SpeechSynthesisUtterance;
    this.available = this.synthesis !== null && this.Utterance !== undefined;
    this.found = new Map();
  }

  // `handler` is called when the device's voices arrive or change.
  onVoices(handler) {
    this.synthesis?.addEventListener('voiceschanged', handler);
  }

  voices() {
    if (!this.available) return [];
    const voices = this.synthesis.getVoices();
    this.found = new Map(voices.map((voice) => [voice.voiceURI, voice]));
    return voices.map((voice) => ({
      id: voice.voiceURI,
      name: voice.name,
      language: voice.lang,
      local: voice.localService,
      isDefault: voice.default,
    }));
  }

  utter(text, { language, voice, rate, onEnd }) {
    if (!this.available) {
      onEnd();
      return { stop: () => {} };
    }
    const utterance = new this.Utterance(text);
    utterance.lang = language;
    utterance.rate = rate;
    const own = voice === null ? undefined : this.found.get(voice.id);
    if (own !== undefined) utterance.voice = own;
    let over = false;
    const end = (error = null) => {
      if (over) return;
      over = true;
      onEnd(error);
    };
    utterance.onend = () => end();
    // Why: a reading cut short by the page or the browser is no failure of speech.
    utterance.onerror = (event) => end(STOPPED.includes(event?.error) ? null : event?.error ?? 'error');
    this.synthesis.speak(utterance);
    return {
      stop: () => {
        over = true;
        this.synthesis.cancel();
      },
    };
  }
}

// The tones that mark the conversation's turns, by their notes in hertz: two rising when
// listening starts, two falling when the turn is sent, one when the answer begins.
const TONES = { listen: [660, 880], sent: [587, 440], answer: [740] };
const NOTE = 0.09;

export class BrowserTones {
  constructor(scope = window) {
    this.Context = scope.AudioContext ?? scope.webkitAudioContext;
    this.context = null;
  }

  play(kind) {
    const notes = TONES[kind];
    if (this.Context === undefined || notes === undefined) return;
    try {
      this.context ??= new this.Context();
      const { context } = this;
      context.resume?.()?.catch?.(() => {});
      const at = context.currentTime + 0.02;
      notes.forEach((frequency, index) => {
        const tone = context.createOscillator();
        const level = context.createGain();
        const from = at + index * NOTE;
        tone.type = 'sine';
        tone.frequency.value = frequency;
        level.gain.setValueAtTime(0, from);
        level.gain.linearRampToValueAtTime(0.2, from + 0.012);
        level.gain.exponentialRampToValueAtTime(0.0001, from + NOTE + 0.02);
        tone.connect(level);
        level.connect(context.destination);
        tone.start(from);
        tone.stop(from + NOTE + 0.03);
      });
    } catch {
      // Why: a browser that cannot play a tone leaves the conversation as it is.
    }
  }
}
