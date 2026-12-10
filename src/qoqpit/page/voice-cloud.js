// The cloud voice services the Settings' Voice engine offers beside the browser, as the Ona
// cockpit has them: ElevenLabs and DeepInfra read aloud, ElevenLabs, DeepInfra and Groq
// write speech down. The page asks each service itself with the key kept on this device
// (voice-engines.js); nothing goes through the kernel. A service's answer that is not a
// success becomes a `ServiceError`, `refused` when the service refused the key.

import { pieces } from './voice-model.js';

const ELEVEN = 'https://api.elevenlabs.io/v1';
const DEEPINFRA_API = 'https://api.deepinfra.com/v1';
const DEEPINFRA = `${DEEPINFRA_API}/inference`;
const GROQ = 'https://api.groq.com/openai/v1';
// ElevenLabs' George and Sarah, which every account has; read in until the account's own
// voices are known.
const ELEVEN_VOICES = [
  { id: 'JBFqnCBsd6RMkjVDRZzb', name: 'George (male)', isDefault: true, gender: 'man' },
  { id: 'EXAVITQu4vr4xnSDxMaL', name: 'Sarah (female)', isDefault: false, gender: 'woman' },
];
// Whose voice an account's voice is, as ElevenLabs labels it.
const GENDERS = { female: 'woman', male: 'man' };
// Chatterbox's own voice, read without a voice id.
export const CHATTERBOX = 'chatterbox';
export const ELEVEN_MODELS = [
  { id: 'eleven_flash_v2_5', label: 'Flash v2.5 (default): starts at once, half a credit a character' },
  { id: 'eleven_multilingual_v2', label: 'Multilingual v2: the richest sound, a credit a character' },
];
// The languages a cloud voice reads; each of its voices reads both.
const LANGUAGES = ['pl', 'en'];

export class ServiceError extends Error {
  constructor(message, { refused = false } = {}) {
    super(message);
    this.refused = refused;
  }
}

// The services by id: their names, what each does, where its key comes from, and the part
// sizes of their reading (`short` for a service that takes a second or two a part however
// short, whose first part is one sentence).
export const SERVICES = {
  elevenlabs: {
    name: 'ElevenLabs',
    listening: 'ElevenLabs (Scribe)',
    speaks: true,
    listens: true,
    short: false,
    keyFrom: 'elevenlabs.io → Developers → API keys, with Text to Speech, Speech to Text and Voices allowed',
    about: 'Sounds far more natural, also on an iPhone, and starts within a fraction of a second; paid by your plan\'s credits.',
  },
  deepinfra: {
    name: 'DeepInfra',
    listening: 'DeepInfra (Whisper)',
    speaks: true,
    listens: true,
    short: true,
    keyFrom: 'deepinfra.com → Dashboard → API keys',
    about: 'Chatterbox reads Polish and English for about a dollar per million characters, a second or two slower; Whisper writes down for a fraction of a cent a minute.',
  },
  groq: {
    name: 'Groq',
    listening: 'Groq (Whisper)',
    speaks: false,
    listens: true,
    short: false,
    keyFrom: 'console.groq.com → API Keys',
    about: 'Whisper writes down quickly, with a free tier; it reads nothing aloud.',
  },
};

// What a service said when it answered with an error, as the cockpit says it.
export async function serviceError(answer, name) {
  const body = await answer.json().catch(() => null);
  const detail = body?.detail ?? body?.error ?? null;
  const said = detail?.message ?? detail?.error ?? (typeof detail === 'string' ? detail : '');
  const refused = answer.status === 401 || answer.status === 403;
  const lead = refused ? `${name} refused the API key` : `${name} answered ${answer.status}`;
  return new ServiceError(said ? `${lead}: ${said}` : lead, { refused });
}

// The parts a service reads a text in, as the cockpit cuts them: the next part is asked for
// while one plays. For a short service the first part is one sentence, the second at most
// 250 characters and the rest 600; for ElevenLabs the first about 220, the second 300 and
// the rest 2000.
export function serviceParts(spoken, short) {
  const parts = [];
  for (const sentence of short ? pieces(spoken, 600).flatMap(sentences) : pieces(spoken, 220)) {
    const room = short ? ([0, 250][parts.length - 1] ?? 600) : parts.length === 1 ? 300 : 2000;
    if (parts.length > 0 && parts.at(-1).length + sentence.length + 1 < room) parts[parts.length - 1] += ` ${sentence}`;
    else parts.push(sentence);
  }
  return parts;
}

