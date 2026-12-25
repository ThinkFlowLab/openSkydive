import { fill, textIn, type UiLocale } from "../i18n";
import type { Say } from "./protocol";

function sentenceOf(code: string, locale: UiLocale): string | null {
  const found = code.split(".").reduce<unknown>((node, key) => (typeof node === "object" && node !== null && Object.hasOwn(node, key) ? (node as Record<string, unknown>)[key] : null), textIn(locale).bridge);
  return typeof found === "string" ? found : null;
}

/** The bridge's sentence in the interface's language; null when this page does not know it or a value is missing. */
export function bridgeWords({ code, values }: Say, locale: UiLocale): string | null {
  const sentence = sentenceOf(code, locale);
  if (sentence === null) return null;
  const shown: Record<string, string | number> = {};
  for (const [, name] of sentence.matchAll(/\{(\w+)\}/g)) {
    const value = Object.hasOwn(values, name!) ? values[name!]! : null;
    const words = value !== null && typeof value === "object" ? bridgeWords(value, locale) : value;
    if (words === null) return null;
    shown[name!] = words;
  }
  return fill(sentence, shown);
}

/** A text as shown: in the interface's language when `say` names it as a sentence of the bridge that this page knows. */
export function wordsOf<Field extends string>(from: Record<Field, string> & { say?: Record<string, Say> | undefined }, field: Field, locale: UiLocale): string {
  const say = from.say?.[field];
  return (say && bridgeWords(say, locale)) ?? from[field];
}
