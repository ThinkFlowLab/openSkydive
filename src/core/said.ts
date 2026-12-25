import { fill, textIn, type UiLocale } from "../i18n";

/** What the core says (`Said` in src-tauri/src/said.rs): its own sentence in English with the code of its text in src/i18n, or words from elsewhere as they came. */
export type Said = string | { text: string; say: { code: string; values: Readonly<Record<string, Said>> } };

/** The English, for code to read and for logs. */
export const englishOf = (said: Said): string => (typeof said === "string" ? said : said.text);

/** As shown: in the interface's language, or in English when this page does not know the code or a value is missing. */
export function wordsOf(said: Said, locale: UiLocale): string {
  if (typeof said === "string") return said;
  const { code, values } = said.say;
  const found = code.split(".").reduce<unknown>(
    (node, key) => (typeof node === "object" && node !== null && Object.hasOwn(node, key) ? (node as Record<string, unknown>)[key] : null), textIn(locale));
  if (typeof found !== "string") return said.text;
  if ([...found.matchAll(/\{(\w+)\}/g)].some(([, name]) => !Object.hasOwn(values, name!))) return said.text;
  return fill(found, Object.fromEntries(Object.entries(values).map(([name, value]) => [name, wordsOf(value, locale)])));
}
