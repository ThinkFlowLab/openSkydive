import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { counted, fill, fillParts, listed, LOCALES, overEnglish, resolveUiLocale, textIn, type UiLocale } from "../src/i18n";
import untranslated from "../src/i18n/untranslated.json";

/** Every text by its path, so two languages can be compared: "onboarding.starters.0". */
function texts(node: unknown, path = ""): Record<string, string> {
  if (typeof node === "string") return { [path]: node };
  if (typeof node !== "object" || node === null) throw new Error(`${path} is neither text nor a group of texts`);
  return Object.assign({}, ...Object.entries(node).map(([key, value]) => texts(value, path === "" ? key : `${path}.${key}`)));
}
const placeholders = (text: string): string => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort().join();
const tags = LOCALES.map(([tag]) => tag);
/** What the language's own file has: `textIn` fills its gaps with English. */
const fileOf = (path: string): Record<string, unknown> => JSON.parse(readFileSync(resolve(path), "utf8"));
const own = (tag: UiLocale): Record<string, string> =>
  texts({ ...fileOf(`src/i18n/${tag}.json`), ...(tag === "en" ? { bridge: fileOf("bridge/openskydive_bridge/messages.json") } : {}) });
const english = own("en");
const isPlural = (key: string): boolean => key.replace(/\.\w+$/, ".other") in english && /\.(zero|one|two|few|many|other)$/.test(key);
/** The texts a language needs: English's, with the plural forms of its own rules. */
const needed = (tag: UiLocale): string[] => {
  const forms = new Intl.PluralRules(tag).resolvedOptions().pluralCategories;
  const plural = Object.keys(english).filter((key) => isPlural(key) && key.endsWith(".other")).flatMap((key) => forms.map((form) => key.replace(/other$/, form)));
  return [...Object.keys(english).filter((key) => !isPlural(key)), ...plural].sort();
};

/** Names and what only joins two texts, which are the same in every language. */
const NAMES = [
  "bar.ask.from", "cloudVoice.sources.gemini.maker", "cloudVoice.sources.openai.maker", "cloudVoice.sources.gpt-live.maker",
  "cloudVoice.sources.qwen.maker", "settings.realtime.gemini-live.maker", "bridge.done.and",
];

/** The spoken answers that the bridge checks itself (voice_numbers.py), by the texts that tell people to say them. */
const TO_SAY: Record<string, RegExp> = {
  "bar.line.pausedMayGoOn": /\bcontinue\b|继续/,
  "bar.ask.earlyYes": /\byes\b|确认/,
  "bar.ask.earlyYesNoPicture": /\bno\b|不要/,
  "bridge.paused.byHandsDuringVoice": /\bcontinue\b|继续/,
  "bridge.voiceSaid.stopIsPause": /\bcontinue\b|继续/,
  "bridge.voiceSaid.wordPaused": /\bcontinue\b|继续/,
  "bridge.voiceSaid.heldNotCaught": /\bcontinue\b|继续/,
  "bridge.voiceSaid.nextHeld": /\bcontinue\b|继续/,
  "bridge.voiceSaid.askedWhich": /\bcontinue\b|继续/,
  "bridge.voiceSaid.notSentPaused": /\bcontinue\b|继续/,
  "bridge.voiceSaid.yesOrNo": /(\byes\b|确认).*(\bno\b|不要)/,
  "bridge.voiceSaid.yesOrNoClick": /(\byes\b|确认).*(\bno\b|不要)/,
  "settings.privacy.byVoice.help": /(\byes\b|确认).*(\bno\b|不要)/,
};

describe("every language", () => {
  it.each(tags)("tells people to say only what the bridge checks (%s)", (tag) => {
    const shown = texts(textIn(tag));
    expect(Object.entries(TO_SAY).filter(([key, words]) => !words.test(shown[key]!)).map(([key]) => key)).toEqual([]);
  });

  it.each(tags)("has every text, but for the gaps untranslated.json admits (%s)", (tag) => {
    const has = own(tag);
    const same = (key: string): boolean => tag !== "en" && has[key] === english[key] && !NAMES.includes(key);
    const gaps = needed(tag).filter((key) => !(key in has) || same(key));
    expect(gaps).toEqual((untranslated as Partial<Record<UiLocale, string[]>>)[tag] ?? []);
  });

  it("is one of the list, where untranslated.json admits its gaps", () => {
    expect(Object.keys(untranslated).filter((tag) => !tags.includes(tag as UiLocale))).toEqual([]);
  });

  it.each(tags)("has no text that is empty, unknown or takes other values than English (%s)", (tag) => {
    const known = new Set(needed(tag));
    const source = (key: string): string => english[key] ?? english[key.replace(/\w+$/, "other")] ?? "";
    const wrong = Object.entries(own(tag)).filter(([key, text]) => !known.has(key) || text.trim() === "" || placeholders(text) !== placeholders(source(key)));
    expect(wrong).toEqual([]);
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

describe("a language with gaps", () => {
  const base = { menu: { open: "Open", quit: "Quit" }, starters: ["a", "b"] };

  it("shows English there, and its own words elsewhere", () => {
    expect(overEnglish(base, { menu: { quit: "Beenden" } })).toEqual({ menu: { open: "Open", quit: "Beenden" }, starters: ["a", "b"] });
    expect(overEnglish(base, { starters: ["x", "y"] })).toEqual({ ...base, starters: ["x", "y"] });
    expect(overEnglish(base, {})).toEqual(base);
  });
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

describe("the interface's language", () => {
  afterEach(() => void vi.unstubAllGlobals());
  const onSystem = (tag: string) => vi.stubGlobal("openSkydiveSystemLanguage", tag);

  it("is the one picked in Settings, whatever the system's", () => {
    onSystem("zh-CN");
    expect(resolveUiLocale("en")).toBe("en");
    onSystem("en");
    expect(resolveUiLocale("zh-CN")).toBe("zh-CN");
  });

  it("is the system's while none is picked, and with one this version does not know", () => {
    for (const none of ["system", undefined, null, "tlh"]) {
      onSystem("zh-CN");
      expect(resolveUiLocale(none)).toBe("zh-CN");
      onSystem("en");
      expect(resolveUiLocale(none)).toBe("en");
    }
  });

  it("is English where the page is told of no system language it has", () => {
    onSystem("fr");
    expect(resolveUiLocale("system")).toBe("en");
    vi.unstubAllGlobals();
    expect(resolveUiLocale("system")).toBe("en");
  });
});
