import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { NOW, SCREENS, visible } from "./screens";

const drawn = vi.hoisted(() => ({ keys: new Map<string, string>() }));

/**
 * A made-up language: every text of the files between marks that name it, ⟦12:…⟧. A value put into a text stands outside
 * its marks, so what a screen says outside marks did not come from the files.
 */
vi.mock("../src/i18n", async (original) => {
  const real = await original<typeof import("../src/i18n")>();
  const marked = (node: unknown, path: string): unknown => {
    if (typeof node === "string") {
      const id = String(drawn.keys.size);
      drawn.keys.set(id, path);
      return `⟦${id}:${node}⟧`;
    }
    if (Array.isArray(node)) return node.map((each, i) => marked(each, `${path}.${i}`));
    return Object.fromEntries(Object.entries(node as object).map(([key, value]) => [key, marked(value, path === "" ? key : `${path}.${key}`)]));
  };
  const text = marked(real.textIn("en"), "");
  const fill = (words: string, values: Record<string, string | number>): string => {
    const id = /^⟦(\d+):/.exec(words)?.[1];
    return words.replace(/\{(\w+)\}/g, (all, name: string) => (Object.hasOwn(values, name) ? `⟧${values[name]}⟦${id}:` : all));
  };
  const fillParts: typeof real.fillParts = (words, parts) => {
    const id = /^⟦(\d+):/.exec(words)?.[1];
    return real.fillParts(words.replace(/\{(\w+)\}/g, `⟧{$1}⟦${id}:`), parts);
  };
  const counted: typeof real.counted = (forms, count, locale) => fill(forms[new Intl.PluralRules(locale).select(count)] ?? forms.other, { count });
  return { ...real, textIn: () => text, fill, fillParts, counted };
});

/** What is right to show as it is, in any language. */
const AS_IT_IS: readonly RegExp[] = [
  /^(openSkydive|Google|Anthropic|OpenAI|(ChatGPT|Claude|Gemini) plan|OpenRouter|DeepSeek|Ollama|LM Studio|Gemini|Qwen|GPT Realtime|GPT-Live-1\.2|Local ASR \+ Chat)$/, // products
  /^(GPT-Live|Google, DeepSeek, LM Studio,|openSkydive 0\.1\.0)$/,
  /^(English|简体中文|中文（简体）|日本語|한국어|Español|Français|Deutsch)$/, // each language by its own name
  /^(⌥|Alt\+|Cmd\+|Win\+|Ctrl\+|Shift\+)?(Space|Backspace|Enter|Esc|[A-Z0-9,])$/, // keys
  /^(Tuesday|30 September 2025|a time|,? ?and|\d{1,2}:\d{2}\s[AP]M)$/, // dates, times and lists, which the platform writes
  /^([A-Z]+(_[A-Z]+)+|DashScope|Jiuwen CUA|⌘[A-Z])$/, // variables, the helper, Mac keys
  /^(https:\/\/your-server\/v1|openrouter\.ai\/keys\.|qwen3\.5:9b|qwen\/qwen4-35b-a3b|ollama pull m1)$/, // to be typed as it is
];

/** What the screens' own scenarios say: requests, steps, answers, and the words of the agent, its bridge and the core. */
const SCENARIO: readonly RegExp[] = [
  /^↳ (export the report|sort the invoices|plan the trip|open the notes)$/, // what a request follows
  /^(export the report|sort the invoices|plan the trip|open the notes|as a pdf|sorted|saved|put back|step \d|mark \d( ·)?|maker\/m1|send( it\?)?|row|“the row”|why|Mail|Notes|Gone|Microsoft PowerPoint)$/,
  /^("?sort it"?|next one( \(\+2\))?|[A-Z]\d|[mn]\d|later_kind|[\w.-]+(\/[\w.-]*)+|gemini-live-1|qwen3\.8-omni-1)$/,
  /^((OpenAI|ChatGPT plan|OpenRouter|Ollama|LM Studio) · )?(m\d|gpt-6\.1-terra|qwen\/qwen4-35b-a3b)( \((https:\/\/a\.test\/v1|OPENSKYDIVE_API_BASE)\))?$/, // the models the person connected
  /^(ada@example\.com|GPT-\d[\w. ]*|gpt-6\.1-terra)$/, // who is signed in to ChatGPT, and the plan's models
  /^(https?:\/\/(localhost:\d+|a\.test)\/v1|nowhere)$/, // their servers
  /^(settings-unreadable\.json|Permission denied \(os error 13\)|HTTP 40[14]|de-DE|0x80040154|fine|hm|refused|skipped|timed out|microphone|not trusted|the runtime did not answer|The disk is full|Voice connection failed\.|Couldn't check permissions: .*|Fast local model: on .*)$/,
  /^('?E1'?|改成蓝色|1500|129312, 1231|“open the report from last week .*”|“حوّل ألفًا وخمسمئة إلى آنا”)$/, // what stands in a sentence of the bridge
];
/** What no screen here shows, and why. */
const SHOWN_ELSEWHERE: readonly string[] = [
  "native.", // the core's menus and titles: native_text.rs
  "dictation.", "bar.changedWhile", // languageSwitch.test.ts
  "bar.buttons.pause", // Linux: view.test.ts
  "bar.goOn", // what Resume asks the agent: oneArrow.test.ts
  "cloudVoice.waitsForQuiet", // the controller says it: micHandover.test.ts
  "bar.ask.scroll.", "bar.ask.turnOn.", "bar.ask.showAll", // need a page with a layout: view.test.ts
  "bar.ask.allSteps.one", // the button comes with two steps
  "bar.confirmLevel.saved", "bar.confirmLevel.saveFailed", // after a save or a failed save: confirmLevel.test.ts
  "settings.unsavedChange", "settings.modes.qwenSetup.unavailable", // a change refused while the page goes: settingsView.test.ts
  "onboarding.keyKeychainNote", "voiceSetup.needsKey", // for a provider without a page for its keys; none is listed now
];
const expected = (rest: string): boolean => [...AS_IT_IS, ...SCENARIO].some((known) => known.test(rest));

/** Notes which texts the line shows, and gives what stands outside them. */
function outsideMarks(line: string, shown: Set<string>): string {
  for (const [, id] of line.matchAll(/⟦(\d+):/g)) shown.add(drawn.keys.get(id!)!);
  return line.replace(/⟦\d+:[^⟦⟧]*⟧/g, "\n").replace(/^(placeholder|title|aria-label|data-chip|alt|data-dry): /, "");
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout, so it has none
});
afterEach(() => vi.useRealTimers());

it("shows on no screen a text that is not in the language files, and shows every text there is", async () => {
  const shown = new Set<string>();
  const found = new Map<string, string>();
  for (const [name, draw] of Object.values(SCREENS).flat()) {
    localStorage.clear();
    const root = document.createElement("main");
    document.body.replaceChildren(root);
    await draw(root, "en");
    for (const rest of visible(root).flatMap((line) => outsideMarks(line, shown).split("\n")).map((each) => each.replace(/^\s*·?\s*|\s*[·—]?\s*$/g, ""))) {
      if (/\p{L}/u.test(rest) && !expected(rest)) found.set(rest, name);
    }
  }
  expect(Object.fromEntries(found)).toEqual({});
  expect([...drawn.keys.values()].filter((key) => !shown.has(key) && !SHOWN_ELSEWHERE.some((prefix) => key.startsWith(prefix)))).toEqual([]);
}, 60_000);
