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
/** What a button can show a key for: every action, plus the fixed Esc Esc that stops a task and the box's Enter. */
export type KeyLabels = Record<Action | "stop" | "run", string>;

/** What the system did not give the app, usually because another app has it: `KeyTrouble` in src-tauri/src/shortcuts.rs. */
export interface KeyTrouble {
  /** The key named for opening the bar, and the other one that does open it. */
  open: { keys: string; instead: string | null } | null;
  /** Esc, which stops a task when pressed twice. */
  stop: boolean;
}
export const NO_KEY_TROUBLE: KeyTrouble = { open: null, stop: false };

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

/** Before a recorded key that is named by its letter; one recorded by an earlier version has its place on a US keyboard. */
const BY_LETTER = "letter:";

const normalize = (keys: string): string => {
  const parts = keys.replace(BY_LETTER, "").split("+").map((part) => part.trim().toLowerCase());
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

export type KeyPress = Pick<KeyboardEvent, "key" | "code" | "ctrlKey" | "altKey" | "shiftKey" | "metaKey"> & Partial<Pick<KeyboardEvent, "getModifierState">>;

export type ComposingKey = Pick<KeyboardEvent, "key" | "keyCode" | "isComposing" | "ctrlKey" | "metaKey">;

/** Whether the input method took the key (code 229), or it would send or drop the words being composed. */
export const forInputMethod = ({ key, keyCode, isComposing, ctrlKey, metaKey }: ComposingKey): boolean =>
  keyCode === 229 || (isComposing && !((ctrlKey || metaKey) && key.length === 1));

const CODE_NAMES: Record<string, string> = { Comma: ",", Period: ".", Slash: "/", Semicolon: ";", Quote: "'", Minus: "-", Equal: "=" };
const MODIFIER_CODE = /^(Control|Alt|Shift|Meta|OS)(Left|Right)?$/;

export interface PressedKeys {
  /** Named by the key's place on a US keyboard. */
  place: string;
  /** Named by the letter, digit or mark on the key; by its place where it types none of ours. */
  letter: string;
  /** Whether the key itself typed that letter. */
  typed: boolean;
}

/** A key press written as bindings are stored, such as "Cmd+P". Null while only modifiers are down. */
export function keysOf(press: KeyPress): PressedKeys | null {
  if (press.getModifierState?.("AltGraph") || MODIFIER_CODE.test(press.code)) return null;
  const mods = [press.ctrlKey && "Ctrl", press.altKey && "Alt", press.shiftKey && "Shift", press.metaKey && "Cmd"];
  const withMods = (key: string): string => [...mods.filter((mod) => mod !== false), key].join("+");
  const typed = typesLetter(press);
  return { place: withMods(keyName(press.code)), letter: withMods(typed ? press.key.toUpperCase() : keyName(press.code)), typed };
}

/** ⌥ changes the character, number keys may type another one, and other scripts have the Latin letters by place. */
const typesLetter = ({ key, code, altKey }: KeyPress): boolean =>
  !altKey && !/^(Digit|Numpad)/.test(code) && /^[A-Za-z,./;'=-]$/.test(key);

/** These answer a question or start a task, so they never win where two shortcuts a person set meet on one key. */
const COMMITS: readonly Action[] = ["allow", "skip", "rerun"];

/** The panel action of these keys: Pause first, then one a person set. Without `BY_LETTER` such a one goes by its place. */
export function actionFor({ place, letter, typed }: PressedKeys, bindings: Bindings, platform: Platform): Action | undefined {
  const defaults = defaultBindings(platform);
  const isSet = (action: Action): boolean => bindings[action] !== defaults[action];
  const isHere = (action: Action): boolean =>
    bindings[action].includes(BY_LETTER) ? typed && sameKeys(bindings[action], letter) : sameKeys(bindings[action], isSet(action) ? place : letter);
  const here = ACTIONS.filter((action) => !isGlobal(action) && isHere(action));
  if (here.includes("pause")) return "pause";
  const set = here.filter(isSet);
  const candidates = set.length > 0 ? set : here;
  return candidates.length > 1 ? candidates.find((action) => !COMMITS.includes(action)) : candidates[0];
}

/** What these keys do now, the open key included. */
export const usedBy = (pressed: PressedKeys, bindings: Bindings, platform: Platform): Action | undefined =>
  sameKeys(bindings.toggle, recordedKeys("toggle", pressed, platform)) ? "toggle" : actionFor(pressed, bindings, platform);

/** What to store for keys recorded for an action. The system registers the open key by place on a Mac, by letter elsewhere. */
export function recordedKeys(action: Action, { place, letter }: PressedKeys, platform: Platform): string {
  if (isGlobal(action)) return platform === "mac" ? place : letter;
  return letter === place ? place : letter.replace(/[^+]+$/, (key) => BY_LETTER + key);
}

/** "KeyP" is "P", "Digit1" is "1", "Comma" is ","; other codes such as "Enter" keep their name. */
const keyName = (code: string): string =>
  /^(?:Key|Digit)(\w)$/.exec(code)?.[1] ?? CODE_NAMES[code] ?? code;

const MAC_SYMBOLS = { Ctrl: "⌃", Control: "⌃", Alt: "⌥", Option: "⌥", Shift: "⇧", Cmd: "⌘", Command: "⌘", Super: "⌘" } as const;
const MAC_MODIFIER = /(Ctrl|Control|Alt|Option|Shift|Cmd|Command|Super)\+/g;
const MAC_LAST_KEY = /(?<=^|\+)(Enter|Backspace)$/;

/** Keys as each system writes them: ⌘↩ on a Mac, Ctrl+Enter elsewhere. An unknown modifier keeps its "+". */
export function keysLabel(keys: string, platform: Platform): string {
  const plain = keys.replace(BY_LETTER, "");
  if (platform === "windows") return plain.replace(/\bCmd\+/g, "Win+");
  if (platform !== "mac") return plain;
  return plain
    .replace(MAC_LAST_KEY, (key: string) => (key === "Enter" ? "↩" : "⌫"))
    // The pattern matches only the table's names, so the lookup always finds one.
    .replace(MAC_MODIFIER, (_: string, mod: string) => MAC_SYMBOLS[mod as keyof typeof MAC_SYMBOLS]);
}

export function keyLabels(bindings: Bindings, platform: Platform): KeyLabels {
  const labels = { stop: "Esc Esc", run: "Enter" } as KeyLabels;
  for (const action of ACTIONS) labels[action] = keysLabel(bindings[action], platform);
  return labels;
}

export const NO_KEY_LABELS: KeyLabels = Object.fromEntries([...ACTIONS, "stop", "run"].map((id) => [id, ""])) as KeyLabels;
