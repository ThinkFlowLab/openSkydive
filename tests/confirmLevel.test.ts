import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  chosenIn,
  confirmationSwitches,
  confirmLevelOf,
  initialState,
  reduce,
  type ConfirmLevel,
  type OverlayInput,
  type OverlayState,
} from "../src/core/overlayState";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { CONFIRM_SHEET_ESCAPE, DOWNGRADE_ARM_MS } from "../src/ui/confirmLevel";
import { createView, PAGE_SEEING } from "../src/ui/view";
import { DEFAULTS } from "./fakeSettingsApi";

let root: HTMLElement;
let show: (state: OverlayState) => void;
let saved: ConfirmLevel[];
let save: ReturnType<typeof vi.fn<(level: ConfirmLevel) => Promise<void>>>;
let fail: Error | null;
let sheetOpen: boolean[];

const state = (inputs: OverlayInput[], preferences = {}): OverlayState => inputs.reduce(reduce, initialState(preferences));
const started = (preferences = {}): OverlayState =>
  state([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "Export this report", at: 0 }], preferences);
const prompt = (preferences = {}): OverlayState => state([{ type: "ui/open" }], preferences);
const opened = (preferences = {}): OverlayState => reduce(started(preferences), { type: "ui/open" });
const trigger = (): HTMLButtonElement => root.querySelector<HTMLButtonElement>('[data-part="confirm-level"]') as HTMLButtonElement;
const sheet = (): HTMLElement => root.querySelector<HTMLElement>('[data-part="confirm-sheet"]') as HTMLElement;
const hasSheet = (): boolean => root.querySelector('[data-part="confirm-sheet"]') !== null;
const option = (level: ConfirmLevel): HTMLButtonElement => sheet().querySelector<HTMLButtonElement>(`[data-level="${level}"]`) as HTMLButtonElement;
const settle = async (): Promise<void> => {
  for (let i = 0; i < 6; i += 1) await Promise.resolve();
};

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("openskydive.taskDone", "true");
  document.body.innerHTML = '<div id="root"></div>';
  root = document.getElementById("root") as HTMLElement;
  saved = [];
  fail = null;
  sheetOpen = [];
  save = vi.fn(async (level: ConfirmLevel) => {
    if (fail !== null) throw fail;
    saved.push(level);
  });
  show = createView(root, () => {}, () => NO_KEY_LABELS, true, async () => [], PAGE_SEEING, undefined, save, (open) => sheetOpen.push(open));
});

afterEach(() => {
  vi.useRealTimers();
});

describe("confirmation-level mapping", () => {
  it("shows the stricter level when both switches are on", () => {
    expect([confirmLevelOf(false, false), confirmLevelOf(true, false), confirmLevelOf(false, true), confirmLevelOf(true, true)]).toEqual([
      "off",
      "risky",
      "all",
      "all",
    ]);
  });

  it("writes both switches and keeps confirm-all as a strict extension of risky", () => {
    expect(confirmationSwitches("off")).toEqual({ confirmRisky: false, confirmAll: false });
    expect(confirmationSwitches("risky")).toEqual({ confirmRisky: true, confirmAll: false });
    expect(confirmationSwitches("all")).toEqual({ confirmRisky: true, confirmAll: true });
  });

  it("carries both stored switches into the overlay state", () => {
    expect(chosenIn(DEFAULTS)).toMatchObject({ confirmRisky: false, confirmAll: false });
    expect(chosenIn({ ...DEFAULTS, confirmRisky: true, confirmAll: true })).toMatchObject({ confirmRisky: true, confirmAll: true });
  });
});

