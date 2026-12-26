import type { UiLocale } from "../i18n";
import { bridgeWords } from "./bridgeWords";
import type { Say } from "./protocol";

/** What the core says (`Said` in src-tauri/src/said.rs): its own sentence in English with the code of its text in src/i18n, or words from elsewhere as they came. */
export type Said = string | { text: string; say: Say };

/** The English, for code to read and for logs. */
export const englishOf = (said: Said): string => (typeof said === "string" ? said : said.text);

/** As shown: in the interface's language, or in English when this page does not know the code or a value is missing. */
export const wordsOf = (said: Said, locale: UiLocale): string => (typeof said === "string" ? said : bridgeWords(said.say, locale) ?? said.text);

/** The same for a reason that there may be none of. */
export const wordsIfAny = (said: Said | null, locale: UiLocale): string | null => (said === null ? null : wordsOf(said, locale));

/** The code of the sentence and of each one within it. */
export function codesOf(said: Said): string[] {
  if (typeof said === "string") return [];
  const within = Object.values(said.say.values).flatMap((value) => (typeof value !== "object" ? [] : codesOf("text" in value ? value : { text: "", say: value })));
  return [said.say.code, ...within];
}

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
