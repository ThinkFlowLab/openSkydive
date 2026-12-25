import { GUIDE_FINISHED, HANDS_BUSY, PICK_APP, PICK_APP_DETAIL, sayOf, SETTINGS_UNREAD, STOPPED, STOPPED_WITH_VOICE, textOf, VOICE_LOST, VOICE_NOT_CONNECTED, type GuideMark, type OverlayState, type SaidText, type StepRecord } from "../core/overlayState";
import { bridgeWords, wordsOf } from "../core/bridgeWords";
import { textIn, type UiLocale, type UiText } from "../i18n";

/** The words the bar itself puts in its state, where code compares them and an agent may read them. */
const OWN: ReadonlyMap<string, keyof UiText["bar"]["said"]> = new Map([
  [STOPPED, "stopped"],
  [STOPPED_WITH_VOICE, "stoppedWithVoice"],
  [GUIDE_FINISHED, "guideFinished"],
  [PICK_APP, "pickApp"],
  [PICK_APP_DETAIL, "pickAppDetail"],
  [SETTINGS_UNREAD, "settingsUnread"],
  [VOICE_LOST, "voiceLost"],
  [VOICE_NOT_CONNECTED, "voiceNotConnected"],
  [HANDS_BUSY, "handsBusy"],
] as const);

/** A text of the state as shown; null when it is none of the bridge's sentences that this page knows. */
export function bridgeTextOf(state: OverlayState, name: SaidText): string | null {
  const say = sayOf(state, name);
  return say === null ? null : bridgeWords(say, state.uiLocale);
}

export const saidWords = (state: OverlayState, name: SaidText): string => bridgeTextOf(state, name) ?? ownWords(textOf(state, name), state.uiLocale);

/** What the state's message says, as shown. */
export const messageWords = (state: OverlayState): string => saidWords(state, "message");

export const questionOf = ({ confirm, uiLocale }: OverlayState): string => (confirm === null ? "" : wordsOf(confirm, "question", uiLocale));

/** The title of a step or a mark; the model's own as it came. */
export const titleOf = (step: StepRecord | GuideMark, locale: UiLocale): string => wordsOf(step, "title", locale);

/** `words` as shown: the bar's own in the interface's language, and anyone else's as they came. */
export function ownWords(words: string, locale: UiLocale): string {
  const own = OWN.get(words);
  return own === undefined ? words : textIn(locale).bar.said[own];
}