describe("the confirmation-level control on the bar", () => {
  it("shows the current level between the status text and the right-side actions", () => {
    show(started({ confirmRisky: true, confirmAll: false, uiLocale: "zh-CN" }));
    const button = trigger();
    expect(button.textContent).toContain("仅确认风险");
    expect(button.getAttribute("aria-label")).toBe("确认级别：仅确认风险。点击更改。");
    expect(button.parentElement?.classList.contains("pill-row")).toBe(true);
    expect(button.closest(".actions")).toBeNull();
    expect(hasSheet()).toBe(false);
  });

  it("keeps the control available in the prompt and in the expanded task panel", () => {
    show(prompt({ uiLocale: "zh-CN" }));
    expect(trigger().parentElement?.classList.contains("panel-confirm")).toBe(true);
    expect(trigger().hidden).toBe(false);

    show(opened({ uiLocale: "zh-CN" }));
    expect(trigger().parentElement?.classList.contains("panel-head")).toBe(true);
    expect(trigger().hidden).toBe(false);
  });

  it("opens three explicit choices and does not cycle", () => {
    show(started({ confirmRisky: true, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    expect(sheet().hidden).toBe(false);
    expect(trigger().getAttribute("aria-expanded")).toBe("true");
    expect([option("off").getAttribute("aria-pressed"), option("risky").getAttribute("aria-pressed"), option("all").getAttribute("aria-pressed")]).toEqual([
      "false",
      "true",
      "false",
    ]);
    expect(document.activeElement).toBe(option("risky"));

    option("risky").click();
    expect(hasSheet()).toBe(false);
    expect(saved).toEqual([]);
  });

  it("saves an upgrade at once", async () => {
    show(started({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    option("all").click();
    await settle();
    expect(saved).toEqual(["all"]);
    expect(hasSheet()).toBe(false);
  });

  it("needs a second deliberate press before lowering the level", async () => {
    vi.useFakeTimers();
    show(started({ confirmRisky: true, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    option("off").click();

    expect(saved).toEqual([]);
    expect(sheet().hidden).toBe(false);
    expect(sheet().querySelector(".confirm-title")?.textContent).toBe("降低确认级别？");
    expect(option("off").closest(".confirm-options")?.hasAttribute("hidden")).toBe(true);
    const apply = sheet().querySelector<HTMLButtonElement>(".confirm-apply") as HTMLButtonElement;
    expect(apply.textContent).toBe("改为“不额外确认”");
    expect(document.activeElement).toBe(sheet().querySelector(".confirm-cancel"));

    apply.click();
    await settle();
    expect(saved).toEqual([]);

    vi.advanceTimersByTime(DOWNGRADE_ARM_MS);
    apply.click();
    await settle();
    expect(saved).toEqual(["off"]);
  });

  it("lets Cancel and Escape leave a downgrade without saving", () => {
    show(started({ confirmRisky: true, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    option("off").click();
    sheet().querySelector<HTMLButtonElement>(".confirm-cancel")?.click();
    expect(sheet().querySelector(".confirm-options")?.hasAttribute("hidden")).toBe(false);
    expect(saved).toEqual([]);
    expect(document.activeElement).toBe(option("off"));

    option("off").click();
    sheet().dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(sheet().querySelector(".confirm-options")?.hasAttribute("hidden")).toBe(false);
    sheet().dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(hasSheet()).toBe(false);
    expect(saved).toEqual([]);
  });

  it("says in the label, help and warning that the lowest level still asks for permanent deletion and unclear payments", () => {
    for (const [locale, label, help, first, second] of [
      [
        "en",
        "No extra confirmations",
        "Acts directly; still asks before deleting for good, and before paying when the amount or recipient is unclear",
        "deleting for good",
        "how much and to whom",
      ],
      [
        "zh-CN",
        "不额外确认",
        "直接执行；永久删除前，或付款时没说清金额和收款人，仍会先问",
        "永久删除",
        "金额和收款人",
      ],
    ] as const) {
      show(started({ confirmRisky: true, confirmAll: false, uiLocale: locale }));
      trigger().click();
      const off = option("off");
      expect(off.querySelector(".confirm-option-label")?.textContent).toBe(label);
      expect(off.querySelector(".confirm-option-help")?.textContent).toBe(help);
      off.click();
      const body = sheet().querySelector(".confirm-warning-text")?.textContent ?? "";
      expect(body).toContain(first);
      expect(body).toContain(second);
      trigger().click();
    }
  });

  it("tells the shell when the sheet opens and closes, including through state changes", () => {
    const working = started({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" });
    show(working);
    trigger().click();
    expect(sheetOpen).toEqual([true]);
    trigger().click();
    expect(sheetOpen).toEqual([true, false]);

    trigger().click();
    expect(sheetOpen).toEqual([true, false, true]);
    show(reduce(working, { type: "done", task: "t1", summary: "ok", steps: 0 }));
    expect(sheetOpen.at(-1)).toBe(false);
  });

  it("closes or cancels the sheet when the shell forwards a global Esc press", () => {
    show(started({ confirmRisky: true, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    option("off").click();
    window.dispatchEvent(new Event(CONFIRM_SHEET_ESCAPE));
    expect(sheet().querySelector(".confirm-options")?.hasAttribute("hidden")).toBe(false);
    expect(hasSheet()).toBe(true);
    window.dispatchEvent(new Event(CONFIRM_SHEET_ESCAPE));
    expect(hasSheet()).toBe(false);
    expect(saved).toEqual([]);
  });

  it("announces the saved level in the page after the sheet closes", async () => {
    show(started({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    const said = (): HTMLElement | null => root.querySelector<HTMLElement>('[data-part="confirm-level-said"]');
    expect(said()).not.toBeNull();
    expect(sheet().contains(said())).toBe(false);

    option("all").click();
    await settle();
    expect(hasSheet()).toBe(false);
    expect(said()?.getAttribute("role")).toBe("status");
    expect(said()?.textContent).toBe("确认级别已改为“全部确认”。从下一个任务开始生效。");
  });

  it("keeps the old level and shows the reason when saving fails", async () => {
    fail = new Error("disk is full");
    show(started({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    option("risky").click();
    await settle();
    expect(sheet().hidden).toBe(false);
    expect(sheet().querySelector('[role="alert"]')?.textContent).toContain("disk is full");
    expect(trigger().getAttribute("data-level")).toBe("off");
    expect(option("risky").disabled).toBe(false);
  });

  it("follows changes made in Settings and cancels a pending downgrade", () => {
    show(started({ confirmRisky: true, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    option("off").click();
    expect(sheet().querySelector(".confirm-downgrade")?.hasAttribute("hidden")).toBe(false);

    show(started({ confirmRisky: true, confirmAll: true, uiLocale: "zh-CN" }));
    expect(trigger().textContent).toContain("全部确认");
    expect(sheet().querySelector(".confirm-options")?.hasAttribute("hidden")).toBe(false);
    expect(option("all").getAttribute("aria-pressed")).toBe("true");
    expect(saved).toEqual([]);
  });

  it("says that a change applies from the next task only while a task runs", () => {
    show(started({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" }));
    trigger().click();
    expect(sheet().querySelector(".confirm-note")?.hasAttribute("hidden")).toBe(false);

    show(prompt({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" }));
    expect(hasSheet()).toBe(false);
    trigger().click();
    expect(sheet().querySelector(".confirm-note")?.hasAttribute("hidden")).toBe(true);
  });

  it("closes and hides itself while the bar lets clicks through", () => {
    const working = started({ confirmRisky: false, confirmAll: false, uiLocale: "zh-CN" });
    show(working);
    trigger().click();
    expect(sheet().hidden).toBe(false);

    const hands = reduce(working, { type: "hands", task: "t1", state: "busy", agreement: "a1", until_ms: 0 });
    show(hands);
    expect(hasSheet()).toBe(false);
    expect(root.querySelector('[data-part="confirm-level"]')).toBeNull();

    show(working);
    expect(trigger().parentElement?.classList.contains("pill-row")).toBe(true);
    trigger().click();
    expect(hasSheet()).toBe(true);
  });
});
