import { takesDictation, type OverlayState } from "../core/overlayState";
import type { Language } from "../settings/api";

/** A locale, or where to read the current one: "My language" can change while the bar is open. */
export type Locale = string | (() => string);
const localeNow = (locale: Locale): string => (typeof locale === "string" ? locale : locale());

/** Each picked language's region when the system's own locale is another language. */
const REGIONS: Record<Exclude<Language, "auto">, string> = {
  en: "en-US",
  "zh-CN": "zh-CN",
  ja: "ja-JP",
  ko: "ko-KR",
  es: "es-ES",
  fr: "fr-FR",
  de: "de-DE",
};

/**
 * The locale speech recognition listens in: the system's for Automatic, as before; for a picked language the system's
 * own when it is that language (English as in en-GB keeps its region), else the language's usual one. Chinese is
 * always zh-CN: the pick is Simplified Chinese.
 */
export function speechLocale(language: Language | undefined, system: string): string {
  if (language === undefined || language === "auto") return system;
  if (language === "zh-CN") return REGIONS[language];
  return system.split("-")[0]?.toLowerCase() === language ? system : REGIONS[language];
}

/** Something that turns speech into text. The bar does not care which engine it is. */
export interface SpeechSource {
  readonly available: boolean;
  /**
   * `ended` hears listening that stopped on its own, with why. A lasting stop leaves the source unavailable; after a
   * passing one it stays available, and the next `start` tries again. `onSound` hears that the microphone is open and
   * quiet (false), when sound that may be speech begins (true) and ends, before there are words for it, and that nothing
   * is heard now (null). `resumed` hears that it listens again after a stop that it got over by itself. `paused` hears that
   * the recognizer begins anew: a sentence without a final result goes on in the texts that follow, which lack its words.
   */
  start(onText: (text: string, final: boolean) => void, ended?: (reason: string) => void, onSound?: (on: boolean | null) => void, resumed?: () => void, paused?: () => void): void;
  /** Whether it calls `onSound`. */
  readonly tellsSound?: boolean;
  /** Whether a short pause already gives a final result: the person may go on with the same sentence. */
  readonly finishesEarly?: boolean;
  stop(): void;
  /** Checks again whether it works, after My language changed; a source that does not depend on it has none. */
  refresh?(): Promise<void>;
}

/** How `voice-ended` arrives from the app: `lasting` waits for a change in System Settings, `passing` may go away. */
export interface VoiceStopped {
  reason: string;
  kind: "lasting" | "passing";
}

/** What the bar shows about voice: whether it works, why not, and why listening stopped on its own. */
export interface VoiceInfo {
  readonly available: boolean;
  /** What the bar calls this listener; plain "dictation" without one. */
  readonly name?: string | undefined;
  readonly reason?: string | null;
  readonly stopped?: string | null;
  /** Why dictated words are in the entry and do not run now, and what the person can do. */
  readonly held?: string | null;
  /** True where speech is turned into text on this computer only; the web view's recogniser may send it to its maker. */
  readonly onDevice?: boolean | undefined;
}

export const VOICE_UNAVAILABLE = "Voice is not available here";

/** Where dictation is turned into text, or why there is none. */
export function dictationNote({ available, reason, onDevice }: { available: boolean; reason: string | null | undefined; onDevice: boolean | undefined }): string {
  if (!available) return reason || VOICE_UNAVAILABLE;
  const where = onDevice
    ? "They are turned into text on this Mac."
    : "The system's speech recognition may send your audio to its maker, such as Microsoft on Windows.";
  return `Your words appear in the box as you speak. ${where}`;
}

const NOT_STARTED = "Dictation did not start. Turn the mic off and on to try again. You can type instead.";

/** What dictation hears now: `words` of a sentence that has not ended, or `nothing` while it does not listen or cannot tell. */
export type Hearing = "nothing" | "opening" | "quiet" | "sound" | "words";

