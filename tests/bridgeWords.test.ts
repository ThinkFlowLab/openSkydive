import { expect, it, vi } from "vitest";
import { bridgeWords } from "../src/core/bridgeWords";
import { wordsOf } from "../src/core/said";
import { textIn } from "../src/i18n";

// German stands in for a language whose nouns keep their capital.
const german = vi.hoisted(() => ({ bridge: { ask: { outer: "Maus übernehmen für {step}?", inner: "Fenster ansehen" } } }));
vi.mock("../src/i18n", async (original) => {
  const real = await original<typeof import("../src/i18n")>();
  return { ...real, textIn: (locale: string) => (locale === "de" ? german : real.textIn(locale as "en")) };
});

it("keeps the capital of a sentence in another in a language that needs it", () => {
  const say = { code: "ask.outer", values: { step: { code: "ask.inner", values: {} } } };
  expect(bridgeWords(say, "de" as "en")).toBe("Maus übernehmen für Fenster ansehen?");
});

it("shows all of a sentence in English when this page does not know a part of it", () => {
  const code = "core.setup.runtime.problem";
  expect(bridgeWords({ code, values: { problem: "x" } }, "zh-CN")).not.toBeNull();
  const part = { text: "brand new", say: { code: "core.not.known", values: {} } };
  const said = { text: "Agent runtime: brand new", say: { code, values: { problem: part } } };
  expect(wordsOf(said, "zh-CN")).toBe("Agent runtime: brand new");
});

it("names a transfer that may be of a file or of money by a word for both", () => {
  expect((textIn("zh-CN").bridge as { allow: { transfer: string } }).allow.transfer).toBe("转移");
});

it("shows folder names in the interface language", () => {
  const values = { folder: { code: "folder.home-folder", values: {} } };
  const title = { code: "step.openFolder", values };
  const done = { code: "done.folderOpened", values };
  expect(bridgeWords(title, "zh-CN")).toBe("打开个人文件夹");
  expect(bridgeWords(done, "zh-CN")).toBe("正在打开个人文件夹。");
  expect(bridgeWords(title, "en")).toBe("Open “Home”");
  expect(bridgeWords(done, "en")).toBe("Opening “Home”.");
});
