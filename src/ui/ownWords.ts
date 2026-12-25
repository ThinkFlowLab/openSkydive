import { GUIDE_FINISHED, HANDS_BUSY, PICK_APP, PICK_APP_DETAIL, SETTINGS_UNREAD, STOPPED, STOPPED_WITH_VOICE, VOICE_LOST, VOICE_NOT_CONNECTED } from "../core/overlayState";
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

/** `words` as shown: the bar's own in the interface's language, and anyone else's as they came. */
export function ownWords(words: string, locale: UiLocale): string {
  const own = OWN.get(words);
  return own === undefined ? words : textIn(locale).bar.said[own];
}
