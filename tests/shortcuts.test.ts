import { describe, expect, it } from "vitest";
import { ACTIONS, defaultBindings, findClashes, isGlobal, keyLabels, keysLabel, keysOf, NO_KEY_LABELS } from "../src/core/shortcuts";

const press = (code: string, mods: { ctrl?: boolean; alt?: boolean; shift?: boolean; meta?: boolean } = {}) => ({
  code,
  key: "",
  ctrlKey: mods.ctrl === true,
  altKey: mods.alt === true,
  shiftKey: mods.shift === true,
  metaKey: mods.meta === true,
});

describe("defaultBindings", () => {
  it("opens with Alt+Space on Mac", () => {
    expect(defaultBindings("mac").toggle).toBe("Alt+Space");
  });

  it("uses the Mac's keys on Windows, with Ctrl for Cmd", () => {
    const asOnMac = Object.entries(defaultBindings("mac")).map(([action, keys]) => [action, keys.replace("Cmd", "Ctrl")]);
    expect(defaultBindings("windows")).toEqual(Object.fromEntries(asOnMac));
  });

  it("differs from Windows on Linux only in the open key, as Alt+Space opens the window menu, and history", () => {
    expect(defaultBindings("linux")).toEqual({ ...defaultBindings("windows"), toggle: "Ctrl+Shift+Space", history: "Ctrl+H" });
  });

  it("uses Cmd for panel keys on Mac and Ctrl elsewhere", () => {
    expect(defaultBindings("mac").pause).toBe("Cmd+P");
    expect(defaultBindings("windows").pause).toBe("Ctrl+P");
  });

  it("numbers the mode keys in the order of the mode buttons: Act, Background, Dry run, Guide", () => {
    expect(defaultBindings("mac")).toMatchObject({ modeAct: "Cmd+1", modeBackground: "Cmd+2", modeDry: "Cmd+3", modeGuide: "Cmd+4" });
    for (const platform of ["windows", "linux"] as const) {
      expect(defaultBindings(platform)).toMatchObject({ modeAct: "Ctrl+1", modeBackground: "Ctrl+2", modeDry: "Ctrl+3", modeGuide: "Ctrl+4" });
    }
  });

  it("uses each platform's history key", () => {
    expect(defaultBindings("mac").history).toBe("Cmd+Y");
    expect(defaultBindings("windows").history).toBe("Ctrl+Y");
    expect(defaultBindings("linux").history).toBe("Ctrl+H");
  });

  it("needs a modifier to allow a confirmation", () => {
    expect(defaultBindings("mac").allow).toBe("Cmd+Enter");
    expect(defaultBindings("windows").allow).toBe("Ctrl+Enter");
  });

  it.each(["mac", "windows", "linux"] as const)("binds every action on %s without a clash", (platform) => {
    const bindings = defaultBindings(platform);
    expect(Object.keys(bindings).sort()).toEqual([...ACTIONS].sort());
    expect(findClashes(bindings)).toEqual([]);
  });
});

describe("isGlobal", () => {
  it("is true only for the open shortcut", () => {
    expect(ACTIONS.filter(isGlobal)).toEqual(["toggle"]);
  });
});

describe("findClashes", () => {
  it("reports two actions bound to the same keys", () => {
    const bindings = { ...defaultBindings("mac"), mic: "Cmd+P" };
    expect(findClashes(bindings)).toEqual([{ keys: "Cmd+P", actions: ["pause", "mic"] }]);
  });

  it("skips an action left unset because another action took its default keys", () => {
    const bindings = { ...defaultBindings("mac"), history: "Cmd+4", modeGuide: "" };
    expect(findClashes(bindings)).toEqual([]);
  });

  it("treats modifier order and letter case as the same keys", () => {
    const bindings = { ...defaultBindings("mac"), mic: "shift+cmd+p", pause: "Cmd+Shift+P" };
    expect(findClashes(bindings)).toHaveLength(1);
  });
});

describe("keysOf", () => {
  it("names letters, digits and punctuation by the key's place, not the character it types", () => {
    expect(keysOf(press("KeyP", { meta: true }))?.place).toBe("Cmd+P");
    expect(keysOf(press("Digit2", { ctrl: true }))?.place).toBe("Ctrl+2");
    expect(keysOf(press("Comma", { meta: true }))?.place).toBe("Cmd+,");
    expect(keysOf(press("KeyK", { alt: true, ctrl: true }))?.place).toBe("Ctrl+Alt+K");
  });

  it("names Enter, Backspace and Space as they are stored", () => {
    expect(keysOf(press("Enter", { meta: true }))?.place).toBe("Cmd+Enter");
    expect(keysOf(press("Backspace", { ctrl: true }))?.place).toBe("Ctrl+Backspace");
    expect(keysOf(press("Space", { alt: true, shift: true }))?.place).toBe("Alt+Shift+Space");
  });

  it("is null while only modifiers are down", () => {
    expect(keysOf(press("MetaLeft", { meta: true }))).toBeNull();
    expect(keysOf(press("ShiftRight", { shift: true }))).toBeNull();
  });
});

describe("keysLabel", () => {
  it("writes Mac keys as symbols", () => {
    expect(keysLabel("Alt+Space", "mac")).toBe("⌥Space");
    expect(keysLabel("Cmd+Enter", "mac")).toBe("⌘↩");
    expect(keysLabel("Cmd+Backspace", "mac")).toBe("⌘⌫");
    expect(keysLabel("Ctrl+Alt+Shift+Cmd+K", "mac")).toBe("⌃⌥⇧⌘K");
  });

  it("keeps a modifier it has no symbol for, and a key that only ends in Enter", () => {
    expect(keysLabel("Hyper+K", "mac")).toBe("Hyper+K");
    expect(keysLabel("Cmd+NumpadEnter", "mac")).toBe("⌘NumpadEnter");
    expect(keysLabel("Enter", "mac")).toBe("↩");
  });

  it("writes keys elsewhere as they are stored", () => {
    expect(keysLabel("Ctrl+Shift+Space", "windows")).toBe("Ctrl+Shift+Space");
  });
});

describe("keyLabels", () => {
  it("labels every action and the fixed stop keys", () => {
    const labels = keyLabels(defaultBindings("mac"), "mac");
    expect(labels.pause).toBe("⌘P");
    expect(labels.toggle).toBe("⌥Space");
    expect(labels.stop).toBe("Esc Esc");
  });

  it("has an empty set for when hints are off", () => {
    expect(Object.values(NO_KEY_LABELS).every((label) => label === "")).toBe(true);
    expect(Object.keys(NO_KEY_LABELS).sort()).toEqual([...ACTIONS, "stop", "run"].sort());
  });
});

it("lets AltGr enter a character instead of running a Ctrl+Alt binding", () => {
  const altGr = { ...press("KeyQ", { ctrl: true, alt: true }), getModifierState: (key: string) => key === "AltGraph" };
  expect(keysOf(altGr)).toBeNull();
});
