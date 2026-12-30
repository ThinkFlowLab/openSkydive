// A button shows its key only where pressing that key does something now.
import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { defaultBindings, type Bindings, type Platform } from "../src/core/shortcuts";
import { PanelKeys, type KeyboardAt } from "../src/ui/panelKeys";
import { createView, type Intent } from "../src/ui/view";

const keysOn = (platform: Platform, changed: Partial<Bindings> = {}): Promise<PanelKeys> =>
  PanelKeys.load({ platform, bindings: async () => ({ ...defaultBindings(platform), ...changed }), showHints: async () => true });
const box = (value = ""): HTMLTextAreaElement => Object.assign(document.createElement("textarea"), { value });
const inBox = (value = ""): KeyboardAt => ({ inWindow: true, on: box(value) });

describe("the keys a button may name", () => {
  it("are only those that work from any app while another app has the keyboard", async () => {
    const labels = (await keysOn("windows")).labels({ inWindow: false, on: box() });
    expect(Object.entries(labels).filter(([, keys]) => keys !== "")).toEqual([["toggle", "Alt+Space"], ["stop", "Esc Esc"]]);
  });

  it("are all of them once the panel has the keyboard, on no box", async () => {
    const labels = (await keysOn("windows")).labels({ inWindow: true, on: document.body });
    expect([labels.pause, labels.history, labels.skip, labels.allow]).toEqual(["Ctrl+P", "Ctrl+Y", "Ctrl+Backspace", "Ctrl+Enter"]);
    expect(labels.run).toBe(""); // Enter starts a task from the box alone
  });

  it("leave out Ctrl+Y in a box, and Ctrl+Backspace in one with words: Windows edits the text with them", async () => {
    const keys = await keysOn("windows");
    const empty = keys.labels(inBox());
    expect([empty.history, empty.skip, empty.run]).toEqual(["", "Ctrl+Backspace", "Enter"]);
    const written = keys.labels(inBox("Export"));
    expect([written.history, written.skip, written.pause]).toEqual(["", "", "Ctrl+P"]);
  });

  it("go by the keys, not by the action they belong to", async () => {
    const labels = (await keysOn("windows", { history: "Ctrl+H", rerun: "Ctrl+Y" })).labels(inBox("Export"));
    expect([labels.history, labels.rerun]).toEqual(["Ctrl+H", ""]);
  });

  it.each(["Ctrl+Y", "Ctrl+Backspace"])("name Pause's %s in a box with words too, where it pauses", async (pause) => {
    expect((await keysOn("windows", { pause, history: "", skip: "" })).labels(inBox("Export")).pause).toBe(pause);
  });

  it.each(["mac", "linux"] as const)("are not cut on %s, where the panel takes them in a box too", async (platform) => {
    const labels = (await keysOn(platform)).labels(inBox("Export"));
    expect([labels.history, labels.skip].includes("")).toBe(false);
  });
});

describe("the bar when the keyboard comes or goes", () => {
  let root: HTMLElement;
  let at: KeyboardAt;
  let keys: PanelKeys;
  const intents: Intent[] = [];
  const state = (...inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
  const working: OverlayInput[] = [
    { type: "ui/open" },
    { type: "ui/submit", task: "t1", text: "Export", at: 0 },
    { type: "step", task: "t1", n: 1, title: "Export", dry: false },
    { type: "ui/open" },
  ];
  const button = (name: string): HTMLButtonElement => root.querySelector<HTMLButtonElement>(`button[aria-label="${name}"]`)!;
  let show: (state: OverlayState) => void;

  beforeEach(async () => {
    document.body.innerHTML = '<div id="root"></div>';
    document.documentElement.dataset["platform"] = "linux"; // where Pause has a button in Act too
    root = document.getElementById("root") as HTMLElement;
    intents.length = 0;
    keys = await keysOn("windows");
    at = { inWindow: false, on: null };
    show = createView(root, (intent) => intents.push(intent), () => keys.labels(at), true, async () => []);
  });

  it("names Pause's key only while it has the keyboard, on the same button", () => {
    show(state(...working));
    const pause = button("Pause");
    expect(pause.dataset["chip"]).toBe("Pause");
    at = { inWindow: true, on: document.body };
    show(state(...working));
    expect(button("Pause")).toBe(pause);
    expect(pause.dataset["chip"]).toBe("Pause · Ctrl+P");
  });

  it("still takes a click that brings the keyboard along with it", async () => {
    show(state(...working));
    await new Promise((resolve) => setTimeout(resolve, 520));
    const pause = button("Pause");
    const send = (type: string): boolean => pause.dispatchEvent(new MouseEvent(type, { bubbles: true, detail: 1 }));
    send("mousedown");
    at = { inWindow: true, on: document.body };
    show(state(...working));
    send("click");
    expect(intents).toEqual([{ type: "pause" }]);
  });

  it("names no key on a mode or a microphone that cannot be used now", () => {
    at = { inWindow: true, on: document.body };
    show(state(...working));
    const chips = [...root.querySelectorAll<HTMLElement>("button:disabled[data-chip]")].map((each) => each.dataset["chip"]!);
    expect(chips.length).toBeGreaterThan(4);
    expect(chips.filter((chip) => chip.includes("Ctrl"))).toEqual([]);
  });
});
