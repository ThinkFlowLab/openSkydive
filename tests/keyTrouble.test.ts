// A global key the system did not give the app is said on the bar and in Settings, and no button names it.
import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { defaultBindings, NO_KEY_LABELS, type KeyTrouble } from "../src/core/shortcuts";
import { createSettingsView } from "../src/settings/settingsView";
import { PanelKeys } from "../src/ui/panelKeys";
import { createView, type Intent } from "../src/ui/view";
import { FakeSettingsApi } from "./fakeSettingsApi";

const taken: KeyTrouble = { open: { keys: "Alt+Space", instead: "Ctrl+Shift+Space" }, stop: false };
const bothTaken: KeyTrouble = { open: { keys: "Alt+Space", instead: null }, stop: false };
const escTaken: KeyTrouble = { open: null, stop: true };
const open: OverlayInput = { type: "ui/open" };
const working: OverlayInput[] = [open, { type: "ui/submit", task: "t1", text: "Export", at: 0 }, { type: "step", task: "t1", n: 1, title: "Export", dry: false }];

let root: HTMLElement;
let intents: Intent[];
let show: (state: OverlayState) => void;
const part = (name: string): HTMLElement => root.querySelector<HTMLElement>(`[data-part=${name}]`)!;
const draw = (keyTrouble: KeyTrouble, inputs: OverlayInput[], uiLocale: "en" | "zh-CN" = "en"): void =>
  show(inputs.reduce(reduce, initialState({ keyTrouble, uiLocale })));

beforeEach(() => {
  document.body.innerHTML = '<div id="root"></div>';
  document.documentElement.dataset["platform"] = "windows";
  root = document.getElementById("root") as HTMLElement;
  intents = [];
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, async () => []);
});

describe("the bar", () => {
  it("says which key does not open it, which one does, and where to set another", () => {
    draw(taken, [open]);
    expect(part("key-trouble").hidden).toBe(false);
    expect(part("key-trouble").textContent).toContain("Alt+Space does not open the bar. Another app may be using it. Press Ctrl+Shift+Space instead.");
    part("key-trouble-fix").click();
    expect(intents).toEqual([{ type: "openPane", pane: "shortcuts" }]);
    draw(bothTaken, [open], "zh-CN");
    expect(part("key-trouble").textContent).toContain("Alt+Space 无法打开操作栏，可能已被其他应用占用。");
  });

  it("says while a task runs that Esc Esc cannot stop it, small and opened", () => {
    draw(escTaken, working);
    expect(part("tag").textContent).toBe("Esc Esc is off");
    draw(escTaken, [...working, open]);
    expect(part("key-trouble").textContent).toContain("Esc Esc cannot stop this task.");
    expect(part("key-trouble-fix").hidden).toBe(true);
  });

  it("says it beside the app that is shared and the dry run, not in their place", () => {
    draw(escTaken, [open, { type: "ui/submit", task: "t1", text: "Export", at: 0 }, { type: "step", task: "t1", n: 1, title: "Export", dry: true }]);
    expect(part("tag").textContent).toBe("Dry run · Esc Esc is off");
    show({ ...working.reduce(reduce, initialState({ keyTrouble: escTaken })), shared: "Mail" });
    expect(part("tag").textContent).toBe("Sharing: Mail · Esc Esc is off");
  });

  it("says nothing with all keys in place, over a question, or of Esc with no task", () => {
    draw({ open: null, stop: false }, [open]);
    expect(part("key-trouble").hidden).toBe(true);
    draw(escTaken, [open]);
    expect(part("key-trouble").hidden).toBe(true);
    draw(escTaken, [...working, open, { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" }]);
    expect(part("key-trouble").hidden).toBe(true);
  });

  it("still knows it after a task", () => {
    draw(taken, [...working, open, { type: "done", task: "t1", summary: "Saved", steps: 1 }, { type: "ui/close" }, { type: "ui/dismiss" }, open]);
    expect(part("key-trouble").hidden).toBe(false);
  });
});

it("a button names the key that works, or none", async () => {
  const keys = await PanelKeys.load({ platform: "windows", bindings: async () => defaultBindings("windows"), showHints: async () => true });
  const named = (trouble: KeyTrouble): string[] => {
    keys.trouble = trouble;
    const { toggle, stop } = keys.labels({ inWindow: false, on: null });
    return [toggle, stop];
  };
  expect(named(taken)).toEqual(["Ctrl+Shift+Space", "Esc Esc"]);
  expect(named(bothTaken)).toEqual(["", "Esc Esc"]);
  expect(named(escTaken)).toEqual(["Alt+Space", ""]);
});

it("Settings says it under the key", async () => {
  const api = new FakeSettingsApi();
  api.os = "windows";
  api.trouble = taken;
  await createSettingsView(root, api, "shortcuts", true);
  const row = root.querySelector("[data-action=toggle]")!.closest(".shortcut-row")!;
  expect(row.textContent).toContain("Press Ctrl+Shift+Space instead.");
});
