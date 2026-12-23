export const ACTIONS = [
  "toggle",
  "pause",
  "mic",
  "modeAct",
  "modeDry",
  "modeGuide",
  "modeBackground",
  "allow",
  "skip",
  "rerun",
  "history",
  "settings",
] as const;

export type Action = (typeof ACTIONS)[number];
export type Platform = "mac" | "windows" | "linux";
export type Bindings = Record<Action, string>;
/** What a button can show a key for: every action, plus the fixed Esc Esc that stops a task. */
export type KeyLabels = Record<Action | "stop", string>;

export interface Clash {
  keys: string;
  actions: Action[];
}

/** Keeps in step with `defaults` in src-tauri/src/shortcuts.rs, which the app reads; this copy serves the browser preview. */
const MAC: Bindings = {
  toggle: "Alt+Space",
  pause: "Cmd+P",
  mic: "Cmd+D",
  modeAct: "Cmd+1",
  modeBackground: "Cmd+2",
  modeDry: "Cmd+3",
  modeGuide: "Cmd+4",
  allow: "Cmd+Enter",
  skip: "Cmd+Backspace",
  rerun: "Cmd+R",
  history: "Cmd+Y",
  settings: "Cmd+,",
};

/** The Mac's keys, with Ctrl in the part of ⌘. */
const WINDOWS: Bindings = {
  toggle: "Alt+Space",
  pause: "Ctrl+P",
  mic: "Ctrl+D",
  modeAct: "Ctrl+1",
  modeBackground: "Ctrl+2",
  modeDry: "Ctrl+3",
  modeGuide: "Ctrl+4",
  allow: "Ctrl+Enter",
  skip: "Ctrl+Backspace",
  rerun: "Ctrl+R",
  history: "Ctrl+Y",
  settings: "Ctrl+,",
};

/** Alt+Space opens the window menu in GNOME and KDE. */
const LINUX: Bindings = { ...WINDOWS, toggle: "Ctrl+Shift+Space", history: "Ctrl+H" };

const DEFAULTS: Record<Platform, Bindings> = { mac: MAC, windows: WINDOWS, linux: LINUX };

export function defaultBindings(platform: Platform): Bindings {
  return { ...DEFAULTS[platform] };
}

/** Global keys work from any app; the rest work only while the panel has the keyboard. */
export const isGlobal = (action: Action): boolean => action === "toggle";

const normalize = (keys: string): string => {
  const parts = keys.split("+").map((part) => part.trim().toLowerCase());
  const key = parts.pop() ?? "";
  return [...parts.sort(), key].join("+");
};

export const sameKeys = (a: string, b: string): boolean => normalize(a) === normalize(b);

/** Every set of keys that more than one action is bound to, in action order. */
export function findClashes(bindings: Bindings): Clash[] {
  const byKeys = new Map<string, Clash>();
  for (const action of ACTIONS) {
    if (bindings[action] === "") continue; // not set: its default was taken by another action
    const id = normalize(bindings[action]);
    const clash = byKeys.get(id) ?? { keys: bindings[action], actions: [] };
    clash.actions.push(action);
    byKeys.set(id, clash);
  }
  return [...byKeys.values()].filter((clash) => clash.actions.length > 1);
}

export type KeyPress = Pick<KeyboardEvent, "code" | "ctrlKey" | "altKey" | "shiftKey" | "metaKey">;

export type ComposingKey = Pick<KeyboardEvent, "key" | "keyCode" | "isComposing" | "ctrlKey" | "metaKey">;

/** Whether the input method took the key (code 229), or it would send or drop the words being composed. */
export const forInputMethod = ({ key, keyCode, isComposing, ctrlKey, metaKey }: ComposingKey): boolean =>
  keyCode === 229 || (isComposing && !((ctrlKey || metaKey) && key.length === 1));

const CODE_NAMES: Record<string, string> = { Comma: ",", Period: ".", Slash: "/", Semicolon: ";", Quote: "'", Minus: "-", Equal: "=" };
const MODIFIER_CODE = /^(Control|Alt|Shift|Meta|OS)(Left|Right)?$/;

/**
 * A key press written as bindings are stored, such as "Cmd+P". Reads the key's place
 * (`code`), because ⌥ changes the character a Mac key types. Null while only modifiers are down.
 */
export function keysOf(press: KeyPress): string | null {
  if (MODIFIER_CODE.test(press.code)) return null;
  const mods = [press.ctrlKey && "Ctrl", press.altKey && "Alt", press.shiftKey && "Shift", press.metaKey && "Cmd"];
  return [...mods.filter((mod) => mod !== false), keyName(press.code)].join("+");
}

/** "KeyP" is "P", "Digit1" is "1", "Comma" is ","; other codes such as "Enter" keep their name. */
const keyName = (code: string): string =>
  /^(?:Key|Digit)(\w)$/.exec(code)?.[1] ?? CODE_NAMES[code] ?? code;

const MAC_SYMBOLS = { Ctrl: "⌃", Control: "⌃", Alt: "⌥", Option: "⌥", Shift: "⇧", Cmd: "⌘", Command: "⌘", Super: "⌘" } as const;
const MAC_MODIFIER = /(Ctrl|Control|Alt|Option|Shift|Cmd|Command|Super)\+/g;
const MAC_LAST_KEY = /(?<=^|\+)(Enter|Backspace)$/;

/** Keys as each system writes them: ⌘↩ on a Mac, Ctrl+Enter elsewhere. An unknown modifier keeps its "+". */
export function keysLabel(keys: string, platform: Platform): string {
  if (platform !== "mac") return keys;
  return keys
    .replace(MAC_LAST_KEY, (key: string) => (key === "Enter" ? "↩" : "⌫"))
    // The pattern matches only the table's names, so the lookup always finds one.
    .replace(MAC_MODIFIER, (_: string, mod: string) => MAC_SYMBOLS[mod as keyof typeof MAC_SYMBOLS]);
}

export function keyLabels(bindings: Bindings, platform: Platform): KeyLabels {
  const labels = { stop: "Esc Esc" } as KeyLabels;
  for (const action of ACTIONS) labels[action] = keysLabel(bindings[action], platform);
  return labels;
}

export const NO_KEY_LABELS: KeyLabels = Object.fromEntries([...ACTIONS, "stop"].map((id) => [id, ""])) as KeyLabels;
