import { describe, expect, it, vi } from "vitest";
import { counted, fill, fillParts, listed, LOCALES, resolveUiLocale, textIn, type UiLocale } from "../src/i18n";

/** Every text by its path, so two languages can be compared: "onboarding.starters.0". */
function texts(node: unknown, path = ""): Record<string, string> {
  if (typeof node === "string") return { [path]: node };
  if (typeof node !== "object" || node === null) throw new Error(`${path} is neither text nor a group of texts`);
  return Object.assign({}, ...Object.entries(node).map(([key, value]) => texts(value, path === "" ? key : `${path}.${key}`)));
}
const placeholders = (text: string): string[] => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort();
const tags = LOCALES.map(([tag]) => tag);
const english = texts(textIn("en"));

describe("every language", () => {
  it.each(tags)("has the same texts as English, none empty (%s)", (tag) => {
    const own = texts(textIn(tag));
    const keys = (all: Record<string, string>) => Object.keys(all).filter((key) => !/\.(zero|two|few|many)$/.test(key)).sort();
    expect(keys(own)).toEqual(keys(english));
    expect(Object.entries(own).filter(([, text]) => text === "")).toEqual([]);
  });

  it.each(tags)("takes the same values as English (%s)", (tag) => {
    const own = texts(textIn(tag));
    const shared = (key: string): string => (key in english ? key : key.replace(/\w+$/, "other")); // a plural form English has not
    expect(Object.keys(own).filter((key) => placeholders(own[key]!).join() !== placeholders(english[shared(key)] ?? "").join())).toEqual([]);
  });

  it.each(tags)("names the menu item that opens setup as the menu does (%s)", (tag) => {
    const { native, onboarding } = textIn(tag);
    const bare = (name: string): string => name.replace("…", "");
    expect(onboarding.almostSetMac).toContain(bare(native.menu.permissions));
    expect(onboarding.almostSetOther).toContain(bare(native.menu.setup));
    expect(onboarding.trayKeyNote).toContain(bare(native.menu.setup));
  });

  it.each(tags)("has every plural form its own rules use (%s)", (tag) => {
    const own = texts(textIn(tag));
    const groups = Object.keys(own).filter((key) => key.endsWith(".other")).map((key) => key.slice(0, -".other".length));
    expect(groups.length).toBeGreaterThan(0);
    const forms = new Intl.PluralRules(tag).resolvedOptions().pluralCategories;
    expect(groups.flatMap((group) => forms.map((form) => `${group}.${form}`)).filter((key) => !(key in own))).toEqual([]);
  });

  it("has its own words", () => {
    expect([textIn("en").onboarding.back, textIn("zh-CN").onboarding.back]).toEqual(["Back", "返回上一步"]);
  });
});

/** Names, which are the same in every language. */
const NAMES = [
  "bar.ask.from", "cloudVoice.sources.gemini.maker", "cloudVoice.sources.openai.maker", "cloudVoice.sources.gpt-live.maker",
  "cloudVoice.sources.qwen.maker", "settings.realtime.gemini-live.maker",
];

it.each(tags.filter((tag) => tag !== "en"))("has every text translated, but for names (%s)", (tag) => {
  const own = texts(textIn(tag));
  expect(Object.keys(english).filter((key) => own[key] === english[key] && !NAMES.includes(key))).toEqual([]);
});

describe("elements within a text", () => {
  it("stand where the language puts them", () => {
    const key = document.createElement("kbd");
    expect(fillParts("Press {key} twice", { key })).toEqual(["Press ", key, " twice"]);
    expect(fillParts("{key} 开始", { key })).toEqual([key, " 开始"]);
  });
});

it("joins names as the language does", () => {
  expect([listed(["A", "B"], "en"), listed(["A"], "en"), listed([], "en")]).toEqual(["A and B", "A", ""]);
  expect(listed(["A", "B"], "zh-CN")).toBe("A和B");
});

describe("counting", () => {
  it("takes the form the language's own rules pick, and `other` for one it has not", () => {
    const forms = { one: "{count} шаг", few: "{count} шага", many: "{count} шагов", other: "{count} шага" };
    const russian = "ru" as UiLocale;
    expect([1, 2, 5, 21, 22].map((n) => counted(forms, n, russian))).toEqual(["1 шаг", "2 шага", "5 шагов", "21 шаг", "22 шага"]);
    expect([0, 1, 2].map((n) => counted({ one: "{count} step", other: "{count} steps" }, n, "en"))).toEqual(["0 steps", "1 step", "2 steps"]);
    expect(counted({ other: "{count} 步" }, 1, "zh-CN")).toBe("1 步");
  });
});

describe("the interface language", () => {
  it.each(tags)("is the one picked (%s)", (tag: UiLocale) => expect(resolveUiLocale(tag)).toBe(tag));

  it.each([undefined, null, "", "tlh", "toString"])("is English for %s", (tag) => expect(resolveUiLocale(tag)).toBe("en"));
});

describe("filling a text", () => {
  it("puts each value where the language wants it", () => {
    expect(fill("{model} runs, not {other}. {model}!", { model: "A", other: "B" })).toBe("A runs, not B. A!");
  });

  it("leaves a value as it is, whatever characters it has", () => {
    expect(fill("{a} {b}", { a: "{b} $& $1", b: "x" })).toBe("{b} $& $1 x");
  });

  it("takes numbers and empty values", () => expect(fill("{n}{v}", { n: 0, v: "" })).toBe("0"));

  it("says in the log that a value is missing, and still gives the text", () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(fill("Step {current} of {toString}", { current: 1 })).toBe("Step 1 of {toString}");
    expect(logged).toHaveBeenCalledOnce();
    logged.mockRestore();
  });
});
