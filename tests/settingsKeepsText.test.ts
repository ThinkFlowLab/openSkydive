// @vitest-environment jsdom
import { FakeChatGPT } from "./fakeChatGPT";
import { beforeEach, describe, expect, it } from "vitest";
import { defaultBindings, NO_KEY_TROUBLE } from "../src/core/shortcuts";
import type { HistoryItem, KeyStatus, Settings, SettingsApi } from "../src/settings/api";
import { FakeVoiceSetup } from "./fakeVoiceSetup";
import { createSettingsView, type SettingsView } from "../src/settings/settingsView";

const KEY = "fake-key-for-a-test";
const STORED: Settings = {
  model: { provider: "openrouter", model: "qwen/qwen4-35b-a3b" }, savedModels: [], customAddress: null, serverAddresses: {}, qwenWorkspace: null, taskModel: "configured",
  showMascot: true, mode: "act", micOn: true, keepListening: false, speakAnswers: false, confirmRisky: true, confirmAll: false,
  pauseOnInput: true, voiceApprovals: true, voiceSource: "dictation", voiceOn: null, voicePictures: {},
  language: "auto", backgroundInput: false, privateMode: false, privateApp: null, keepHistory: true, mcpEnabled: false,
  shortcuts: {}, showShortcutHints: true, checkUpdates: true, setupSeen: true,
};

let settings: Settings;
let stored: [string, string][];
let hasKey: boolean;
let geminiKey: boolean;
let localModel: string;
let entries: HistoryItem[];
let notesRefused: string | null;
let saves: number;
let root: HTMLElement;
let view: SettingsView;

const api: SettingsApi = {
  load: async () => structuredClone(settings),
  save: async (next) => {
    saves += 1;
    settings = structuredClone(next);
  },
  bindings: async () => defaultBindings("mac"),
  keyTrouble: async () => NO_KEY_TROUBLE,
  platform: () => "mac",
  history: async () => entries,
  clearHistory: async () => {},
  keyStatus: async (provider): Promise<KeyStatus> => ({ variable: `${provider.toUpperCase()}_API_KEY`, found: hasKey, source: hasKey ? "keychain" : null, addressFound: false }),
  brainStatus: async () => {
    const missing = geminiKey ? [] : ["GEMINI_API_KEY"];
    return { "gemini-live": { available: geminiKey, missing, capUsd: 3 }, "qwen-omni": { available: false, missing: ["DASHSCOPE_API_KEY"], capUsd: 3 } };
  },
  storeKey: async (variable, key) => void stored.push([variable, key]),
  voiceSetup: new FakeVoiceSetup(),
  voiceKeeper: { on: async () => {}, pictures: async () => {} },
  updateStatus: async () => ({ current: "0.1.0", available: null, lastCheck: "done", canInstall: false, install: { state: "idle" } }),
  checkForUpdate: async () => ({ current: "0.1.0", available: null, lastCheck: "done", canInstall: false, install: { state: "idle" } }),
  installUpdate: async () => {},
  cancelInstall: async () => {},
  onInstall: () => {},
  openUpdate: async () => {}, openReleaseNotes: async () => {},
  openRepository: async () => {},
  chatgpt: new FakeChatGPT(),
  appNotes: async () => {
    if (notesRefused !== null) throw new Error(notesRefused);
    return { neverSend: false, apps: [] };
  },
  addAppNote: async (app, note) => ({ neverSend: false, apps: [{ app, notes: [note] }] }),
  removeAppNote: async () => ({ neverSend: false, apps: [] }),
  setNeverSendNotes: async (neverSend) => ({ neverSend, apps: [] }),
  voiceInUse: async () => "dictation",
  runningApps: async () => [],
  checkSetup: async () => [],
  localModelStatus: async () => ({ status: "ok", text: localModel, fix: null, tested: true }),
  startAtLogin: async () => false,
  setStartAtLogin: async () => {},
};

