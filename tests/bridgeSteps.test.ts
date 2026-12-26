import { beforeEach, describe, expect, it } from "vitest";
import zhCN from "../src/i18n/zh-CN.json";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import type { Say } from "../src/core/protocol";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { windowEffects } from "../src/core/windowEffects";
import { createInkView } from "../src/ui/inkView";
import { createMascotView } from "../src/ui/mascotView";
import { createView } from "../src/ui/view";

const own = zhCN.bridge;
const said = (code: string, values: Say["values"] = {}): Say => ({ code, values });
const step = (n: number, title: Say | undefined, text = "in English"): OverlayInput => ({ type: "step", task: "t1", n, title: text, dry: false, ...(title ? { say: { title } } : {}) });
const OTHER = said("step.onOtherScreen", { title: "Click OK" });
const guide: OverlayInput = { type: "guide", task: "t1", n: 1, total: 1, title: "in English", shape: "circle", x: 1, y: 1, w: 9, h: 9, label: "in English", say: { title: OTHER, label: OTHER } };
const done = (summary: Say | undefined, text = "in English"): OverlayInput => ({ type: "done", task: "t1", summary: text, steps: 1, ...(summary ? { say: { summary } } : {}) });
const after = (...inputs: OverlayInput[]): OverlayState =>
  ({ ...([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "x", at: 0 }, ...inputs] as OverlayInput[]).reduce(reduce, initialState({ uiLocale: "zh-CN" })), view: "panel" });

let root: HTMLElement;
let show: (state: OverlayState) => void;
const text = (part: string): string => root.querySelector(`[data-part=${part}]`)?.textContent ?? "";
const mascot = (state: OverlayState): string => {
  const at = document.createElement("main");
  createMascotView(at, { invoke: async () => undefined }, () => () => {})(state);
  return at.querySelector("[aria-label]")?.getAttribute("aria-label") ?? "";
};
beforeEach(() => {
  document.body.replaceChildren((root = document.createElement("main")));
  show = createView(root, () => {}, () => NO_KEY_LABELS, true, async () => []);
});

describe("the titles of steps that the bridge writes", () => {
  it("are in the interface's language in the list, on the pill and with the mascot; the model's stay", () => {
    const state = after(step(1, said("step.demoRead")), step(2, undefined, "Click Save"), step(3, said("step.demoExport")));
    show(state);
    expect([...root.querySelectorAll("[data-part=steps] li")].map((row) => row.textContent)).toEqual([own.step.demoRead, "Click Save", own.step.demoExport]);
    show({ ...state, view: "pill" });
    expect(text("title")).toBe(own.step.demoExport);
    expect(mascot(state)).toContain(own.step.demoExport);
  });

  it("are in English for a code this page does not know", () => {
    show(after(step(1, said("step.later"))));
    expect(text("steps")).toBe("in English");
  });

  it("name a spot on another screen in the bar, with the mascot and beside the mark", () => {
    const state = after(guide);
    const shown = "Click OK（在另一块屏幕上）";
    show(state);
    expect(text("question")).toContain(shown);
    show({ ...state, view: "pill" });
    expect(text("title")).toBe(shown);
    expect(mascot(state)).toContain(shown);
    const ink = document.createElement("main");
    createInkView(ink)(state);
    expect(ink.querySelector("[data-part=ink-label]")?.textContent).toBe(shown);
  });
});

describe("how a task ended, in the bridge's words", () => {
  const all = said("done.allSteps", { total: 4 });

  it("is in the interface's language, and goes so into the history", () => {
    const state = after(done(all));
    show(state);
    expect(text("answer")).toBe("已完成全部 4 步");
    const effects = windowEffects(after(), state);
    expect(effects).toContainEqual(expect.objectContaining({ type: "record", entry: expect.objectContaining({ summary: "已完成全部 4 步" }) }));
  });

  it("keeps the model's answer before a warning of the bridge", () => {
    show(after(done(said("done.and", { summary: "Saved it.", note: said("done.notCleared") }))));
    expect(text("answer")).toBe(`Saved it.\n\n${own.done.notCleared}`);
  });

  it("is told to the model in English when the person follows up", () => {
    expect(after(done(all), { type: "ui/submit", task: "t1", text: "again", at: 1 }).turns[0]?.summary).toBe("in English");
  });

  it("is the words as they came for anyone else's answer", () => {
    show(after(done(undefined, "已保存")));
    expect(text("answer")).toBe("已保存");
  });
});
