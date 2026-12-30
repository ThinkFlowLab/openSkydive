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
const failed = reduce(working, { type: "failed", task: "t1", reason: "No answer", detail: "" });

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
  keys.press(event, { pausedUnasked: null, current, handle: (intent) => void handled.push(intent) });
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

  it("Dvorak L does not run a failed task again, and its R does", async () => {
    expect(await does(platform, key(platform, "KeyR", "p"), failed)).toBeNull();
    expect(await does(platform, key(platform, "KeyO", "r"), failed)).toEqual({ type: "retry" });
  });

  it("the mode keys are the number keys, also where these type other characters without Shift", async () => {
    expect(await does(platform, key(platform, "Digit1", "&"), initialState())).toEqual({ type: "setMode", mode: "act" });
    expect(await does(platform, key(platform, "Digit6", "-"), initialState(), { pause: "Ctrl+letter:-" })).toBeNull();
  });
});

describe("in a box with words on Windows, QWERTZ keeps the keys that edit the text", () => {
  it.each([
    ["Y, redo", "KeyZ", "y"],
    ["Z, undo", "KeyY", "z"],
  ])("%s", async (_, code, typed) => {
    const box = document.createElement("textarea");
    box.value = "change the file";
    const event = key("windows", code, typed);
    box.dispatchEvent(event);
    expect(event.target).toBe(box);
    expect(await does("windows", event, working)).toBeNull();
  });
});

describe("Pause set to keys that edit the text on Windows, in a box with words", () => {
  const pressIn = (code: string, typed: string): KeyboardEvent => {
    const event = key("windows", code, typed);
    Object.assign(document.createElement("textarea"), { value: "change the file" }).dispatchEvent(event);
    return event;
  };

  it.each([
    ["Ctrl+Z", "QWERTZ Y, by its place", "KeyZ", "y"],
    ["Ctrl+Y", "QWERTZ Z, by its place", "KeyY", "z"],
    ["Ctrl+letter:Y", "QWERTZ Y, by its letter", "KeyZ", "y"],
    ["Ctrl+Y", "US Y", "KeyY", "y"],
    ["Ctrl+Backspace", "Backspace", "Backspace", "Backspace"],
  ])("%s pauses a running task: %s", async (pause, _, code, typed) => {
    expect(await does("windows", pressIn(code, typed), working, { pause })).toEqual({ type: "pause" });
  });

  it("leaves the keys to the box while no task runs", async () => {
    expect(await does("windows", pressIn("KeyY", "y"), initialState(), { pause: "Ctrl+Y", history: "" })).toBeNull();
  });
});

describe("a shortcut recorded by its letter acts on no second key whose US place has that name", () => {
  const asking = reduce(working, { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" });

  it.each([
    ["Russian . and ю", "Ctrl+letter:.", ["Slash", "."], ["Period", "ю"]],
    ["Greek ; and the accent", "Ctrl+letter:;", ["KeyQ", ";"], ["Semicolon", "Dead"]],
    ["Turkish i and ı", "Ctrl+letter:I", ["Quote", "i"], ["KeyI", "ı"]],
  ] as const)("%s", async (_, allow, [code, typed], [other, otherTyped]) => {
    expect(await does("windows", key("windows", code, typed), asking, { allow })).toEqual({ type: "answer", allow: true });
    expect(await does("windows", key("windows", other, otherTyped), asking, { allow })).toBeNull();
  });
});

it.each([["allow", "Ctrl+R"], ["skip", "Ctrl+R"], ["allow", "Ctrl+letter:P"], ["history", "Ctrl+R"]] as const)(
  "the key that shows Pause pauses, whatever %s was set to: %s on Dvorak and Colemak",
  async (action, keys) => {
    const asking = reduce(working, { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" });
    const changed = { rerun: "Ctrl+Shift+R", [action]: keys };
    expect(await does("windows", key("windows", "KeyR", "p"), asking, changed)).toEqual({ type: "pause" });
  },
);

describe("a shortcut stored by an earlier version, by the key's place", () => {
  const changed = { pause: "Ctrl+Q" };

  it("still works on the key it was recorded with, and on no other", async () => {
    expect(await does("windows", key("windows", "KeyQ", "a"), working, changed)).toEqual({ type: "pause" });
    expect(await does("windows", key("windows", "KeyA", "q"), working, changed)).toBeNull();
    expect(await does("windows", key("windows", "KeyQ", "q"), working, changed)).toEqual({ type: "pause" });
  });

  it("wins over a default whose letter is on that key", async () => {
    expect(await does("windows", key("windows", "KeyZ", "y"), failed, { rerun: "Ctrl+Z" })).toEqual({ type: "retry" });
    expect(await does("windows", key("windows", "KeyZ", "y"), working, { pause: "Ctrl+Z" })).toEqual({ type: "pause" });
  });

  const ASKING = reduce(working, { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" });

  it.each([
    ["allow", ASKING],
    ["skip", ASKING],
    ["rerun", failed],
  ] as const)("that is %s gives way to another shortcut recorded for that key, by letter or by place", async (action, current) => {
    const old = { [action]: "Ctrl+Q" };
    const a = (): KeyboardEvent => key("windows", "KeyQ", "a");
    expect(await does("windows", a(), current, old)).not.toBeNull();
    expect(await does("windows", a(), current, { ...old, history: "Ctrl+letter:A" })).toEqual(HISTORY);
    expect(await does("windows", a(), current, { [action]: "Ctrl+letter:A", history: "Ctrl+Q" })).toEqual(HISTORY);
    expect(await does("windows", key("windows", "KeyA", "q"), current, { ...old, history: "Ctrl+letter:Q" })).toEqual(HISTORY);
    const other = action === "allow" ? "skip" : "allow";
    expect(await does("windows", a(), current, { ...old, [other]: "Ctrl+letter:A" })).toBeNull();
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