export interface VoiceSink {
  heard(text: string): void;
  /** What dictation hears was told anew (`VoiceLink.hearing`). */
  sound?(): void;
  submit(text: string): void;
  /** A finished sentence too short to run as a task was put in the entry instead: draw the bar again. */
  held?(text: string): void;
  /** Listening stopped on its own: draw the bar again so it shows why. */
  ended?(reason: string): void;
  /** It listens again by itself: draw the bar again. */
  resumed?(): void;
}

const CJK = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/gu;

/**
 * True for a spoken task too short to run without a look: one word, or two characters or fewer of Chinese, Japanese
 * or Korean (a character counts as half a word). A task names something to do and what to do it to. A recognizer
 * listening in the wrong language turned a whole English sentence into "英语" (2 characters), which then ran.
 */
export function tooShortToRun(text: string): boolean {
  const plain = text.replace(/[\p{P}\p{S}]/gu, " ");
  const characters = plain.match(CJK)?.length ?? 0;
  const words = plain.replace(CJK, " ").split(/\s+/).filter((word) => word !== "").length;
  return words + characters / 2 < 1.5;
}

export const heldNote = (text: string): string =>
  `Heard \u201c${text}\u201d. That is short for a task: press Run to run it, or say or type more.`;

/** For words that may lack their first ones: Cloud voice may have had the microphone when the person began to speak. */
export const cutNote = (text: string): string =>
  `Heard \u201c${text}\u201d. Cloud voice ended just before, so its start may be missing. Say it again, or press Run if it is all there.`;

export const erasedNote = (text: string): string =>
  `Heard \u201c${text}\u201d. You erased words just before, so its start may be missing. Say it again, or press Run if it is all there.`;

/** For the first words after dictation stopped and got over it by itself. */
export const deafNote = (text: string): string =>
  `Heard \u201c${text}\u201d. Dictation did not listen just before, so its start may be missing. Say it again, or press Run if it is all there.`;

/** For a request that the person made a long pause in: what they said before it may be something else. */
export const pausedNote = (text: string): string =>
  `Heard \u201c${text}\u201d. You paused in it for a while: press Run if it is all there, or erase what is not.`;

/** For a finished request to which words were added that never got a final result. */
export const doubtNote = (text: string): string =>
  `Heard \u201c${text}\u201d. The last words may be wrong: press Run if it is right, or change it.`;

/** For a request that was about to run when dictation stopped by itself. */
export const stoppedNote = (text: string): string =>
  `Heard \u201c${text}\u201d. Dictation stopped before it ran: press Run to run it.`;

export const WAIT_NOTE = "Runs in a moment. To add to it, keep talking.";

/** Passes on what comes while `live` holds: a stopped listener may still say something. */
const onlyWhile = <Said extends unknown[]>(live: () => boolean, then: (...said: Said) => void) =>
  (...said: Said): void => { if (live()) then(...said); };

/** How long words wait for the rest of their sentence. */
const KEEP_WORDS_MS = 10_000;
/** Words without a final result that waited longer may be of another sentence: joined to it, they do not run by themselves. */
const SURE_WORDS_MS = 4000;
/** The quiet after the last new word that ends a sentence, as on the Mac (`QUIET` in src-tauri/src/voice/mod.rs). */
const END_MS = 1500;
/** The longest wait after the last new word while something is heard that gives no words. */
const NOISE_END_MS = 4000;
/** The final result comes after the sound has ended: some 20 ms in Chrome, with room for a slow service. */
const LAST_WORDS_MS = 700;

/** What dictation last put in the box, and whether more of that sentence may come. */
interface Sentence {
  text: string;
  open: boolean;
  /** Its words from before the last pause, which the recognizer does not repeat. */
  before: string;
  /** What is heard next is the rest of it, and lacks its words. */
  paused: boolean;
  /** The finished request that these words were added to while it waited to run, or "". */
  finished: string;
  /** When its last new word came, and the last one of the words before the pause. */
  at: number;
  lastKept: number;
}

const UNSPACED = "[\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}]";
const endsUnspaced = new RegExp(`${UNSPACED}$`, "u");
const beginsUnspaced = new RegExp(`^${UNSPACED}`, "u");

