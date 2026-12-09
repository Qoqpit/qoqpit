// Listening with a voice engine that writes down recordings (voice-engines.js), as the
// listener of voice-model.js: the microphone's sound is cut at the person's pauses, as the
// Ona cockpit cuts it, and each piece is written down while they go on speaking, so a phrase
// arrives a moment after its pause. A piece is a 16-bit mono WAV file of about 16 kHz, which
// is all speech needs. Besides the listener's own callbacks, `onBusy(busy)` says while speech
// is heard or a piece is still being written down, and the handle's `finish()` stops
// listening and resolves once what was said up to then has arrived.

import { spokenWords } from './voice-words.js';

export const RATE = 16000;
// Seconds: the sound kept before speech starts, so that the first word is whole; the speech
// a piece needs, less being a click or a breath; the pause that cuts a piece; the longest.
const LEAD = 0.4;
const SPEECH = 0.25;
const CUT = 0.8;
const LONGEST = 30;
// The quietest level taken for speech, and how far over the room's noise speech is.
const FLOOR = 0.008;
const OVER = 3;
const QUIETEST = 0.012;

export function levelOf(samples) {
  let sum = 0;
  for (const sample of samples) sum += sample * sample;
  return samples.length === 0 ? 0 : Math.sqrt(sum / samples.length);
}

// The pieces of what is heard, cut at pauses: `feed(samples, seconds)` takes the next block
// of sound and gives a finished piece (its blocks) or null; `end()` gives what is under way.
// The room's own noise is measured while nobody speaks, and speech is what rises well over
// it.
export class Pieces {
  constructor({ cut = CUT } = {}) {
    this.cut = cut;
    this.floor = FLOOR;
    this.lead = [];
    this.piece = null;
  }

  get speaking() {
    return this.piece !== null;
  }

  feed(samples, seconds) {
    const level = levelOf(samples);
    const loud = level > Math.max(this.floor * OVER, QUIETEST);
    const block = { samples, seconds };
    if (this.piece === null) {
      if (!loud) {
        this.floor = this.floor * 0.95 + level * 0.05;
        this.lead.push(block);
        while (this.lead.reduce((sum, each) => sum + each.seconds, 0) > LEAD) this.lead.shift();
        return null;
      }
      this.piece = { blocks: [...this.lead, block], voiced: seconds, quiet: 0, length: 0 };
      this.piece.length = this.piece.blocks.reduce((sum, each) => sum + each.seconds, 0);
      this.lead = [];
      return null;
    }
    const { piece } = this;
    piece.blocks.push(block);
    piece.length += seconds;
    if (loud) {
      piece.voiced += seconds;
      piece.quiet = 0;
    } else {
      piece.quiet += seconds;
    }
    return piece.quiet >= this.cut || piece.length >= LONGEST ? this.end() : null;
  }

  end() {
    const { piece } = this;
    this.piece = null;
    return piece !== null && piece.voiced >= SPEECH ? piece.blocks.map((block) => block.samples) : null;
  }
}

// Sound as a 16-bit mono WAV file, brought down from `rate` to about 16 kHz.
export function wavOf(blocks, rate) {
  const step = Math.max(1, Math.floor(rate / RATE));
  const length = Math.floor(blocks.reduce((sum, block) => sum + block.length, 0) / step);
  const view = new DataView(new ArrayBuffer(44 + length * 2));
  const text = (at, word) => [...word].forEach((letter, index) => view.setUint8(at + index, letter.charCodeAt(0)));
  const out = Math.round(rate / step);
  text(0, 'RIFF');
  view.setUint32(4, 36 + length * 2, true);
  text(8, 'WAVE');
  text(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, out, true);
  view.setUint32(28, out * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, 'data');
  view.setUint32(40, length * 2, true);
  let at = 44;
  let sum = 0;
  let count = 0;
  for (const block of blocks) {
    for (const sample of block) {
      sum += sample;
      count += 1;
      if (count === step) {
        if (at < view.byteLength) view.setInt16(at, Math.max(-1, Math.min(1, sum / step)) * 0x7fff, true);
        at += 2;
        sum = 0;
        count = 0;
      }
    }
  }
  return new Blob([view], { type: 'audio/wav' });
}