function sentences(piece) {
  return piece.split(/(?<=[.!?…])\s+/).filter(Boolean);
}

// The voices of a service as a speaker gives them (voice-model.js), each reading both
// languages and saying whose voice it is where the service knows: those of the account when
// known, else the service's own.
export function serviceVoices(service, account = null) {
  const name = SERVICES[service].name;
  const own = service === 'elevenlabs'
    ? ELEVEN_VOICES
    : [{ id: CHATTERBOX, name: 'Chatterbox\'s own voice', isDefault: true }];
  const listed = account === null ? own : [...own.filter((voice) => service !== 'elevenlabs' || !account.some((each) => each.id === voice.id)), ...account];
  return LANGUAGES.flatMap((language) => listed.map((voice) => ({
    id: voice.id,
    name: voice.name,
    language,
    local: false,
    service: name,
    isDefault: Boolean(voice.isDefault),
    gender: voice.gender ?? null,
  })));
}

// The account's own voices, by name.
export async function accountVoices(service, key, fetcher = fetch) {
  const address = service === 'elevenlabs' ? `${ELEVEN}/voices` : `${DEEPINFRA_API}/voices`;
  const answer = await fetcher(address, { headers: authorization(service, key) });
  if (!answer.ok) throw await serviceError(answer, SERVICES[service].name);
  const voices = (await answer.json()).voices ?? [];
  return voices
    .map((voice) => ({
      id: voice.voice_id,
      name: voice.labels?.gender ? `${voice.name} (${voice.labels.gender})` : voice.name,
      isDefault: false,
      gender: GENDERS[voice.labels?.gender] ?? null,
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

function authorization(service, key) {
  return service === 'elevenlabs' ? { 'xi-api-key': key } : { Authorization: `Bearer ${key}` };
}

// One part read aloud by `service` in `voice`, as a recording.
export async function serviceSpeech(service, part, { key, language, voice, model, signal, fetcher = fetch }) {
  if (service === 'deepinfra') {
    const body = { text: part, language_id: language, response_format: 'mp3', ...(voice && voice !== CHATTERBOX ? { voice_id: voice } : {}) };
    const answer = await fetcher(`${DEEPINFRA}/ResembleAI/chatterbox-multilingual`, {
      method: 'POST', signal, headers: { ...authorization(service, key), 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    if (!answer.ok) throw await serviceError(answer, 'DeepInfra');
    if (!(answer.headers.get('content-type') ?? '').includes('json')) return answer.blob();
    const audio = (await answer.json()).audio ?? '';
    return (await fetcher(audio.startsWith('data:') ? audio : `data:audio/mpeg;base64,${audio}`)).blob();
  }
  const chosen = model || ELEVEN_MODELS[0].id;
  const body = { text: part, model_id: chosen, ...(chosen.startsWith('eleven_flash') ? { language_code: language } : {}) };
  const answer = await fetcher(`${ELEVEN}/text-to-speech/${encodeURIComponent(voice || ELEVEN_VOICES[0].id)}?output_format=mp3_44100_128`, {
    method: 'POST', signal, headers: { ...authorization(service, key), 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!answer.ok) throw await serviceError(answer, 'ElevenLabs');
  return answer.blob();
}

// What was said in a recording, written down by `service` in `language` ('pl', 'en').
export async function serviceTranscript(service, audio, { key, language, signal, fetcher = fetch }) {
  const form = new FormData();
  if (service === 'elevenlabs') {
    form.append('model_id', 'scribe_v2');
    form.append('tag_audio_events', 'false');
  }
  if (service === 'groq') {
    form.append('model', 'whisper-large-v3');
    form.append('temperature', '0');
  }
  if (language) form.append(service === 'elevenlabs' ? 'language_code' : 'language', language);
  form.append(service === 'deepinfra' ? 'audio' : 'file', audio, 'speech.wav');
  const address = { elevenlabs: `${ELEVEN}/speech-to-text`, deepinfra: `${DEEPINFRA}/openai/whisper-large-v3`, groq: `${GROQ}/audio/transcriptions` }[service];
  const answer = await fetcher(address, { method: 'POST', signal, headers: authorization(service, key), body: form });
  if (!answer.ok) throw await serviceError(answer, SERVICES[service].name);
  const result = await answer.json();
  return String(result.text ?? '').trim();
}