const flush = (): Promise<void> => new Promise((done) => setTimeout(done, 0));
const find = <T extends HTMLElement>(selector: string): T => root.querySelector(selector) as T;
const provider = (): HTMLSelectElement => find(".model-picker select");
const model = (): HTMLInputElement => find(".model-picker [data-part=model-choice] + label input");
const key = (): HTMLInputElement => find(".model-picker input[type=password]");
const form = (): string[] => [provider().value, model().value, key().value];
const heading = (): string => find("h1").textContent ?? "";
const press = async (name: string): Promise<void> => {
  [...root.querySelectorAll("button")].find(({ textContent }) => textContent === name)?.click();
  await flush();
};
const pickProvider = async (id: string): Promise<void> => {
  provider().value = id;
  provider().dispatchEvent(new Event("change", { bubbles: true }));
  await flush();
};
const typeInto = (box: HTMLInputElement, text: string): void => {
  box.value = text;
  box.dispatchEvent(new Event("input", { bubbles: true }));
};
const fillModelForm = async (): Promise<void> => {
  await pickProvider("anthropic");
  typeInto(model(), "claude-haiku-5-5");
  typeInto(key(), KEY);
};
/** What the tray's "Settings…", the bar's button and its shortcut ask of a window that is open. */
const returnToSettings = async (): Promise<void> => {
  await view.show("models");
  await flush();
};

beforeEach(() => {
  settings = structuredClone(STORED);
  [stored, hasKey, geminiKey, localModel, entries, notesRefused, saves] = [[], false, false, "Fast local model: off", [], null, 0];
  document.body.innerHTML = '<main id="root"></main>';
  root = document.getElementById("root") as HTMLElement;
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout, so it has none
});

const open = async (pane: string): Promise<void> => {
  view = await createSettingsView(root, api, pane, true);
  await flush();
};

describe("what the person typed in Settings", () => {
  it("stays in the model form when they return to Settings, with the cursor where it was", async () => {
    await open("models");
    await fillModelForm();
    key().focus();
    await returnToSettings();
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", KEY]);
    expect(document.activeElement).toBe(key());
  });

  it("stays while another page is open, however that was left", async () => {
    await open("models");
    await fillModelForm();
    await press("History");
    expect(heading()).toBe("History");
    await returnToSettings();
    expect([heading(), ...form()]).toEqual(["Models", "anthropic", "claude-haiku-5-5", KEY]);
    expect(find("nav [aria-current=page]").textContent).toBe("Models");
    await press("Updates");
    await press("Models");
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", KEY]);
  });

  it("shows the box again with another model typed in it, and the suggested one picked over a saved one", async () => {
    const picked = (): string => find<HTMLInputElement>("[data-part=model-choice] input:checked").value;
    const choose = (value: string): void => find(`[data-part=model-choice] input[value=${value}]`).click();
    await open("models");
    choose("another");
    typeInto(model(), "typed/model");
    await press("History");
    await returnToSettings();
    expect([picked(), model().value]).toEqual(["another", "typed/model"]);
    settings.model.model = "saved/model";
    await open("models");
    expect(picked()).toBe("another");
    choose("suggested");
    await press("History");
    await returnToSettings();
    expect([picked(), model().value]).toEqual(["suggested", "qwen/qwen4-35b-a3b"]);
  });

  it("keeps a provider picked before anything was typed", async () => {
    await open("models");
    await pickProvider("anthropic");
    await returnToSettings();
    expect(provider().value).toBe("anthropic");
  });

  it("stores no key and saves nothing before Save, and puts the key in no markup", async () => {
    await open("models");
    await fillModelForm();
    await press("History");
    await returnToSettings();
    expect([stored, saves]).toEqual([[], 0]);
    expect(document.documentElement.outerHTML).not.toContain(KEY);
    await press("Save");
    expect(stored).toEqual([["ANTHROPIC_API_KEY", KEY]]);
    expect(settings.model).toEqual({ provider: "anthropic", model: "claude-haiku-5-5" });
  });

  it("is gone from the form once it was saved, which then shows what is stored", async () => {
    await open("models");
    await fillModelForm();
    await press("Save");
    settings = { ...settings, model: { provider: "openai", model: "from-setup" } };
    view.update(settings);
    await returnToSettings();
    expect(form()).toEqual(["openai", "from-setup", ""]);
  });

  it("stays in the Gemini key field and in a note", async () => {
    await open("models");
    typeInto(find("[data-part=task-model-key] input"), KEY);
    await press("Notes for one app");
    typeInto(find(".pane input[type=text]"), "Mail");
    await returnToSettings();
    expect(find<HTMLInputElement>("[data-part=task-model-key] input").value).toBe(KEY);
    await press("Notes for one app");
    expect(find<HTMLInputElement>(".pane input[type=text]").value).toBe("Mail");
  });

  it("stays when it was typed while the page was being drawn again", async () => {
    geminiKey = true;
    await open("models");
    const { brainStatus } = api;
    let answer: () => void = () => {};
    api.brainStatus = () => new Promise((done) => (answer = () => done(brainStatus())));
    const drawn = view.show("models");
    await flush();
    await fillModelForm();
    key().focus();
    answer();
    api.brainStatus = brainStatus;
    await drawn;
    await flush();
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", KEY]);
    expect(document.activeElement).toBe(key());
    geminiKey = false;
    view.update({ ...settings, taskModel: "gemini-live" });
    await flush();
    const streaming = find<HTMLInputElement>("input[value=gemini-live]");
    expect([streaming.checked, streaming.disabled]).toEqual([true, true]);
  });

  it("stays in sight when Streaming is picked, and when the page is opened again", async () => {
    geminiKey = true;
    await open("models");
    await fillModelForm();
    const section = (): HTMLDetailsElement => find("[data-part=model-form]");
    view.update({ ...settings, taskModel: "gemini-live" });
    expect(section().open).toBe(true);
    await press("History");
    await returnToSettings();
    expect([section().open, ...form()]).toEqual([true, "anthropic", "claude-haiku-5-5", KEY]);
  });

  it("goes when Demo is picked", async () => {
    await open("models");
    await fillModelForm();
    await press("Use Demo");
    expect(form()).toEqual(["openrouter", "qwen/qwen4-35b-a3b", ""]);
  });
});