/** The words alone, whatever their case and punctuation. */
const plain = (said: string): string => said.toLowerCase().replace(/[\p{P}\s]+/gu, " ").trim();

function beginsWith(text: string, start: string): boolean {
  const whole = plain(text);
  const part = plain(start);
  return `${whole} `.startsWith(`${part} `) || (endsUnspaced.test(part) && whole.startsWith(part));
}

/** Two pieces of one sentence. A person who begins again after a pause says the first piece in the second. */
function joined(before: string, rest: string): string {
  if (before === "" || beginsWith(rest, before)) return rest;
  if (rest === "") return before;
  const first = tooShortToRun(before) ? before : before.replace(/[.\u3002]+$/u, "");
  return `${first}${endsUnspaced.test(first) && beginsUnspaced.test(rest) ? "" : " "}${rest}`;
}

/**
 * Listens exactly while the bar takes dictation (`takesDictation`); a finished sentence runs, unless it is too short
 * to be a task or its start may be missing: then it stays in the entry, with a note, for the person to
 * run or change.
 */
export class VoiceLink {
  private session: symbol | null = null;
  private note: string | null = null;
  private sentence: Sentence | null = null;
  /** The note for the next finished sentence when its start may be missing: that one never runs by itself. */
  private lacksStart: ((text: string) => string) | null = null;
  private hears: Hearing = "nothing";
  /** Runs a finished sentence unless the person goes on with it. */
  private runs: ReturnType<typeof setTimeout> | undefined;
  private soundEnded = 0;

  constructor(
    private readonly source: SpeechSource,
    private readonly sink: VoiceSink,
  ) {}

  get available(): boolean {
    return this.source.available;
  }

  get hearing(): Hearing {
    return this.sentence?.open && this.sentence.text.trim() !== "" ? "words" : this.hears;
  }

  /** The note for dictated words that are in the entry and do not run now, or null. */
  get held(): string | null {
    return this.note;
  }

  /** Listening starts over, if it is wanted: in the language as it is now, and after a stop for the old one. */
  relisten(state: OverlayState): void {
    if (this.session !== null) this.source.stop();
    this.session = null;
    this.update(state);
  }

  update(state: OverlayState): void {
    const wanted = this.source.available && takesDictation(state);
    if (wanted === (this.session !== null)) return this.dropErased(state);
    // A final result can arrive after stop(), even after cancelling the preview restarted dictation.
    const session = wanted ? Symbol() : null;
    this.session = session;
    this.note = null;
    this.forget();
    this.lacksStart = state.midSentence ? cutNote : null;
    this.hears = this.hearsAtFirst(wanted);
    if (session !== null) {
      const live = (): boolean => this.session === session;
      this.source.start(
        onlyWhile(live, (text, final) => this.onText(text, final)),
        // The session stays set: no new start from here until the panel closes or the mic is turned off and on, so a
        // passing stop is tried again when the person asks, not in a loop. A lasting one makes the source unavailable.
        onlyWhile(live, (reason) => this.ended(reason)),
        onlyWhile(live, (on) => this.onSound(on)),
        onlyWhile(live, () => this.sink.resumed?.()),
        onlyWhile(live, () => this.paused()),
      );
    } else this.source.stop();
  }

  /** The person emptied the box of what dictation put there: the rest of that sentence is not taken either. */
  private dropErased(state: OverlayState): void {
    const { sentence } = this;
    // The app cleared the box, as for a card of its own.
    if (sentence !== null && state.heard === "") return this.cleared();
    // Only an edit changes the draft and leaves `heard`.
    if (sentence === null || state.heard !== sentence.text || state.draft === sentence.text) return;
    const goesOn = sentence.open && this.runs === undefined;
    this.note = null;
    this.forget();
    if (!goesOn) return;
    this.relisten(state);
    this.lacksStart = erasedNote;
  }

  private cleared(): void {
    this.note = null;
    if (this.lacksStart === pausedNote) this.lacksStart = null;
    this.forget();
  }

  private hearsAtFirst(listens: boolean): Hearing {
    return listens && this.source.tellsSound === true ? "opening" : "nothing";
  }

