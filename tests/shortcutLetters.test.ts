import { describe, expect, it } from "vitest";
import type { Intent } from "../src/core/intent";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { defaultBindings, findClashes, keysLabel, type Action, type Platform } from "../src/core/shortcuts";
import { PanelKeys } from "../src/ui/panelKeys";

const working = ([
  { type: "ui/open" },
  { type: "ui/submit", task: "t1", text: "Export", at: 0 },
  { type: "step", task: "t1", n: 1, title: "x", dry: false },
] as OverlayInput[]).reduce(reduce, initialState());
const done = reduce(working, { type: "done", task: "t1", summary: "Saved it", steps: 1 });

/** A key by its place on a US keyboard and the character this layout types there, with ⌘ on a Mac and Ctrl elsewhere. */
const key = (platform: Platform, code: string, typed: string, more: KeyboardEventInit = {}): KeyboardEvent =>
  new KeyboardEvent("keydown", { code, key: typed, metaKey: platform === "mac", ctrlKey: platform !== "mac", cancelable: true, bubbles: true, ...more });

const HISTORY = { type: "toggleDrawer", drawer: "history" };
const SETTINGS = { type: "openPane", pane: "models" };

/** What the panel does on this key, with the shortcuts this person changed. */
async function does(platform: Platform, event: KeyboardEvent, current: OverlayState, changed: Partial<Record<Action, string>> = {}): Promise<Intent | null> {
  const bindings = { ...defaultBindings(platform), ...changed };
  const keys = await PanelKeys.load({ platform, bindings: async () => bindings, showHints: async () => true });
  const handled: Intent[] = [];
  keys.press(event, { current, handle: (intent) => void handled.push(intent) });
  expect(event.defaultPrevented).toBe(handled.length > 0);
  return handled[0] ?? null;
}

describe.each(["mac", "windows"] as const)("a default shortcut on %s", (platform) => {
  it.each([
    ["QWERTZ Y", "KeyZ", "y", HISTORY],
    ["QWERTZ Z, undo in the box", "KeyY", "z", null],
    ["Dvorak P", "KeyR", "p", { type: "pause" }],
    ["Dvorak L, where a US keyboard has P", "KeyP", "l", null],
    ["AZERTY comma", "KeyM", ",", SETTINGS],
    ["AZERTY semicolon, where a US keyboard has the comma", "Comma", ";", null],
    ["Russian, where a US keyboard has P", "KeyP", "з", { type: "pause" }],
    ["Greek, where a US keyboard has P", "KeyP", "π", { type: "pause" }],
    ["Hebrew, where a US keyboard has the comma", "Comma", "ת", SETTINGS],
    ["US P with Caps Lock", "KeyP", "P", { type: "pause" }],
  ])("goes by the letter on the key: %s", async (_, code, typed, expected) => {
    expect(await does(platform, key(platform, code, typed), working)).toEqual(expected);
  });

  it("Dvorak L does not run a finished task again, and its R does", async () => {
    expect(await does(platform, key(platform, "KeyR", "p"), done)).toBeNull();
    expect(await does(platform, key(platform, "KeyO", "r"), done)).toEqual({ type: "retry" });
  });

  it("the mode keys are the number keys, also where these type other characters without Shift", async () => {
    expect(await does(platform, key(platform, "Digit1", "&"), initialState())).toEqual({ type: "setMode", mode: "act" });
    expect(await does(platform, key(platform, "Digit6", "-"), initialState(), { pause: "Ctrl+letter:-" })).toBeNull();
  });
});

describe("a shortcut stored by an earlier version, by the key's place", () => {
  const changed = { pause: "Ctrl+Q" };

  it("still works on the key it was recorded with, and on no other", async () => {
    expect(await does("windows", key("windows", "KeyQ", "a"), working, changed)).toEqual({ type: "pause" });
    expect(await does("windows", key("windows", "KeyA", "q"), working, changed)).toBeNull();
    expect(await does("windows", key("windows", "KeyQ", "q"), working, changed)).toEqual({ type: "pause" });
  });

  it("wins over a default whose letter is on that key", async () => {
    expect(await does("windows", key("windows", "KeyZ", "y"), working, { pause: "Ctrl+Z" })).toEqual({ type: "pause" });
  });

  it("works with Alt, which changes the character on a Mac", async () => {
    expect(await does("mac", key("mac", "KeyK", "˚", { altKey: true }), working, { pause: "Alt+Cmd+K" })).toEqual({ type: "pause" });
  });
});

describe("a shortcut recorded by its letter", () => {
  const pause = "Ctrl+letter:A";

  it("works on the key with that letter alone, and shows it", async () => {
    expect(await does("windows", key("windows", "KeyQ", "a"), working, { pause })).toEqual({ type: "pause" });
    expect(await does("windows", key("windows", "KeyA", "q"), working, { pause })).toBeNull();
    expect(keysLabel(pause, "windows")).toBe("Ctrl+A");
    expect(keysLabel(pause, "mac")).toBe("⌃A");
  });
});

it("finds a clash between a letter and the same letter of an earlier version", () => {
  expect(findClashes({ ...defaultBindings("windows"), mic: "Ctrl+letter:P" })[0]?.actions).toEqual(["pause", "mic"]);
});