it("comes back to Models once Demo was saved, whatever page was opened meanwhile", async () => {
  await open("models");
  const { save } = api;
  let write: () => void = () => {};
  api.save = (next) => new Promise((done) => (write = () => done(save(next))));
  await press("Use Demo");
  await press("History");
  write();
  api.save = save;
  await flush();
  await flush();
  expect([heading(), find("nav [aria-current=page]").textContent]).toEqual(["Models", "Models"]);
});

describe("the rest of a page with typed text", () => {
  it("shows a setting that another window changed meanwhile, on the page and away from it", async () => {
    geminiKey = true;
    await open("models");
    await fillModelForm();
    const streaming = (): HTMLInputElement => find("input[value=gemini-live]");
    view.update({ ...settings, taskModel: "gemini-live" });
    expect(streaming().checked).toBe(true);
    await press("History");
    view.update({ ...settings, taskModel: "gemini-live", privateMode: true, model: { provider: "demo", model: "scripted" } });
    await returnToSettings();
    expect([streaming().checked, streaming().disabled]).toEqual([false, true]);
    expect(find<HTMLElement>("[data-part=model-form] > p.ok").hidden).toBe(false); // "Demo is on"
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", KEY]);
  });

  it.each([["the same page", null], ["another page", "History"]])("looks again for keys and the local model on the return from %s", async (_from, left) => {
    await open("models");
    await fillModelForm();
    if (left !== null) await press(left);
    [hasKey, geminiKey, localModel] = [true, true, "Fast local model: on"];
    await returnToSettings();
    expect(find(".model-picker").textContent).toContain("ANTHROPIC_API_KEY is set");
    expect(find<HTMLInputElement>("input[value=gemini-live]").disabled).toBe(false);
    expect([...root.querySelectorAll("[data-part=local-model]")].map((line) => line.textContent)).toEqual(["Fast local model: on"]);
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", KEY]);
  });

  it("reads the notes again, which can then be added", async () => {
    notesRefused = "Your app notes could not be read";
    await open("notes");
    typeInto(find(".pane input[type=text]"), "Mail");
    const add = (): HTMLButtonElement => find(".pane .btn.primary");
    expect(add().disabled).toBe(true);
    notesRefused = null;
    await view.show("notes");
    await flush();
    expect([add().disabled, root.querySelector(".pane [role=alert]")]).toEqual([false, null]);
  });
});

it("draws a page without typed text again, so it shows what is new", async () => {
  await open("history");
  entries = [{ atMs: 0, request: "open the report", mode: "act", outcome: "done", summary: "Opened", steps: 1 }];
  await view.show("history");
  expect(root.textContent).toContain("Opened");
});

it("gives the cursor back to its own box, at its place, when another field is gone", async () => {
  await open("models");
  typeInto(model(), "claude-haiku");
  model().focus();
  model().setSelectionRange(3, 3);
  geminiKey = true;
  await returnToSettings();
  expect(find("[data-part=task-model-key]").hidden).toBe(true);
  expect([document.activeElement === model(), model().selectionStart]).toEqual([true, 3]);
});