  private ended(reason: string): void {
    const { sentence } = this;
    const waiting = this.runs === undefined && sentence?.finished === "" ? null : sentence;
    this.forget();
    if (sentence !== null) this.sentence = { ...sentence, open: false, paused: false };
    this.lacksStart = deafNote;
    this.onSound(null);
    this.sink.ended?.(reason);
    if (waiting === null) return;
    this.note = stoppedNote(waiting.text);
    this.sink.held?.(waiting.text);
  }

  private onSound(on: boolean | null): void {
    if (this.hears === "sound") this.soundEnded = Date.now();
    this.hears = on === null ? "nothing" : on ? "sound" : "quiet";
    if (this.runs !== undefined && on !== null) this.runInQuiet();
    this.sink.sound?.();
  }

  private paused(): void {
    const { sentence } = this;
    if (!sentence?.open) return;
    sentence.paused = true;
    if (sentence.finished !== "") this.doubt(sentence);
  }

  /** Words added to a finished request got no final result: together they wait for Run, or for more words. */
  private doubt(sentence: Sentence): void {
    sentence.finished = "";
    this.note = doubtNote(sentence.text);
    this.sink.held?.(sentence.text);
  }

  /** A result without words. An interim one takes back what this run heard; a final one leaves it in doubt. */
  private noWords(final: boolean): void {
    const { sentence } = this;
    if (sentence === null || !sentence.open || sentence.paused) return;
    if (final) this.paused();
    else if (sentence.finished !== "") this.finish(sentence.finished, sentence.at);
    else this.show(sentence.before, sentence.before, sentence.lastKept);
  }

  /** The words of this sentence that the recognizer does not repeat. */
  private wordsBefore(): string {
    const { sentence } = this;
    if (sentence?.paused) return Date.now() - sentence.at <= KEEP_WORDS_MS ? sentence.text.trim() : "";
    return sentence?.open ? sentence.before : "";
  }

  private onText(text: string, final: boolean): void {
    const rest = text.trim();
    if (rest === "") return this.noWords(final);
    this.note = null;
    const before = this.wordsBefore();
    if (before !== "" && this.waitedLong()) this.lacksStart ??= pausedNote;
    if (final) this.ends(joined(before, rest));
    else this.show(before === "" ? text : beginsWith(before, rest) ? before : joined(before, rest), before, Date.now());
  }

  private ends(said: string): void {
    const at = this.sentence !== null && plain(this.sentence.text) === plain(said) ? this.sentence.at : Date.now();
    const { lacksStart } = this;
    this.lacksStart = null;
    this.forget();
    if (lacksStart === null && !tooShortToRun(said)) return this.finish(said, at);
    this.note = lacksStart === null ? heldNote(said) : lacksStart(said);
    // The note on a short task asks for more; the others ask for the whole sentence again.
    this.keep({ text: said, open: false, before: "", paused: lacksStart === null, finished: "", at, lastKept: at });
    this.sink.held?.(said);
  }

  /** Words without a final result, from before a pause so long that they may be of another sentence. */
  private waitedLong(): boolean {
    const { sentence } = this;
    return sentence !== null && sentence.open && sentence.paused && Date.now() - sentence.at > SURE_WORDS_MS;
  }

  private finish(said: string, at: number): void {
    if (this.source.finishesEarly !== true) return this.sink.submit(said);
    this.note = WAIT_NOTE;
    this.keep({ text: said, open: true, before: "", paused: true, finished: "", at, lastKept: at });
    // Drawing the bar may have ended the session.
    if (this.sentence !== null) this.runInQuiet();
  }

  private runInQuiet(): void {
    clearTimeout(this.runs);
    const { sentence } = this;
    if (sentence === null) return;
    const latest = sentence.at + NOISE_END_MS;
    const end = this.hears === "sound" ? latest : Math.min(latest, Math.max(sentence.at + END_MS, this.soundEnded + LAST_WORDS_MS));
    const wait = end - Date.now();
    if (wait > 0) return void (this.runs = setTimeout(() => this.runInQuiet(), wait));
    this.note = null;
    this.forget();
    this.sink.submit(sentence.text);
  }

