// A stand-in for the microphone a voice engine records (voice-capture.js), put in place after
// voice_stand_ins.js, whose AudioContext it extends: `getUserMedia` gives a stream of no
// sound, and `__mic.say(seconds, quiet)` plays into the newest recording that many seconds
// of speech-like sound, then `quiet` seconds of silence, in the browser's blocks of 4096
// samples at 48 kHz.
(() => {
  const mic = { nodes: [], opened: 0, stopped: 0 };
  const stream = { getTracks: () => [{ stop: () => { mic.stopped += 1; } }] };
  Object.defineProperty(navigator, 'mediaDevices', {
    value: { getUserMedia: async () => { mic.opened += 1; return stream; } },
    configurable: true,
  });
  const context = window.AudioContext.prototype;
  Object.defineProperty(context, 'sampleRate', { get: () => 48000, configurable: true });
  context.createMediaStreamSource = () => ({ connect: () => {}, disconnect: () => {} });
  context.createScriptProcessor = () => {
    const node = { connect: () => {}, disconnect: () => {}, onaudioprocess: null };
    mic.nodes.push(node);
    return node;
  };
  context.close = () => Promise.resolve();
  const block = (node, level) => {
    const samples = Float32Array.from({ length: 4096 }, (_, at) => level * Math.sin(at / 5));
    node.onaudioprocess?.({ inputBuffer: { getChannelData: () => samples } });
  };
  mic.say = (seconds, quiet = 1.2) => {
    const node = mic.nodes.at(-1);
    for (let at = 0; at < seconds; at += 4096 / 48000) block(node, 0.3);
    for (let at = 0; at < quiet; at += 4096 / 48000) block(node, 0);
  };
  mic.recording = () => mic.nodes.filter((node) => node.onaudioprocess !== null).length;
  window.__mic = mic;
})();
