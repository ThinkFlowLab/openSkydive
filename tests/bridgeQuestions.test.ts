import { beforeEach, describe, expect, it } from "vitest";
import zhCN from "../src/i18n/zh-CN.json";
import { bridgeWords } from "../src/core/bridgeWords";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import type { Say } from "../src/core/protocol";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { createMascotView } from "../src/ui/mascotView";
import { createView } from "../src/ui/view";

const said = (code: string, values: Say["values"] = {}): Say => ({ code, values });
const run = said("ask.run", { where: "Terminal", what: '"rm -rf ~/x⏎"' });
const TAKE_OVER = said("ask.takeOver", { step: run });
const confirm = (question: Say | undefined, more: object = {}): OverlayInput => ({
  type: "confirm", task: "t1", id: "c1", question: "in English?", allow: "Take over", whole: true, ...more,
  ...(question ? { say: { question, allow: said("allow.takeOver") } } : {}),
}) as OverlayInput;
const after = (...inputs: OverlayInput[]): OverlayState =>
  ({ ...([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "x", at: 0 }, ...inputs] as OverlayInput[]).reduce(reduce, initialState({ uiLocale: "zh-CN" })), view: "panel" });

describe("a sentence that goes on another", () => {
  it("begins in lower case after a word, and leaves its full stop to a question mark, as the bridge writes it", () => {
    expect(bridgeWords(TAKE_OVER, "en")).toBe('Take over your mouse and keyboard to run in Terminal: "rm -rf ~/x⏎"?');
    expect(bridgeWords(said("ask.question", { step: said("ask.stop") }), "en")).toBe("To stop: press Esc, or move the mouse?");
    expect(bridgeWords(said("ask.question", { step: said("ask.stop") }), "zh-CN")).toBe("停止方法：按 Esc，或移动鼠标？");
    expect(bridgeWords(said("voiceLink.failed", { why: said("voiceLink.checkSettings") }), "en")).toBe("Voice connection failed. Check your voice settings.");
    expect(bridgeWords(said("ask.takeOver", { step: "Zoom. In" }), "en")).toBe("Take over your mouse and keyboard to Zoom. In?");
  });
});

describe("a question before a step", () => {
  let root: HTMLElement;
  let show: (state: OverlayState) => void;
  const text = (part: string): string => root.querySelector(`[data-part=${part}]`)?.textContent ?? "";
  const allow = (): string => root.querySelector("[data-part=ask-foot] .primary")?.textContent ?? "";
  beforeEach(() => {
    document.body.replaceChildren((root = document.createElement("main")));
    show = createView(root, () => {}, () => NO_KEY_LABELS, true, async () => []);
  });

  it("is in the interface's language, with the whole command and the button's word", () => {
    show(after(confirm(TAKE_OVER)));
    expect(text("question")).toBe('接管你的鼠标和键盘来执行以下操作：在 Terminal 中运行："rm -rf ~/x⏎"？');
    expect(allow()).toContain(zhCN.bridge.allow.takeOver);
  });

  it("is in the bridge's English where the page does not know one of its codes", () => {
    for (const say of [undefined, said("ask.later"), said("ask.takeOver", { step: said("ask.later") })]) {
      show(after(confirm(say)));
      expect(text("question")).toBe("in English?");
    }
  });

  it("does not take the words of the question before it", () => {
    show(after(confirm(TAKE_OVER), { type: "thinking", task: "t1" }, confirm(undefined)));
    expect([text("question"), allow()]).toEqual(["in English?", "Take over"]);
  });

  it("names its button in the answer to a yes that came too early", () => {
    expect(after(confirm(TAKE_OVER), { type: "ui/unseenYes" }).voiceAlert).toContain(`“${zhCN.bridge.allow.takeOver}”`);
  });

  it("is on the pill and with the mascot too", () => {
    const state = after(confirm(TAKE_OVER, { whole: false }));
    show({ ...state, view: "pill" });
    expect(text("title")).toContain("接管你的鼠标和键盘");
    createMascotView(root, { invoke: async () => undefined }, () => () => {})(state);
    expect(root.querySelector("[aria-label]")?.getAttribute("aria-label")).toContain("接管你的鼠标和键盘");
  });
});
