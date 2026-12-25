// The interface's text. en.json names every text; locales.json lists the languages, and the core reads that list too.
import en from "./en.json";
import listed from "./locales.json";
import zhCN from "./zh-CN.json";

export type UiLocale = keyof typeof listed;
export type UiText = typeof en;
export type OnboardingText = UiText["onboarding"];

const TEXT: Record<UiLocale, UiText> = { en, "zh-CN": zhCN };

const isLocale = (tag: string): tag is UiLocale => Object.hasOwn(listed, tag);

/** Each language's tag and its own name for itself, in the order the picker shows them. */
export const LOCALES = Object.entries(listed).filter((entry): entry is [UiLocale, string] => isLocale(entry[0]));

/** Opening an older profile always starts in English, whatever the OS or speech language. */
export const resolveUiLocale = (tag?: string | null): UiLocale => (typeof tag === "string" && isLocale(tag) ? tag : "en");

export const textIn = (locale: UiLocale): UiText => TEXT[locale];

/** The text with each `{name}` replaced by its value. One without a value is logged and stays: an error here would stop the bar halfway through a draw. */
export const fill = (text: string, values: Readonly<Record<string, string | number>>): string =>
  text.replace(/\{(\w+)\}/g, (_, name: string) => {
    if (Object.hasOwn(values, name)) return String(values[name]);
    console.error(`openSkydive: no value for {${name}} in “${text}”`);
    return `{${name}}`;
  });

/** The form of `forms` for this many, by the language's own plural rules, with `{count}` filled in. A language adds the forms it needs. */
export const counted = (forms: Readonly<Record<string, string>> & { other: string }, count: number, locale: UiLocale): string =>
  fill(forms[new Intl.PluralRules(locale).select(count)] ?? forms.other, { count });