  private forget(): void {
    clearTimeout(this.runs);
    this.runs = undefined;
    this.sentence = null;
  }

  private show(text: string, before: string, at: number): void {
    const { sentence } = this;
    const finished = sentence === null ? "" : this.runs === undefined ? sentence.finished : sentence.text;
    const lastKept = sentence === null ? at : sentence.paused ? sentence.at : sentence.lastKept;
    this.forget();
    this.keep({ text, open: true, before, paused: false, finished, at, lastKept });
  }

  private keep(sentence: Sentence): void {
    this.sentence = sentence;
    this.sink.heard(sentence.text);
  }
}

interface RecognitionResult {
  isFinal: boolean;
  0: { transcript: string };
}
interface Recognition {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: { resultIndex: number; results: ArrayLike<RecognitionResult> }) => void) | null;
  /** It listens now. */
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onaudiostart: (() => void) | null;
  onsoundstart: (() => void) | null;
  onspeechstart: (() => void) | null;
  onsoundend: (() => void) | null;
  onspeechend: (() => void) | null;
  /** Comes before `onend` when the recogniser failed. */
  onerror: ((event: { error: string }) => void) | null;
  start(): void;
  stop(): void;
}
type RecognitionClass = new () => Recognition;

const TRY_AGAIN = "Turn the mic off and on, or reopen the bar, to try again. You can type instead.";
const WINDOWS_MIC = "On Windows, turn on \u201cLet desktop apps access your microphone\u201d in Settings \u2192 Privacy & security \u2192 Microphone";
const KEEPS_STOPPING = "Dictation keeps stopping.";
/** What the person reads for each error of the web view's recogniser. */
const WEB_ERRORS: ReadonlyMap<string, string> = new Map([
  ["not-allowed", `Dictation may not use the microphone. ${WINDOWS_MIC}, and allow the microphone if openSkydive asks for it.`],
  ["service-not-allowed", "The speech service of this system refused dictation."],
  ["language-not-supported", "Dictation does not know this language. Pick another one under My language in Settings."],
  ["network", "Dictation could not reach its speech service. Check the internet connection."],
  ["audio-capture", `Dictation could not open a microphone. Check that one is connected. ${WINDOWS_MIC}.`],
]);
/** Trying these again would only ask the person, or the service, the same question. */
const REFUSALS: readonly string[] = ["not-allowed", "service-not-allowed", "language-not-supported"];
/** Shorter than a sound and the pause that ends it: a run this short without words did not listen. */
const QUICK_END_MS = 500;
/** The waits after the first and the second failed run in a row; the third ends listening. */
const WAITS_MS: readonly number[] = [1000, 3000];

const webReason = (error: string): string => {
  const known = WEB_ERRORS.get(error);
  return known === undefined ? KEEPS_STOPPING : known;
};

/** The runs of one recogniser, each from a start to its end, and how many failed in a row. */
class WebRuns {
  private began = 0;
  private heard = false;
  private failures = 0;
  error = "";

  begins(): void {
    this.began = Date.now();
    this.heard = false;
    this.error = "";
  }

  hears(): void {
    this.heard = true;
  }

  fails(error: string): void {
    this.error = error;
  }

  /** The run is over: how many failed in a row by now. */
  ends(): number {
    this.failures = this.failed() ? this.failures + 1 : 0;
    return this.failures;
  }

  /** Silence is no failure, and neither is an error after words were heard. */
  private failed(): boolean {
    if (this.heard) return false;
    return (this.error !== "" && this.error !== "no-speech") || Date.now() - this.began < QUICK_END_MS;
  }
}

/** The web view's own speech recognition, where the platform provides it. */
export class WebSpeechSource implements SpeechSource, VoiceInfo {
  readonly tellsSound = true;
  readonly finishesEarly = true;
  private recognition: Recognition | null = null;
  private stoppedWhy: string | null = null;
  private retry: ReturnType<typeof setTimeout> | undefined;
  private tell: {
    ended?: ((reason: string) => void) | undefined;
    resumed?: (() => void) | undefined;
    paused?: (() => void) | undefined;
  } = {};
  private sounds: (on: boolean | null) => void = () => {};
  private readonly Recognition: RecognitionClass | undefined;

