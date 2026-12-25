import { GUIDE_FINISHED, HANDS_BUSY, PICK_APP, PICK_APP_DETAIL, sayOf, SETTINGS_UNREAD, STOPPED, STOPPED_WITH_VOICE, VOICE_LOST, VOICE_NOT_CONNECTED, type OverlayState } from "../core/overlayState";
import type { Say } from "../core/protocol";
import { fill, textIn, type UiLocale, type UiText } from "../i18n";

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

/** The bridge's sentence in the interface's language; null when this page does not know it or a value is missing. */
export function bridgeWords({ code, values }: Say, locale: UiLocale): string | null {
  const found = code.split(".").reduce<unknown>((node, key) => (typeof node === "object" && node !== null && Object.hasOwn(node, key) ? (node as Record<string, unknown>)[key] : null), textIn(locale).bridge);
  if (typeof found !== "string") return null;
  const needs = [...found.matchAll(/\{(\w+)\}/g)].every(([, name]) => Object.hasOwn(values, name!));
  return needs ? fill(found, values) : null;
}

/** What the state's message says, as shown. */
export function messageWords(state: OverlayState): string {
  const say = sayOf(state, "message");
  return (say === null ? null : bridgeWords(say, state.uiLocale)) ?? ownWords(state.message, state.uiLocale);
}

/** `words` as shown: the bar's own in the interface's language, and anyone else's as they came. */
export function ownWords(words: string, locale: UiLocale): string {
  const own = OWN.get(words);
  return own === undefined ? words : textIn(locale).bar.said[own];
}