// Why the microphone cannot be recorded here, or null.
export function captureAbsence(scope) {
  if (!scope.navigator?.mediaDevices?.getUserMedia) return 'this browser does not let the page record the microphone.';
  if ((scope.AudioContext ?? scope.webkitAudioContext) === undefined) return 'this browser cannot process sound.';
  if (scope.isSecureContext === false) return 'the page is not served over HTTPS, so the browser does not let it record.';
  return null;
}

// The microphone's sound, a block at a time, to `onBlock(samples, rate)`.
async function openMicrophone(scope, onBlock) {
  const stream = await scope.navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
  const Context = scope.AudioContext ?? scope.webkitAudioContext;
  const context = new Context();
  context.resume?.()?.catch?.(() => {});
  const source = context.createMediaStreamSource(stream);
  const node = context.createScriptProcessor(4096, 1, 1);
  const silent = context.createGain();
  silent.gain.value = 0;
  node.onaudioprocess = (event) => onBlock(new Float32Array(event.inputBuffer.getChannelData(0)), context.sampleRate);
  source.connect(node);
  node.connect(silent);
  silent.connect(context.destination);
  return {
    rate: context.sampleRate,
    stop: () => {
      node.onaudioprocess = null;
      source.disconnect();
      node.disconnect();
      stream.getTracks().forEach((track) => track.stop());
      context.close().catch(() => {});
    },
  };
}

export class RecordingListener {
  // `transcribe(wav, language)` gives what was said in a piece; `onFailure(error)`, given to
  // `start`, learns of a piece that could not be written down, else listening ends.
  constructor({ transcribe, scope = window, open = openMicrophone }) {
    this.transcribe = transcribe;
    this.scope = scope;
    this.open = open;
    this.reason = captureAbsence(scope);
    this.available = this.reason === null;
  }

  start({ language, onPhrase, onEnd, onLevel = null, onStart = null, onBusy = null, onFailure = null }) {
    const pieces = new Pieces();
    const state = { capture: null, stopped: false, finishing: false, pending: 0, chain: Promise.resolve(), failed: false };
    const busy = () => onBusy?.(pieces.speaking || state.pending > 0);
    const heard = ({ text, error }) => {
      state.pending -= 1;
      if (state.failed || (state.stopped && !state.finishing)) return;
      if (error === undefined) {
        const said = spokenWords(text);
        if (said !== '') onPhrase(said);
      } else {
        state.failed = true;
        if (onFailure === null) onEnd('network');
        else onFailure(error);
        return;
      }
      busy();
    };
    const send = (blocks, rate) => {
      state.pending += 1;
      const written = this.transcribe(wavOf(blocks, rate), language).then((text) => ({ text }), (error) => ({ error }));
      state.chain = state.chain.then(() => written).then(heard);
    };
    const block = (samples, rate) => {
      if (state.stopped) return;
      onLevel?.(Math.min(1, 4 * levelOf(samples)));
      const was = pieces.speaking;
      const piece = pieces.feed(samples, samples.length / rate);
      if (piece !== null) send(piece, rate);
      if (was !== pieces.speaking || piece !== null) busy();
    };
    this.open(this.scope, block).then((capture) => {
      if (state.stopped) {
        capture.stop();
        return;
      }
      state.capture = capture;
      onStart?.();
    }, (error) => {
      if (state.stopped) return;
      state.stopped = true;
      onEnd(error?.name === 'NotAllowedError' ? 'not-allowed' : 'audio-capture');
    });
    return {
      stop: () => {
        state.stopped = true;
        state.capture?.stop();
      },
      finish: () => {
        if (state.stopped) return state.chain.then(() => {});
        state.stopped = true;
        state.finishing = true;
        state.capture?.stop();
        const rest = pieces.end();
        if (rest !== null && state.capture !== null) send(rest, state.capture.rate);
        return state.chain.then(() => onBusy?.(false));
      },
    };
  }
}
