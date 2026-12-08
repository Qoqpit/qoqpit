// The browser's built-in speech, as the first implementation of the two interfaces of
// voice-model.js: listening through the Web Speech API's SpeechRecognition, where the
// browser has it, and speaking through its speechSynthesis. No key and no paid service;
// a later task can give other implementations of the same two interfaces. Listening runs
// the browser's own way; its on-device mode (`processLocally`, asked with `available()`)
// is not used, since a browser without it can fail at the very question.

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

  start({ language, onPartial, onPhrase, onEnd }) {
    const recognition = new this.Recognition();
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
    recognition.onerror = (event) => { error = event.error; };
    recognition.onend = () => {
      if (!stopped) onEnd(error);
    };
    try {
      recognition.start();
    } catch {
      stopped = true;
      queueMicrotask(() => onEnd('not-allowed'));
    }
    return {
      stop: () => {
        if (stopped) return;
        stopped = true;
        recognition.abort();
      },
    };
  }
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