describe("a key that is still being stored when its page is left and opened again", () => {
  let store: () => void;
  let storeKey: SettingsApi["storeKey"];
  beforeEach(() => {
    ({ storeKey } = api);
    api.storeKey = (variable, value) => new Promise((done) => (store = () => done(storeKey(variable, value))));
  });
  const leaveAndReturn = async (): Promise<void> => {
    await press("History");
    await returnToSettings();
  };

  it("is gone from the model form once it is stored, and does not come back", async () => {
    await open("models");
    await fillModelForm();
    await press("Save");
    await leaveAndReturn();
    expect(key().value).toBe(KEY);
    store();
    api.storeKey = storeKey;
    await flush();
    await flush();
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", ""]);
    await leaveAndReturn();
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", ""]);
  });

  it("is gone from the Gemini key field once it is stored", async () => {
    await open("models");
    const field = (): HTMLInputElement => find("[data-part=task-model-key] input");
    typeInto(field(), KEY);
    await press("Save key");
    await leaveAndReturn();
    expect(field().value).toBe(KEY);
    geminiKey = true;
    store();
    api.storeKey = storeKey;
    await flush();
    expect([field().value, find("[data-part=task-model-key]").hidden]).toEqual(["", true]);
  });
});

describe("a form without unsaved text of its own", () => {
  const savedInSetup = (): void => {
    settings = { ...settings, model: { provider: "openai", model: "from-setup" } };
    view.update(settings);
  };

  it("shows the model saved elsewhere while a Gemini key is typed above it", async () => {
    await open("models");
    typeInto(find("[data-part=task-model-key] input"), KEY);
    savedInSetup();
    await returnToSettings();
    expect(form()).toEqual(["openai", "from-setup", ""]);
    expect(find<HTMLInputElement>("[data-part=task-model-key] input").value).toBe(KEY);
  });

  it("does not count an address typed for a server that is no longer picked", async () => {
    await open("models");
    await pickProvider("custom");
    typeInto(find(".model-picker input[type=text]"), "http://localhost:8000/v1");
    await pickProvider("openrouter");
    savedInSetup();
    await returnToSettings();
    expect(form()).toEqual(["openai", "from-setup", ""]);
  });

  it("holds no Gemini key once the key was given elsewhere and its field is hidden", async () => {
    await open("models");
    const field = find<HTMLInputElement>("[data-part=task-model-key] input");
    typeInto(field, KEY);
    geminiKey = true;
    view.update(settings);
    await flush();
    expect([find("[data-part=task-model-key]").hidden, field.value]).toEqual([true, ""]);
  });

  it("does not bring back what was saved after its page was left", async () => {
    await open("models");
    await fillModelForm();
    const { save } = api;
    let write: () => void = () => {};
    api.save = (next) => new Promise((done) => (write = () => done(save(next))));
    await press("Save");
    await press("History");
    write();
    api.save = save;
    await flush();
    await returnToSettings();
    expect(form()).toEqual(["anthropic", "claude-haiku-5-5", ""]);
  });
});

it("shows the page asked for last, whichever is read first", async () => {
  await open("updates");
  const { history } = api;
  let answer: () => void = () => {};
  api.history = () => new Promise((done) => (answer = () => done(history())));
  const slow = view.show("history");
  await view.show("models");
  answer();
  api.history = history;
  await slow;
  expect([heading(), find("nav [aria-current=page]").textContent]).toEqual(["Models", "Models"]);
});

it("says why a change was refused once on each page, when a page asked for before the last one is read first", async () => {
  await open("privacy");
  const { save, history, updateStatus } = api;
  let refuse: () => void = () => {};
  const answers: (() => void)[] = [];
  api.save = () => new Promise((_, reject) => (refuse = () => reject(new Error("disk full"))));
  api.history = () => new Promise((done) => answers.push(() => done(history())));
  api.updateStatus = () => new Promise((done) => answers.push(() => done(updateStatus())));
  find<HTMLInputElement>(".pane input[type=checkbox]").click();
  await flush();
  const loads = [view.show("history"), view.show("updates")];
  refuse();
  await flush();
  const said: (string | null)[][] = [];
  for (const answer of answers) {
    answer();
    await flush();
    said.push([heading(), ...[...root.querySelectorAll("[role=alert]")].map(({ textContent }) => textContent)]);
  }
  await Promise.all(loads);
  Object.assign(api, { save, history, updateStatus });
  expect(said).toEqual([["Privacy and safety", "disk full"], ["Updates", "Your last change was not saved: disk full"]]);
});
