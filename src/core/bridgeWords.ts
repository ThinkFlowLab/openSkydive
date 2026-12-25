import { fill, textIn, type UiLocale } from "../i18n";
import type { Say } from "./protocol";

function sentenceOf(code: string, locale: UiLocale): string | null {
  const found = code.split(".").reduce<unknown>((node, key) => (typeof node === "object" && node !== null && Object.hasOwn(node, key) ? (node as Record<string, unknown>)[key] : null), textIn(locale).bridge);
  return typeof found === "string" ? found : null;
}

/** What stands at `{name}` of a sentence, between `before` and `after`. A sentence in another goes on in lower case after a
 * word, and leaves its full stop to a question mark (`_fitted` in messages.py). */
function shownAt(value: string | number | Say, before: string, after: string, locale: UiLocale): string | number | null {
  if (typeof value !== "object") return value;
  const words = bridgeWords(value, locale);
  if (words === null) return null;
  const text = /^[?\uff1f]/.test(after) ? words.replace(/[.\u3002]$/, "") : words;
  return /\p{L} $/u.test(before) ? text.charAt(0).toLowerCase() + text.slice(1) : text;
}

/** The bridge's sentence in the interface's language; null when this page does not know it or a value is missing. */
export function bridgeWords({ code, values }: Say, locale: UiLocale): string | null {
  const sentence = sentenceOf(code, locale);
  if (sentence === null) return null;
  const shown: Record<string, string | number> = {};
  for (const { 0: place, 1: name, index } of sentence.matchAll(/\{(\w+)\}/g)) {
    const words = Object.hasOwn(values, name!) ? shownAt(values[name!]!, sentence.slice(0, index), sentence.slice(index + place.length), locale) : null;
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
