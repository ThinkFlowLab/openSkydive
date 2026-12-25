import { fill, textIn, type UiLocale } from "../i18n";
import type { Say } from "./protocol";

const isGroup = (node: unknown): node is Record<string, unknown> => typeof node === "object" && node !== null;

/** The text with this code: a sentence of the bridge (messages.json), or a text of the pages' own files, which the core's sentences are in. */
function sentenceOf(code: string, locale: UiLocale): string | null {
  const { bridge, ...own } = textIn(locale);
  const found = code.split(".").reduce<unknown>((node, key) => (isGroup(node) && Object.hasOwn(node, key) ? node[key] : null), { ...own, ...bridge });
  return typeof found === "string" ? found : null;
}

/** What stands at `{name}` of a sentence, between `before` and `after`. A sentence in another goes on in lower case after a
 * word, and leaves its full stop to a question mark or another full stop (`_fitted` in messages.py). One that comes with its
 * own English is put in as it is. */
function shownAt(value: Say["values"][string], before: string, after: string, locale: UiLocale): string | number | null {
  if (typeof value !== "object") return value;
  if ("text" in value) return bridgeWords(value.say, locale) ?? value.text;
  const words = bridgeWords(value, locale);
  if (words === null) return null;
  const text = /^[?.\uff1f\u3002]/.test(after) ? words.replace(/[.\u3002]$/, "") : words;
  return /\p{L} $/u.test(before) ? text.charAt(0).toLowerCase() + text.slice(1) : text;
}

/** The sentence in the interface's language; null when this page does not know it or a value is missing. */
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

/** A text as shown: in the interface's language when `say` names it as a sentence that this page knows. */
export function wordsOf<Field extends string>(from: Record<Field, string> & { say?: Record<string, Say> | undefined }, field: Field, locale: UiLocale): string {
  const say = from.say?.[field];
  return (say && bridgeWords(say, locale)) ?? from[field];
}
