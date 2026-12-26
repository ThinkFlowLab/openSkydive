import { fill, textIn, type UiLocale } from "../i18n";
import { keysLabel, type KeyTrouble, type Platform } from "./shortcuts";

/** Says that the key named for opening the bar does not, and which one does. */
export function openKeyLost({ keys, instead }: NonNullable<KeyTrouble["open"]>, platform: Platform, locale: UiLocale): string {
  const { open, openInstead } = textIn(locale).bar.keyTrouble;
  return fill(instead === null ? open : openInstead, { keys: keysLabel(keys, platform), instead: keysLabel(instead ?? "", platform) });
}