  constructor(
    scope: Record<string, unknown> = window as unknown as Record<string, unknown>,
    private readonly locale: Locale = () => navigator.language,
    private readonly webView2 = false,
  ) {
    this.Recognition = (scope["SpeechRecognition"] ?? scope["webkitSpeechRecognition"]) as RecognitionClass | undefined;
  }

  get available(): boolean {
    return this.Recognition !== undefined && this.reason === null;
  }

  get reason(): string | null {
    return this.unavailable;
  }

  private unavailable: string | null = null;

  private disable(reason: string): void {
    this.unavailable = reason;
    this.stops(reason);
  }

  /** Why listening last stopped on its own, or null since it listens again. */
  get stopped(): string | null {
    return this.stoppedWhy;
  }

  start(onText: (text: string, final: boolean) => void, ended?: (reason: string) => void, onSound: (on: boolean | null) => void = () => {}, resumed?: () => void, paused?: () => void): void {
    if (this.Recognition === undefined || !this.available) return;
    this.stoppedWhy = null;
    this.tell = { ended, resumed, paused };
    this.sounds = onSound;
    const runs = new WebRuns();
    const recognition = new this.Recognition();
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.lang = localeNow(this.locale);
    const live = (): boolean => this.recognition === recognition;
    recognition.onresult = (event) => {
      if (!live()) return;
      runs.hears();
      let text = "";
      let final = false;
      // Results include previous finals as well as unchanged interim words.
      let first = event.resultIndex ?? 0;
      while (first > 0 && !event.results[first - 1]?.isFinal) first--;
      for (let i = first; i < event.results.length; i++) {
        const result = event.results[i] as RecognitionResult;
        text += result[0].transcript;
        final ||= result.isFinal;
      }
      onText(text, final);
    };
    recognition.onaudiostart = recognition.onsoundend = recognition.onspeechend = onlyWhile(live, () => this.sounds(false));
    recognition.onsoundstart = recognition.onspeechstart = onlyWhile(live, () => this.sounds(true));
    recognition.onstart = onlyWhile(live, () => this.listens());
    recognition.onerror = onlyWhile(live, ({ error }) => this.runFails(runs, error));
    recognition.onend = onlyWhile(live, () => this.runEnds(recognition, runs));
    this.recognition = recognition;
    this.begin(recognition, runs);
  }

  private begin(recognition: Recognition, runs: WebRuns): void {
    runs.begins();
    try {
      recognition.start();
    } catch (error) {
      console.warn(`Voice did not start: ${String(error)}`);
      this.recognition = null;
      this.stops(NOT_STARTED);
    }
  }

  private runFails(runs: WebRuns, error: string): void {
    runs.fails(error);
    // It ends without speech every few seconds and starts anew; after any other error it is deaf.
    if (error !== "no-speech") this.sounds(null);
    // WebView2 can expose the constructor without a working browser speech service.
    if (this.webView2 && error === "network") {
      this.recognition = null;
      this.disable("Windows dictation service unavailable. Type or choose Cloud Voice in Settings.");
      return;
    }
    if (REFUSALS.includes(error)) this.giveUp(error);
  }

  private runEnds(recognition: Recognition, runs: WebRuns): void {
    const failures = runs.ends();
    if (failures === 0) {
      this.tell.paused?.();
      return this.begin(recognition, runs);
    }
    const wait = WAITS_MS[failures - 1];
    if (wait === undefined) return this.giveUp(runs.error);
    this.retry = setTimeout(() => this.begin(recognition, runs), wait);
    this.stops(`${webReason(runs.error)} Not listening, trying again\u2026`);
  }

  private giveUp(error: string): void {
    this.recognition = null;
    this.stops(`${webReason(error)} ${TRY_AGAIN}`);
  }

  private stops(reason: string): void {
    this.stoppedWhy = reason;
    this.tell.ended?.(reason);
  }

