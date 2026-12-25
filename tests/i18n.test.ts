import { describe, expect, it } from "vitest";
import { fill, LOCALES, resolveUiLocale, textIn, type UiLocale } from "../src/i18n";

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
    expect(Object.keys(own).sort()).toEqual(Object.keys(english).sort());
    expect(Object.entries(own).filter(([, text]) => text === "")).toEqual([]);
  });

  it.each(tags)("takes the same values as English (%s)", (tag) => {
    const taken = (all: Record<string, string>) => Object.fromEntries(Object.entries(all).map(([key, text]) => [key, placeholders(text)]));
    expect(taken(texts(textIn(tag)))).toEqual(taken(english));
  });

  it.each(tags)("names the menu item that opens setup as the menu does (%s)", (tag) => {
    const { native, onboarding } = textIn(tag);
    const bare = (name: string): string => name.replace("…", "");
    expect(onboarding.almostSetMac).toContain(bare(native.menu.permissions));
    expect(onboarding.almostSetOther).toContain(bare(native.menu.setup));
    expect(onboarding.trayKeyNote).toContain(bare(native.menu.setup));
  });

  it("has its own words", () => {
    expect([textIn("en").onboarding.back, textIn("zh-CN").onboarding.back]).toEqual(["Back", "返回上一步"]);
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

  it("refuses a text whose value is missing", () => {
    expect(() => fill("Step {current}", {})).toThrow("current");
    expect(() => fill("{toString}", {})).toThrow("toString");
  });
});
