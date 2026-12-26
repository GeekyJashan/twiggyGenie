/**
 * Speech in and speech out, via the browser's own Web Speech API.
 *
 * No backend, no dependency, no audio ever leaving the page except to the
 * browser's own recogniser. Support is uneven - Chrome and Edge have
 * recognition, Firefox does not - so every entry point here is feature
 * detected and the UI simply hides what the browser cannot do.
 *
 * `en-IN` rather than `en-US`: the catalogue is Indian food in Indian
 * cities, and "Mysore Masala Dosa" or "paneer" survive the Indian English
 * model far better. It also copes with the Hinglish the app already
 * answers in, which `en-US` mangles into nonsense.
 */

export const RECOGNITION_LANG = "en-IN";

type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  onstart: (() => void) | null;
};

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<
    ArrayLike<{ transcript: string }> & { isFinal: boolean }
  >;
}

function recognitionClass(): (new () => SpeechRecognitionLike) | null {
  const w = window as unknown as Record<string, unknown>;
  return (w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null) as
    | (new () => SpeechRecognitionLike)
    | null;
}

export function speechInputSupported(): boolean {
  return recognitionClass() !== null;
}

export function speechOutputSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

export interface Listener {
  stop: () => void;
}

/**
 * Listen once and report what was heard.
 *
 * `onPartial` fires as the user is still speaking so the composer can show
 * the words landing - without it the UI looks frozen for the several
 * seconds an order takes to say. `onFinal` fires once, with the whole
 * utterance.
 */
export function listen({
  onPartial,
  onFinal,
  onError,
  onEnd,
}: {
  onPartial: (text: string) => void;
  onFinal: (text: string) => void;
  onError: (message: string) => void;
  onEnd: () => void;
}): Listener | null {
  const Recognition = recognitionClass();
  if (!Recognition) return null;

  const recogniser = new Recognition();
  recogniser.lang = RECOGNITION_LANG;
  // One utterance per press: an order is a sentence, not a dictation
  // session, and continuous mode keeps the microphone open long after the
  // user has finished talking.
  recogniser.continuous = false;
  recogniser.interimResults = true;
  recogniser.maxAlternatives = 1;

  let settled = "";

  recogniser.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const result = event.results[i];
      const text = result[0]?.transcript ?? "";
      if (result.isFinal) settled += text;
      else interim += text;
    }
    const whole = (settled + interim).trim();
    if (whole) onPartial(whole);
  };

  recogniser.onerror = (event) => {
    // "aborted" is what a deliberate stop() looks like, and "no-speech" is
    // someone pressing the button and changing their mind. Neither is worth
    // an error message.
    if (event.error === "aborted" || event.error === "no-speech") return;
    onError(
      event.error === "not-allowed"
        ? "Microphone blocked. Allow it in the address bar to order by voice."
        : `Could not hear that (${event.error}).`,
    );
  };

  recogniser.onend = () => {
    const whole = settled.trim();
    if (whole) onFinal(whole);
    onEnd();
  };

  try {
    recogniser.start();
  } catch {
    return null; // already running; the caller's state will resync on end
  }
  return { stop: () => recogniser.abort() };
}

/**
 * Read a reply aloud.
 *
 * Markdown and the itemised bill are stripped: the bill is already rendered
 * on screen, and hearing "pipe one pipe Mysore Masala Dosa pipe ₹272" is
 * worse than hearing nothing. What is left is the sentence a person would
 * actually say.
 */
export function speak(text: string, onDone?: () => void): void {
  if (!speechOutputSupported()) return;
  const clean = forSpeech(text);
  if (!clean) {
    onDone?.();
    return;
  }
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = RECOGNITION_LANG;
  utterance.rate = 1.05;
  const voice = indianVoice();
  if (voice) utterance.voice = voice;
  utterance.onend = () => onDone?.();
  utterance.onerror = () => onDone?.();
  window.speechSynthesis.speak(utterance);
}

/**
 * The best available en-IN voice, or null to let the browser choose.
 *
 * `getVoices()` is populated asynchronously and returns an empty array on a
 * cold page - measured here, it was empty on first call and 199 entries a
 * moment later. Reading it once at startup therefore silently never finds
 * the Indian voice and every reply comes out in the default American one.
 * So it is re-read until it answers, and the result cached.
 */
let cachedVoice: SpeechSynthesisVoice | null | undefined;

function indianVoice(): SpeechSynthesisVoice | null {
  if (cachedVoice !== undefined) return cachedVoice;
  const voices = window.speechSynthesis.getVoices();
  if (!voices.length) return null; // not loaded yet; try again next utterance
  cachedVoice =
    voices.find((v) => v.lang === RECOGNITION_LANG) ??
    voices.find((v) => v.lang.replace("_", "-") === RECOGNITION_LANG) ??
    null;
  return cachedVoice;
}

/** Nudge the browser into loading its voice list before the first reply. */
export function primeVoices(): void {
  if (!speechOutputSupported()) return;
  window.speechSynthesis.getVoices();
  window.speechSynthesis.addEventListener(
    "voiceschanged",
    () => {
      cachedVoice = undefined;
      indianVoice();
    },
    { once: true },
  );
}

export function stopSpeaking(): void {
  if (speechOutputSupported()) window.speechSynthesis.cancel();
}

/** Prose only, with the symbols a synthesiser reads out literally removed. */
export function forSpeech(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/^\s*[|>].*$/gm, " ")        // tables and quotes
    // Bullets become sentences. Joined with a space they run together into
    // "Pani Puri 92 rupees Kadai Paneer 272 rupees" with no pause at all.
    .replace(/^\s*[-*+]\s+/gm, ". ")
    .replace(/[*_`#]/g, "")               // emphasis and headings
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    // The digit group must not end on a comma, or "₹272, here" is read as
    // "272, rupees here" - the comma is punctuation, not part of the price.
    .replace(/₹\s?(\d+(?:,\d+)*)/g, "$1 rupees")
    // A paragraph break is a full stop to the ear; without this the last
    // bullet runs straight into the sentence after it.
    .replace(/\n\s*\n/g, ". ")
    .replace(/\s+/g, " ")
    .replace(/\.\s*\./g, ".")
    .replace(/\s+([.,!?])/g, "$1")   // tidy the punctuation we just moved
    .replace(/^\.\s*/, "")
    .trim();
}