  private listens(): void {
    if (this.stoppedWhy === null) return;
    this.stoppedWhy = null;
    this.tell.resumed?.();
  }

  stop(): void {
    const recognition = this.recognition;
    this.recognition = null;
    this.stoppedWhy = null;
    clearTimeout(this.retry);
    recognition?.stop();
  }
}

/** What the native listener needs from the desktop shell. */
export interface VoiceShell {
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown>;
  listen(event: string, handler: (payload: unknown) => void): () => void;
}

/** Whether the native listener works here, and if not, why (from `voice_status`). */
export interface VoiceStatus {
  available: boolean;
  reason: string | null;
}

/**
 * The app's own listener (macOS): the microphone and the system speech recogniser, on this Mac only.
 * WKWebView's speech recognition gives no text inside the app, so on macOS this replaces `WebSpeechSource`.
 */
export class NativeSpeechSource implements SpeechSource, VoiceInfo {
  readonly name = "Mac dictation";
  readonly onDevice = true;
  readonly tellsSound = true;
  private unlisten: (() => void)[] = [];
  private stoppedWhy: string | null = null;

  constructor(
    private readonly shell: VoiceShell,
    private status: VoiceStatus,
    private readonly locale: Locale,
  ) {}

  get available(): boolean {
    return this.status.available;
  }

  /** Why voice is not available, for the greyed-out mic. */
  get reason(): string | null {
    return this.status.reason;
  }

  /** Why listening last stopped on its own (Dictation off, no microphone), or null since it started again. */
  get stopped(): string | null {
    return this.stoppedWhy;
  }

  start(onText: (text: string, final: boolean) => void, ended?: (reason: string) => void, onSound: (on: boolean | null) => void = () => {}): void {
    this.stop();
    this.stoppedWhy = null;
    this.unlisten = [
      this.shell.listen("voice-text", (payload) => {
        const heard = payload as { text: string; final: boolean };
        onText(heard.text, heard.final);
      }),
      this.shell.listen("voice-sound", (payload) => onSound(payload === true)),
      this.shell.listen("voice-ended", (payload) => {
        const { reason, kind } = payload as VoiceStopped;
        this.stoppedWhy = reason;
        // Anything but a named passing stop is taken as lasting: greying the mic out is the safe side.
        if (kind !== "passing") this.status = { available: false, reason };
        this.stop();
        ended?.(reason);
      }),
    ];
    const session = this.unlisten;
    this.shell.invoke("voice_start", { locale: localeNow(this.locale) }).catch((error: unknown) => {
      console.warn(`Voice did not start: ${String(error)}`);
      if (this.unlisten !== session) return;
      this.stoppedWhy = NOT_STARTED;
      this.stop();
      ended?.(NOT_STARTED);
    });
  }

  /** Asks again whether listening works here, in the locale as it is now (My language changed in Settings). */
  async refresh(): Promise<void> {
    try {
      this.status = (await this.shell.invoke("voice_status", { locale: localeNow(this.locale) })) as VoiceStatus;
    } catch (error) {
      this.status = { available: false, reason: String(error) };
    }
    this.stoppedWhy = null;
  }

  stop(): void {
    if (this.unlisten.length === 0) return;
    for (const unlisten of this.unlisten) unlisten();
    this.unlisten = [];
    void this.shell.invoke("voice_stop").catch(() => {});
  }
}

/** The listener for this platform: the app's own on macOS, the webview's elsewhere. */
export async function speechSourceFor(platform: string, shell: VoiceShell | null, locale: Locale): Promise<SpeechSource & VoiceInfo> {
  if (platform === "windows" && shell !== null) return new WebSpeechSource(undefined, locale, true);
  if (platform !== "mac" || shell === null) return new WebSpeechSource(undefined, locale);
  try {
    const status = (await shell.invoke("voice_status", { locale: localeNow(locale) })) as VoiceStatus;
    return new NativeSpeechSource(shell, status, locale);
  } catch (error) {
    return new NativeSpeechSource(shell, { available: false, reason: String(error) }, locale);
  }
}
