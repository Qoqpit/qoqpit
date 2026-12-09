// What a speech service wrote down, cleaned as the Ona cockpit cleans it before it is taken
// as said: Whisper, given silence or a room's noise, writes the captions of the films it
// learned from, sounds in brackets, a lone thank-you or one phrase over and over; none of
// them was said.

const STOCK_CAPTIONS = /(Субтитры (сделал|создавал|подогнал)[^.!?]*|Продолжение следует|Редактор субтитров[^.!?]*|Napisy (stworzone|wykonane) przez[^.!?]*|Thanks for watching!?|Dziękuję za uwagę|Dzięki za oglądanie!?|Dziękuję za (obejrzenie|oglądanie)!?|Napisy\s*\/?\s*WYTFURNIA\.PL|Odwiedź:?\s*WYTFURNIA\.PL\S*|WYTFURNIA\.PL\S*|Subtitles by[^.!?]*|Amara\.org\S*)[.!?…]*/giu;
const THANKS_PL = '(?:(?:wielkie |bardzo |serdecznie )?(?:dzięki|dziękuję|dziękuje|dziękujemy)(?: (?:bardzo|wam|ci|państwu|serdecznie|wszystkim|jeszcze raz))*)';
const THANKS_EN = '(?:(?:thank you|thanks|thank u)(?: (?:so much|very much|a lot|all|everyone|guys|again))*)';
const SEE_YOU_PL = 'do (?:zobaczenia|usłyszenia|następnego)(?: razu)?(?: w (?:następnym|kolejnym) (?:odcinku|filmie|materiale|nagraniu))?';
const FILLER = new RegExp(`^(?:${[
  `${THANKS_PL}(?: za (?:uwagę|wysłuchanie|obejrzenie|oglądanie|słuchanie|wspólne oglądanie|ten odcinek|ten film|odcinek|film|dziś|dzisiaj|wszystko))?(?: i ${SEE_YOU_PL})?`,
  `${SEE_YOU_PL}(?: pa)?`,
  '(?:pa pa|papa|trzymajcie się|miłego (?:dnia|wieczoru|oglądania))',
  '(?:(?:za)?subskrybuj(?:cie)?(?: (?:kanał|nas|mnie))?|zostaw(?:cie)? (?:łapkę|lajka|suba)|kliknij(?:cie)? dzwoneczek|daj(?:cie)? (?:łapkę|lajka|suba))(?: (?:i|oraz) .*)?',
  '(?:napisy|tłumaczenie|transkrypcja|korekta|synchronizacja)(?: i (?:napisy|tłumaczenie|korekta|synchronizacja))* (?:wykonał|wykonała|wykonali|wykonane|stworzył|stworzyła|stworzone|przygotował|przygotowała|przygotowane|zrobił|zrobiła|przez|by)(?: .*)?',
  `${THANKS_EN}(?: for (?:watching|listening|viewing|your attention|tuning in|joining))?(?: and see you (?:next time|soon|later|in the next (?:one|video|episode)))?`,
  'see you (?:next time|soon|later|in the next (?:one|video|episode))',
  '(?:bye|bye bye|goodbye|you)',
  '(?:please )?(?:subscribe|like and subscribe|dont forget to (?:like|subscribe)(?: and subscribe)?|hit the bell)(?: (?:to (?:the|my|our) channel|for more))?',
  '(?:subtitles|captions|transcription|translation|transcribed|translated|subtitled)(?: (?:by|and|provided))(?: .*)?',
].join('|')})$`, 'u');

const plain = (text) => text.toLowerCase().replace(/[^\p{L}\p{N} ]/gu, '').replace(/\s+/g, ' ').trim();
const split = (text) => text.replace(/\s+/g, ' ').trim().split(/(?<=[.!?…])\s+/).filter(Boolean);

// A text without the closing formulas and credits at its start and end.
function edgeless(text) {
  const said = split(text);
  while (said.length > 0 && FILLER.test(plain(said[0]))) said.shift();
  while (said.length > 0 && FILLER.test(plain(said.at(-1)))) said.pop();
  return said.join(' ');
}

// The words said in what a service wrote down: captions, bracketed sounds and the formulas
// at the edges dropped, a text that is mostly one phrase repeated taken as nothing, and a
// phrase repeated three times or more at the end cut off.
export function spokenWords(text) {
  const words = edgeless(edgeless(String(text)).replace(STOCK_CAPTIONS, ' ')).replace(/\*[^*]*\*|\[[^\]]*\]/g, ' ').replace(/\s+/g, ' ').trim();
  const said = split(words);
  const kept = said.map(plain);
  if (said.length >= 3 && new Set(kept).size <= Math.ceil(said.length / 3)) return '';
  let end = said.length;
  while (end >= 3 && kept[end - 1] === kept[end - 2] && kept[end - 2] === kept[end - 3]) {
    const run = kept[end - 1];
    while (end > 0 && kept[end - 1] === run) end -= 1;
  }
  return edgeless(said.slice(0, end).join(' '));
}
