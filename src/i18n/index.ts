// The interface's text. en.json names every text of the pages, and the bridge's messages.json its own; locales.json lists the languages, and the core reads that list too.
import messages from "../../bridge/openskydive_bridge/messages.json";
import pages from "./en.json";
import languages from "./locales.json";
import zhCN from "./zh-CN.json";

export type UiLocale = keyof typeof languages;
const en = { ...pages, bridge: messages };

export type UiText = typeof en;
export type OnboardingText = UiText["onboarding"];

/** A language's own texts; one it has not is left out. */
type Partly<Text> = { [Key in keyof Text]?: Text[Key] extends Record<string, unknown> ? Partly<Text[Key]> : Text[Key] };

const isGroup = (node: unknown): node is Record<string, unknown> => typeof node === "object" && node !== null && !Array.isArray(node);

/** The language's texts, in English where it has none. */
export function overEnglish<Text extends Record<string, unknown>>(english: Text, own: Partly<Text>): Text {
  const texts: Record<string, unknown> = { ...english };
  for (const [key, text] of Object.entries(own)) texts[key] = isGroup(text) && isGroup(english[key]) ? overEnglish(english[key], text) : text;
  return texts as Text;
}

const TEXT: Record<UiLocale, UiText> = { en, "zh-CN": overEnglish<UiText>(en, zhCN) };

const isLocale = (tag: string): tag is UiLocale => Object.hasOwn(languages, tag);

/** Each language's tag and its own name for itself, in the order the picker shows them. */
export const LOCALES = Object.entries(languages).filter((entry): entry is [UiLocale, string] => isLocale(entry[0]));

/** The language of the system, among the interface's own: the core puts it there before a page's code runs (language.rs). */
const systemUiLocale = (): UiLocale => {
  const { openSkydiveSystemLanguage: tag } = globalThis as { openSkydiveSystemLanguage?: string };
  return tag !== undefined && isLocale(tag) ? tag : "en";
};

/** The language to show: the one picked in Settings, or else the system's. */
export const resolveUiLocale = (tag?: string | null): UiLocale => (typeof tag === "string" && isLocale(tag) ? tag : systemUiLocale());

export const textIn = (locale: UiLocale): UiText => TEXT[locale];

/** The text with each `{name}` replaced by its value. One without a value is logged and stays: an error here would stop the bar halfway through a draw. */
export const fill = (text: string, values: Readonly<Record<string, string | number>>): string =>
  text.replace(/\{(\w+)\}/g, (_, name: string) => {
    if (Object.hasOwn(values, name)) return String(values[name]);
    console.error(`openSkydive: no value for {${name}} in “${text}”`);
    return `{${name}}`;
  });

/** The text around the elements that stand for its `{name}`s, each where the language wants it. */
export const fillParts = (text: string, parts: Readonly<Record<string, HTMLElement>>): (string | HTMLElement)[] =>
  text.split(/\{(\w+)\}/).map((part, i) => (i % 2 === 0 ? part : (parts[part] ?? `{${part}}`))).filter((part) => part !== "");

/** "A, B and C", as the language joins them. */
export const listed = (names: readonly string[], locale: UiLocale): string => new Intl.ListFormat(locale).format(names);

/** The form of `forms` for this many, by the language's own plural rules, with `{count}` filled in. A language adds the forms it needs. */
export const counted = (forms: Readonly<Record<string, string>> & { other: string }, count: number, locale: UiLocale): string =>
  fill(forms[new Intl.PluralRules(locale).select(count)] ?? forms.other, { count });
