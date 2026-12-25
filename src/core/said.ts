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

/** The same for a reason that there may be none of. */
export const wordsIfAny = (said: Said | null, locale: UiLocale): string | null => (said === null ? null : wordsOf(said, locale));

const isSaid = (told: unknown): told is Said => {
  const { text, say } = Object(told) as { text?: unknown; say?: { code?: unknown; values?: unknown } | null };
  return typeof told === "string" || (typeof text === "string" && typeof say?.code === "string" && typeof say.values === "object" && say.values !== null);
};

/** Why the core refused a call. The message is in English, for a log. */
export class CoreError extends Error {
  constructor(readonly said: Said) {
    super(englishOf(said));
  }
}

/** What the core answers; a failure is an error whose reason a person can read (`reasonOf`). */
export async function readable<T>(command: Promise<T>): Promise<T> {
  try {
    return await command;
  } catch (error) {
    throw new CoreError(isSaid(error) ? error : String(error));
  }
}

/** Why something failed, as shown. */
export function reasonOf(error: unknown, locale: UiLocale): string {
  if (error instanceof CoreError) return wordsOf(error.said, locale);
  if (error instanceof Error) return error.message;
  return isSaid(error) ? wordsOf(error, locale) : String(error);
}
