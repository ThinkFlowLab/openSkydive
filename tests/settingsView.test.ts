import { beforeEach, describe, expect, it } from "vitest";
import { defaultBindings, type Platform } from "../src/core/shortcuts";
import { PROVIDER_LIST } from "../src/core/providers";
import type { AppNotes, BrainId, BrainStatus, HistoryItem, Install, KeyStatus, LocalModelStatus, Settings, SettingsApi, UpdateStatus } from "../src/settings/api";
import type { VoiceSource } from "../src/ui/voiceChecklist";
import { createSettingsView, type SettingsView } from "../src/settings/settingsView";

new Date(0).toLocaleString(); // The first call loads the locale's data: on a slow Windows runner that is longer than a test may take.
import { FakeVoiceSetup } from "./fakeVoiceSetup";

const DEFAULTS: Settings = {
  model: { provider: "openrouter", model: "qwen/qwen4-35b-a3b" },
  savedModels: [],
  customAddress: null,
  serverAddresses: {},
  qwenWorkspace: null,
  taskModel: "configured",
  appearance: "pill",
  showMascot: true,
  defaultView: "pill",
  mode: "act",
  micOn: true,
  confirmRisky: true,
  confirmAll: false,
  pauseOnInput: true,
  voiceApprovals: true,
  voiceSource: "dictation",
  voiceOn: null,
  voicePictures: {},
  language: "auto",
  backgroundInput: false,
  privateMode: false,
  privateApp: null,
  keepHistory: true,
  mcpEnabled: false,
  shortcuts: {},
  showShortcutHints: true,
  checkUpdates: true, setupSeen: true,
};

/** An app that cannot install an update itself. */
const PLAIN = { canInstall: false, install: { state: "idle" } } as const;

class FakeApi implements SettingsApi {
  settings: Settings = structuredClone(DEFAULTS);
  saved: Settings[] = [];
  rejectWith: string | null = null;
  entries: HistoryItem[] = [];
  keyFound = true;
  async load() {
    return structuredClone(this.settings);
  }
  async save(settings: Settings) {
    if (this.rejectWith !== null) throw new Error(this.rejectWith);
    this.saved.push(settings);
    this.settings = structuredClone(settings);
  }
  async bindings() {
    return { ...defaultBindings("mac"), ...this.settings.shortcuts };
  }
  os: Platform = "mac";
  platform() {
    return this.os;
  }
  async history() {
    return this.entries;
  }
  async clearHistory() {
    this.entries = [];
  }
  voiceSetup = new FakeVoiceSetup();
  voiceKeeper = { on: async (): Promise<void> => {}, pictures: async (): Promise<void> => {} };
  storedKeys: [string, string][] = [];
  async storeKey(variable: string, key: string) {
    this.storedKeys.push([variable, key]);
    this.keyFound = true;
  }
  async keyStatus(provider: string) {
    const variable = PROVIDER_LIST.find((listed) => listed.id === provider)?.keyVariable ?? null;
    const source: KeyStatus["source"] = variable !== null && this.keyFound ? "keychain" : null;
    return { variable, found: variable === null || this.keyFound, source, addressFound: false };
  }
  brains: Record<BrainId, BrainStatus> | Error = {
    "qwen-omni": { available: true, missing: [], capUsd: 3 },
    "gemini-live": { available: true, missing: [], capUsd: 3 },
  };
  async brainStatus() {
    if (this.brains instanceof Error) throw this.brains;
    return structuredClone(this.brains);
  }
  /** As the core answers `voice_in_use`: the pick, or Gemini without one while Streaming uses its key. */
  async voiceInUse(): Promise<VoiceSource> {
    const { voiceSource, taskModel, privateMode } = this.settings;
    return voiceSource ?? (taskModel === "gemini-live" && !privateMode ? "gemini" : "dictation");
  }
  update: UpdateStatus = { current: "0.1.0", available: null, lastCheck: "done", ...PLAIN };
  /** What Check now finds; an Error when it could not be asked for. */
  nextCheck: UpdateStatus | Error = { current: "0.1.0", available: null, lastCheck: "done", ...PLAIN };
  checks = 0;
  async checkForUpdate() {
    this.checks += 1;
    if (this.nextCheck instanceof Error) throw this.nextCheck;
    return this.nextCheck;
  }
  installs: string[] = [];
  cancels = 0;
  refuseInstall: string | null = null;
  moves: (install: Install) => void = () => {};
  async installUpdate(version: string) {
    this.installs.push(version);
    if (this.refuseInstall !== null) throw new Error(this.refuseInstall);
  }
  async cancelInstall() {
    this.cancels += 1;
  }
  onInstall(heard: (install: Install) => void) {
    this.moves = heard;
  }
  opened = 0;
  openFails: string | null = null;
  async updateStatus() {
    return this.update;
  }
  repositoryOpens = 0;
  async openRepository() { this.repositoryOpens++; }
  async openUpdate() {
    if (this.openFails !== null) throw new Error(this.openFails);
    this.opened += 1;
  }
  notes: AppNotes = { neverSend: false, apps: [] };
  refuseNote: string | null = null;
  unreadableNotes: string | null = null;
  async appNotes() {
    if (this.unreadableNotes !== null) throw new Error(this.unreadableNotes);
    return structuredClone(this.notes);
  }
  async addAppNote(app: string, note: string) {
    if (this.refuseNote !== null) throw new Error(this.refuseNote);
    const entry = this.notes.apps.find((a) => a.app === app);
    if (entry === undefined) this.notes.apps.push({ app, notes: [note] });
    else entry.notes.push(note);
    return structuredClone(this.notes);
  }
  async removeAppNote(app: string, index: number) {
    const entry = this.notes.apps.find((a) => a.app === app);
    entry?.notes.splice(index, 1);
    this.notes.apps = this.notes.apps.filter((a) => a.notes.length > 0);
    return structuredClone(this.notes);
  }
  async setNeverSendNotes(on: boolean) {
    if (this.refuseNote !== null) throw new Error(this.refuseNote);
    this.notes.neverSend = on;
    return structuredClone(this.notes);
  }
  apps: string[] = ["Mail", "Notes"];
  appsError: Error | string | null = null;
  async runningApps() {
    if (this.appsError !== null) throw this.appsError;
    return this.apps;
  }
  localModel: LocalModelStatus | Error = { status: "ok", text: "Fast local model: on (locate and watch_and_click).", fix: null };
  setupCalls: boolean[] = [];
  setupRows: LocalModelStatus[] = [{ status: "missing", text: "Microphone blocked", fix: "Open system settings" }];
  async checkSetup(online: boolean): Promise<LocalModelStatus[]> {
    this.setupCalls.push(online);
    return this.setupRows;
  }
  async localModelStatus() {
    if (this.localModel instanceof Error) throw this.localModel;
    return this.localModel;
  }
  /** The login item as the system holds it; an Error when the system cannot be read. */
  loginItem: boolean | Error = false;
  loginItemRefusal: string | null = null;
  /** The system accepts a change without error and keeps the item as it was. */
  loginItemKeeps = false;
  loginItemSets: boolean[] = [];
  loginItemReads = 0;
  async startAtLogin() {
    this.loginItemReads += 1;
    if (this.loginItem instanceof Error) throw this.loginItem;
    return this.loginItem;
  }
  async setStartAtLogin(on: boolean) {
    this.loginItemSets.push(on);
    if (this.loginItemRefusal !== null) throw new Error(this.loginItemRefusal);
    if (!this.loginItemKeeps) this.loginItem = on;
  }
}

let root: HTMLElement;
let api: FakeApi;
let view: SettingsView;

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const openWithVoice = async (pane: string, voice: boolean) => {
  view = await createSettingsView(root, api, pane, voice);
  await flush();
};
const open = (pane: string) => openWithVoice(pane, true);
const text = () => root.textContent ?? "";
const byLabel = <T extends HTMLElement>(label: string): T => {
  const found = [...root.querySelectorAll("label")].find((l) => l.textContent?.trim().startsWith(label));
  const control = found?.querySelector("input, select") ?? null;
  if (control === null) throw new Error(`no control labelled ${label}`);
  return control as T;
};
const button = (name: string): HTMLButtonElement => {
  const found = [...root.querySelectorAll("button")].find((b) => b.textContent?.trim() === name);
  if (found === undefined) throw new Error(`no button ${name}`);
  return found;
};
const change = (input: HTMLInputElement, value: string | boolean) => {
  if (typeof value === "boolean") input.checked = value;
  else input.value = value;
  input.dispatchEvent(new Event("change", { bubbles: true }));
};

beforeEach(() => {
  document.body.innerHTML = '<main id="root"></main>';
  root = document.getElementById("root") as HTMLElement;
  api = new FakeApi();
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout, so it has none
});

describe("navigation", () => {
  it("lists every pane and marks the open one", async () => {
    await open("models");
    const items = [...root.querySelectorAll("nav button")].map((b) => b.textContent);
    expect(items).toEqual(["Models", "Voice", "Appearance", "Shortcuts", "Privacy and safety", "Notes for one app", "History", "Updates"]);
    expect(root.querySelector("nav [aria-current=page]")?.textContent).toBe("Models");
  });

  it("switches pane from the list", async () => {
    await open("models");
    button("History").click();
    await flush();
    expect(root.querySelector("h1")?.textContent).toBe("History");
  });

  it("lists the Background mode shortcut with the other modes", async () => {
    await open("shortcuts");
    expect(text()).toContain("Background mode");
  });

  it("shows a mode whose default key another shortcut took as not set", async () => {
    api.bindings = async () => ({ ...defaultBindings("mac"), history: "Cmd+4", modeGuide: "" });
    await open("shortcuts");
    expect(root.querySelector<HTMLButtonElement>('[data-action="modeGuide"]')?.textContent).toBe("Not set (its key is taken)");
  });

  it("can be told to show a pane", async () => {
    await open("models");
    await view.show("shortcuts");
    expect(root.querySelector("h1")?.textContent).toBe("Shortcuts");
  });

  it("falls back to Models for an unknown pane", async () => {
    await open("nonsense");
    expect(root.querySelector("h1")?.textContent).toBe("Models");
  });
});

describe("setup checks", () => {
  it("only tests connections on explicit request and clears old results", async () => {
    await open("models");
    const online = byLabel<HTMLInputElement>("Include connection tests");
    button("Check setup").click();
    await flush();
    expect(text()).toContain("Microphone blocked");
    expect(text()).toContain("Open system settings");
    online.click();
    button("Check setup").click();
    await flush();
    expect(api.setupCalls).toEqual([false, true]);
    expect(online.checked).toBe(false);
    view.update({ ...api.settings, privateMode: true });
    expect(online.disabled).toBe(true);
    expect(text()).not.toContain("Microphone blocked");
  });

  it("ignores an outstanding reply after switching to Demo", async () => {
    await open("models");
    button("Check setup").click();
    view.update({ ...api.settings, model: { provider: "demo", model: "scripted" } });
    await flush();
    expect(text()).not.toContain("Microphone blocked");
    expect(byLabel<HTMLInputElement>("Include connection tests").disabled).toBe(true);
  });

  it("reports Connection verified even with a Windows microphone warning, and keeps warnings visible independently", async () => {
    api.setupRows = [
      { name: "model", status: "ok", text: "Model: openrouter/qwen/qwen4-35b-a3b", fix: null },
      { name: "model_reply", status: "ok", text: "Model reply: openrouter/qwen/qwen4-35b-a3b answered", fix: null },
      { name: "microphone", status: "warn", text: "Check microphone access in system settings.", fix: null },
    ];
    await open("models");
    byLabel<HTMLInputElement>("Include connection tests").click();
    button("Check setup").click();
    await flush();
    const status = root.querySelector<HTMLElement>("[data-part=connection-status]")!;
    expect(status.dataset["connection"]).toBe("verified");
    expect(status.textContent).toContain("Connection verified");
    expect(text()).toContain("Check microphone access in system settings.");
  });

  it("reports failed on a failed model probe and never counts a missing or skipped model probe as verified", async () => {
    await open("models");
    api.setupRows = [
      { name: "model_reply", status: "missing", text: "Model reply: HTTP 404", fix: "Check model ID" },
      { name: "microphone", status: "ok", text: "Microphone: ready", fix: null },
    ];
    byLabel<HTMLInputElement>("Include connection tests").click();
    button("Check setup").click();
    await flush();
    expect(root.querySelector<HTMLElement>("[data-part=connection-status]")?.dataset["connection"]).toBe("failed");

    // Missing model_reply row must not count as verified.
    api.setupRows = [
      { name: "model", status: "ok", text: "Model: openrouter/qwen/qwen4-35b-a3b", fix: null },
      { name: "microphone", status: "ok", text: "Microphone: ready", fix: null },
    ];
    byLabel<HTMLInputElement>("Include connection tests").click();
    button("Check setup").click();
    await flush();
    expect(root.querySelector<HTMLElement>("[data-part=connection-status]")?.dataset["connection"]).toBe("not_tested");
    expect(text()).not.toContain("Connection verified");

    // Skipped realtime probe ("not tested") must not count as verified.
    api.setupRows = [{ name: "realtime", status: "ok", text: "Task model (gemini-live): Configured. Connection not tested.", fix: null }];
    byLabel<HTMLInputElement>("Include connection tests").click();
    button("Check setup").click();
    await flush();
    expect(root.querySelector<HTMLElement>("[data-part=connection-status]")?.dataset["connection"]).toBe("not_tested");
    expect(text()).not.toContain("Connection verified");
  });
});

describe("the Voice page", () => {
  const list = (): HTMLSelectElement => root.querySelector("select[name=voiceSource]") as HTMLSelectElement;

  it("keeps what was typed while another page is open", async () => {
    await open("voice");
    change(list() as unknown as HTMLInputElement, "qwen");
    await flush();
    (root.querySelector("[aria-label='Workspace ID']") as HTMLInputElement).value = "llm-abc1";
    await view.show("models");
    await view.show("voice");
    await flush();
    expect(list().value).toBe("qwen");
    expect((root.querySelector("[aria-label='Workspace ID']") as HTMLInputElement).value).toBe("llm-abc1");
  });

  it.each([[true, "They are turned into text on this Mac."], [false, "may send your audio to its maker, such as Microsoft on Windows."]])("says where dictation is turned into text, on this computer: %s", async (onDevice, words) => {
    view = await createSettingsView(root, api, "voice", true, undefined, onDevice);
    await flush();
    expect(text()).toContain(words);
  });

  it.each([["mac", true], ["linux", false]] as const)("offers to listen with the bar on %s: %s", async (os, offered) => {
    api.os = os;
    api.voiceSetup.source = "gemini";
    await open("voice");
    expect((root.querySelector("input[name=voiceOn]")?.closest("label") as HTMLElement).hidden).toBe(!offered);
  });

  it("follows settings another window saved, and locks while a voice is on", async () => {
    await open("voice");
    api.voiceSetup.source = "gemini";
    view.update({ ...DEFAULTS, voiceSource: "gemini", voicePictures: { gemini: { task: true, idle: false } } });
    await flush();
    expect(list().value).toBe("gemini");
    expect((root.querySelector("input[name=pictureTask]") as HTMLInputElement).checked).toBe(true);
    view.voiceBusy(true);
    expect((root.querySelector(".voice-page fieldset") as HTMLFieldSetElement).disabled).toBe(true);
  });
});

describe("updates", () => {
  it("opens the repository independently of the update check", async () => {
    await open("updates");
    button("Star on GitHub").click();
    await flush();
    expect(api.repositoryOpens).toBe(1);
    expect(api.checks).toBe(0);
    expect(api.opened).toBe(0);
  });

  it("shows the running version when no newer release was found", async () => {
    await open("updates");
    expect(text()).toContain("openSkydive 0.1.0");
    expect(text()).not.toContain("Update available");
    expect(text()).toContain("Up to date");
    expect(() => button("Download")).toThrow();
  });

  it("says a newer release is available and opens its download", async () => {
    api.update = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" }, lastCheck: "done", ...PLAIN };
    await open("updates");
    expect(text()).toContain("Update available: v0.2.0");
    button("Download").click();
    await flush();
    expect(api.opened).toBe(1);
  });

  it("says when the download could not be opened", async () => {
    api.update = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" }, lastCheck: "done", ...PLAIN };
    api.openFails = "could not open https://github.com/x.dmg";
    await open("updates");
    button("Download").click();
    await flush();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("could not open https://github.com/x.dmg");
  });

  it("does not say up to date before the first check has answered", async () => {
    api.update = { current: "0.1.0", available: null, lastCheck: "notYet", ...PLAIN };
    await open("updates");
    expect(text()).not.toContain("Up to date");
    expect(text()).toContain("Not checked yet");
  });

  it("says why the last check failed, and keeps offering the release found before", async () => {
    api.update = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" }, lastCheck: { failed: "GitHub answered 503" }, ...PLAIN };
    await open("updates");
    expect(text()).toContain("Could not check: GitHub answered 503");
    expect(text()).not.toContain("Up to date");
    expect(button("Download")).toBeTruthy();
  });

  it("checks on a click, once at a time, and shows what it found", async () => {
    api.nextCheck = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" }, lastCheck: "done", ...PLAIN };
    await open("updates");
    button("Check now").click();
    expect(text()).toContain("Checking…");
    expect(text()).not.toContain("Up to date");
    expect(button("Check now").disabled).toBe(true);
    button("Check now").click();
    await flush();
    expect(api.checks).toBe(1);
    expect(text()).toContain("Update available: v0.2.0");
    expect(text()).not.toContain("Checking…");
    expect(button("Check now").disabled).toBe(false);
  });

  it("shows a check that is still running when the pane is opened again, and its answer", async () => {
    let answer: (found: UpdateStatus) => void = () => {};
    api.checkForUpdate = () => {
      api.checks += 1;
      return new Promise((resolve) => (answer = resolve));
    };
    await open("updates");
    button("Check now").click();
    await view.show("history");
    await view.show("updates");
    expect(text()).toContain("Checking…");
    expect(button("Check now").disabled).toBe(true);
    answer({ current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" }, lastCheck: "done", ...PLAIN });
    await flush();
    expect(text()).toContain("Update available: v0.2.0");
    expect(api.checks).toBe(1);
    button("Check now").click();
    expect(api.checks).toBe(2);
  });

  it("says when the check could not be asked for, and can be asked again", async () => {
    api.nextCheck = new Error("the update check is not running");
    await open("updates");
    button("Check now").click();
    await flush();
    expect(text()).toContain("Could not check: the update check is not running");
    expect(button("Check now").disabled).toBe(false);
  });

  const NEWER = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" }, lastCheck: "done" } as const;
  const names = () => [...root.querySelectorAll("[data-part=update] button")].map((b) => b.textContent);
  const openInstallable = async (install: Install = { state: "idle" }) => {
    api.update = { ...NEWER, canInstall: true, install };
    await open("updates");
  };

  it("offers only the download where the app cannot install the release itself", async () => {
    api.update = { ...NEWER, ...PLAIN };
    await open("updates");
    expect(names()).toEqual(["Download", "Check now"]);
  });

  it("installs on a click, shows how far it is, and can be cancelled", async () => {
    await openInstallable();
    expect(names()).toEqual(["Install and restart", "Download", "Check now"]);
    button("Install and restart").click();
    expect(text()).toContain("Downloading…");
    expect(names()).toEqual(["Cancel"]);
    await flush();
    expect(api.installs).toEqual(["v0.2.0"]);
    api.moves({ state: "downloading", percent: 42 });
    expect(text()).toContain("Downloading… 42%");
    button("Cancel").click();
    expect(api.cancels).toBe(1);
    api.moves({ state: "idle" });
    expect(names()).toEqual(["Install and restart", "Download", "Check now"]);
    expect(text()).not.toContain("Downloading");
  });

  it("says what to do before a downloaded update can be installed, and installs on the next click", async () => {
    await openInstallable();
    button("Install and restart").click();
    api.moves({ state: "ready", why: "Finish or stop the running task, then install." });
    expect(text()).toContain("Downloaded. Finish or stop the running task, then install.");
    button("Install and restart").click();
    await flush();
    expect(api.installs).toEqual(["v0.2.0", "v0.2.0"]);
    api.moves({ state: "installing" });
    expect(text()).toContain("Installing. openSkydive closes and opens again.");
    expect(names()).toEqual([]);
  });

  it("says why an install failed and still offers the download", async () => {
    await openInstallable({ state: "failed", why: "the network went away" });
    expect(text()).toContain("Could not install: the network went away");
    expect(names()).toEqual(["Install and restart", "Download", "Check now"]);
  });

  it("says why an install could not begin", async () => {
    api.refuseInstall = "Close the other openSkydive, or the agent that uses it, then install.";
    await openInstallable();
    button("Install and restart").click();
    await flush();
    expect(text()).toContain("Could not install: Close the other openSkydive");
    expect(names()).toContain("Install and restart");
  });

  it("shows an install that runs when the pane is opened again", async () => {
    await openInstallable({ state: "downloading", percent: 7 });
    expect(text()).toContain("Downloading… 7%");
    await view.show("history");
    api.moves({ state: "downloading", percent: 8 });
    api.update = { ...NEWER, canInstall: true, install: { state: "downloading", percent: 9 } };
    await view.show("updates");
    expect(text()).toContain("Downloading… 9%");
    expect(names()).toEqual(["Cancel"]);
  });

  it("checks for updates until switched off", async () => {
    await open("updates");
    const input = byLabel<HTMLInputElement>("Check for updates");
    expect(input.checked).toBe(true);
    change(input, false);
    await flush();
    expect(api.saved.at(-1)?.checkUpdates).toBe(false);
  });
});

describe("models", () => {
  it("says whether the fast local model is on", async () => {
    await open("models");
    expect(root.querySelector("[data-part=local-model]")?.textContent).toBe("Fast local model: on (locate and watch_and_click).");
  });

  it("says why the fast local model is off and where to read how to turn it on", async () => {
    api.localModel = {
      status: "warn",
      text: "Fast local model: off: no local model backend: PyTorch is not installed (torch missing).",
      fix: "To turn on the fast local model, see https://github.com/ThinkFlowLab/openSkydive/blob/main/docs/local-model.md#with-the-installed-app",
    };
    await open("models");
    const line = root.querySelector("[data-part=local-model]");
    expect(line?.querySelector(".warn")?.textContent).toContain("PyTorch is not installed");
    expect(line?.textContent).toContain("#with-the-installed-app");
  });

  it("says when the fast local model could not be checked", async () => {
    api.localModel = new Error("the runtime did not start");
    await open("models");
    expect(root.querySelector("[data-part=local-model]")?.textContent).toBe("Fast local model: not checked (the runtime did not start)");
  });

  it("shows the model in use", async () => {
    await open("models");
    expect(byLabel<HTMLSelectElement>("Provider").value).toBe("openrouter");
    expect(byLabel<HTMLInputElement>("Model").value).toBe("qwen/qwen4-35b-a3b");
    expect(text()).toContain("OPENROUTER_API_KEY is set");
  });

  it("saves another provider's model and key, and keeps the other settings", async () => {
    api.keyFound = false;
    api.settings.keepHistory = false;
    await open("models");
    change(byLabel("Provider"), "deepseek");
    change(byLabel("Model"), "deepseek-chat");
    change(byLabel("API key"), "placeholder");
    button("Save").click();
    await flush();
    expect(api.storedKeys).toEqual([["DEEPSEEK_API_KEY", "placeholder"]]);
    expect(api.saved).toEqual([{ ...DEFAULTS, keepHistory: false, model: { provider: "deepseek", model: "deepseek-chat" } }]);
    expect(text()).toContain("Saved deepseek/deepseek-chat. It applies from the next task.");
    expect(text()).toContain("DEEPSEEK_API_KEY is set");
  });

  it("saves a custom server's address with its model", async () => {
    await open("models");
    change(byLabel("Provider"), "custom");
    change(byLabel("Address"), "http://localhost:8000/v1");
    change(byLabel("Model"), "my-model");
    button("Save").click();
    await flush();
    expect(api.saved).toEqual([{ ...DEFAULTS, model: { provider: "custom", model: "my-model" }, customAddress: "http://localhost:8000/v1" }]);
  });

  it("says why the model was not saved, and keeps the one in use for later changes", async () => {
    await open("models");
    api.rejectWith = "Could not save model";
    change(byLabel("Provider"), "openai");
    change(byLabel("Model"), "some-model");
    button("Save").click();
    await flush();
    expect(text()).toContain("Could not save model");
    expect(text()).not.toContain("Saved openai");
    api.rejectWith = null;
    await view.show("privacy");
    change(byLabel("Keep history"), false);
    await flush();
    expect(api.saved.at(-1)?.model).toEqual(DEFAULTS.model);
  });

  describe("the saved models", () => {
    const OLLAMA = { provider: "ollama", model: "qwen3.5:9b" };
    const CLAUDE = { provider: "anthropic", model: "claude-haiku-5-5" };
    const names = (): (string | null)[] => [...root.querySelectorAll(".saved-model strong")].map((each) => each.textContent);
    const press = async (label: string): Promise<void> => {
      root.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!.click();
      await flush();
    };
    beforeEach(() => void (api.settings = { ...api.settings, savedModels: [DEFAULTS.model, OLLAMA, CLAUDE] }));

    it("shows the one in use first, and switches to another with one click", async () => {
      await open("models");
      expect(names()).toEqual(["OpenRouter · qwen/qwen4-35b-a3b", "Ollama · qwen3.5:9b", "Anthropic · claude-haiku-5-5"]);
      await press("Use Ollama · qwen3.5:9b");
      expect(api.saved.at(-1)).toMatchObject({ model: OLLAMA, taskModel: "configured" });
      expect(names()[0]).toBe("Ollama · qwen3.5:9b");
      expect(byLabel<HTMLSelectElement>("Provider").value).toBe("ollama");
    });

    it("tells two providers' models with one ID apart, and names a provider this version does not know", async () => {
      api.settings.savedModels = [{ provider: "openai", model: DEFAULTS.model.model }, { provider: "gone", model: "m" }];
      await open("models");
      expect(names()).toEqual(["OpenRouter · qwen/qwen4-35b-a3b", "OpenAI · qwen/qwen4-35b-a3b", "gone · m"]);
      expect(text()).toContain("Your other models");
      await press("Remove OpenAI · qwen/qwen4-35b-a3b");
      await press("Remove gone · m");
      expect(names()).toEqual(["OpenRouter · qwen/qwen4-35b-a3b"]);
      expect(text()).not.toContain("Your other models");
    });

    it("unfolds the live models only while one runs the tasks", async () => {
      const live = (): boolean => root.querySelector("[data-part=task-model-gemini-live]")!.closest("details")!.open;
      await open("models");
      for (const part of ["local-model", "setup-check"]) expect(root.querySelector(`[data-part=${part}]`)!.closest("details")!.open).toBe(false);
      expect(live()).toBe(false);
      api.settings.taskModel = "gemini-live";
      await open("models");
      expect(live()).toBe(true);
    });

    it("removes one, and never the one in use", async () => {
      await open("models");
      expect(root.querySelector('button[aria-label^="Remove OpenRouter"]')).toBeNull();
      await press("Remove Ollama · qwen3.5:9b");
      expect(api.saved.at(-1)?.savedModels).toEqual([DEFAULTS.model, CLAUDE]);
      expect(names()).toEqual(["OpenRouter · qwen/qwen4-35b-a3b", "Anthropic · claude-haiku-5-5"]);
    });

    it("says what Streaming does while it runs the tasks, and offers the model that waits", async () => {
      api.settings.taskModel = "gemini-live";
      await open("models");
      expect(names()[0]).toContain("Streaming: Google gets your request, window text and screenshots.");
      expect(names()[1]).toBe("OpenRouter · qwen/qwen4-35b-a3b");
      await press("Use OpenRouter · qwen/qwen4-35b-a3b");
      expect(api.saved.at(-1)?.taskModel).toBe("configured");
      expect(names()[0]).toBe("OpenRouter · qwen/qwen4-35b-a3b");
    });

    it("goes back to a custom model on its own server, and shows which server each one is on", async () => {
      const custom = (model: string, address?: string) => ({ provider: "custom", model, ...(address === undefined ? {} : { address }) });
      api.settings = {
        ...api.settings,
        model: { provider: "custom", model: "model-b" },
        customAddress: "https://server-b/v1",
        savedModels: [custom("model-a", "https://server-a/v1"), custom("model-b", "https://server-a/v1"), custom("model-b", "https://server-b/v1"), custom("model-c")],
      };
      await open("models");
      const servers = (): (string | null)[] => [...root.querySelectorAll(".saved-model .hint")].map((each) => each.textContent);
      expect(servers()).toEqual(["https://server-b/v1", "https://server-a/v1", "https://server-a/v1", "OPENSKYDIVE_API_BASE"]);
      await press("Use Custom server · model-a (https://server-a/v1)");
      expect(api.saved.at(-1)).toMatchObject({ model: { provider: "custom", model: "model-a" }, customAddress: "https://server-a/v1" });
      expect(names()[0]).toBe("Custom server · model-a");
      await press("Use Custom server · model-c (OPENSKYDIVE_API_BASE)");
      expect(api.saved.at(-1)).toMatchObject({ model: { provider: "custom", model: "model-c" }, customAddress: null });
      await press("Remove Custom server · model-b (https://server-a/v1)");
      expect(api.saved.at(-1)?.savedModels).toEqual([custom("model-a", "https://server-a/v1"), custom("model-b", "https://server-b/v1"), custom("model-c")]);
    });

    it("leaves the custom server's address alone for a listed provider", async () => {
      api.settings.customAddress = "https://server-a/v1";
      await open("models");
      await press("Use Ollama · qwen3.5:9b");
      expect(api.saved.at(-1)).toMatchObject({ model: OLLAMA, customAddress: "https://server-a/v1" });
      expect(names()).toEqual(["Ollama · qwen3.5:9b", "OpenRouter · qwen/qwen4-35b-a3b", "Anthropic · claude-haiku-5-5"]);
    });

    it("leaves a live model that waits in Private mode as it was", async () => {
      api.settings = { ...api.settings, taskModel: "gemini-live", privateMode: true };
      await open("models");
      await press("Use Ollama · qwen3.5:9b");
      expect(api.saved.at(-1)).toMatchObject({ model: OLLAMA, taskModel: "gemini-live" });
    });

    it("goes from Demo to the picked model, also where Streaming was on before Demo", async () => {
      api.settings = { ...api.settings, taskModel: "gemini-live", model: { provider: "demo", model: "scripted" } };
      await open("models");
      await press("Use Ollama · qwen3.5:9b");
      expect(api.saved.at(-1)).toMatchObject({ model: OLLAMA, taskModel: "configured" });
    });

    it("says why a switch was refused, and keeps the model", async () => {
      await open("models");
      api.rejectWith = "The disk is full";
      await press("Use Ollama · qwen3.5:9b");
      expect(text()).toContain("The disk is full");
      expect(names()[0]).toBe("OpenRouter · qwen/qwen4-35b-a3b");
    });

    it("shows Demo", async () => {
      api.settings = { ...api.settings, savedModels: [], model: { provider: "demo", model: "scripted" } };
      await open("models");
      expect(names()).toEqual(["Demo"]);
    });
  });

  it("clears Saved once the person changes a field again", async () => {
    await open("models");
    button("Save").click();
    await flush();
    expect(text()).toContain("Saved openrouter/");
    byLabel("Model").dispatchEvent(new Event("input", { bubbles: true }));
    expect(text()).not.toContain("Saved openrouter/");
  });

  it("offers Demo and says no model runs and nothing is clicked", async () => {
    api.keyFound = false;
    await open("models");
    expect(text()).toContain("Demo");
    expect(text()).toContain("No model runs");
    expect(text()).toContain("nothing is clicked");
    button("Use Demo").click();
    await flush();
    expect(api.saved.at(-1)?.model).toEqual({ provider: "demo", model: "scripted" });
    expect(text()).toContain("Demo is on. Save a model to turn it off.");
    expect(button("Use Demo").disabled).toBe(true);
  });

  it("never says Demo is on while another model is saved, whichever button is pressed first", async () => {
    let answer: () => void = () => {};
    const check = api.keyStatus.bind(api);
    api.keyStatus = async (provider) => (await new Promise<void>((resolve) => (answer = resolve)), check(provider));
    await open("models");
    button("Save").click();
    button("Use Demo").click();
    await flush();
    answer();
    await flush();
    expect(api.saved.map((settings) => settings.model)).toEqual([DEFAULTS.model]);
    expect(root.querySelector("p[hidden]")?.textContent).toContain("Demo is on");

    let finish: () => void = () => {};
    const store = api.save.bind(api);
    api.save = async (settings) => (await new Promise<void>((resolve) => (finish = resolve)), store(settings));
    button("Use Demo").click();
    button("Save").click();
    finish();
    await flush();
    answer();
    finish();
    await flush();
    expect(api.saved.at(-1)?.model.provider).toBe("demo");
    expect(api.saved).toHaveLength(2);
  });

  it("still says why it refused a model after another setting on the page was saved", async () => {
    api.keyFound = false;
    await open("models");
    button("Save").click();
    await flush();
    change(root.querySelector("[data-part=task-model-qwen-omni] input") as HTMLInputElement, true);
    await flush();
    button("Save").click();
    await flush();
    expect(text()).toContain("Paste your OpenRouter key.");
  });

  it("does not say Demo is on when a save from before the page was reopened finishes last", async () => {
    let answer: () => void = () => {};
    const check = api.keyStatus.bind(api);
    api.keyStatus = async (provider) => (await new Promise<void>((resolve) => (answer = resolve)), check(provider));
    await open("models");
    button("Save").click();
    const answerFirst = answer;
    await view.show("models");
    button("Use Demo").click();
    await flush();
    answerFirst();
    await flush();
    expect(api.saved.map((settings) => settings.model.provider)).toEqual(["demo", "openrouter"]);
    expect(root.querySelector("p[hidden]")?.textContent).toContain("Demo is on");
  });

  it("can choose Demo after a failed try", async () => {
    await open("models");
    api.rejectWith = "The disk is full";
    button("Use Demo").click();
    await flush();
    expect(text()).toContain("The disk is full");
    api.rejectWith = null;
    button("Use Demo").click();
    await flush();
    expect(api.saved.at(-1)?.model.provider).toBe("demo");
  });

  it("keeps the model another window saved when a switch is changed here", async () => {
    await open("privacy");
    const model = { provider: "openai", model: "some-model" };
    view.update({ ...api.settings, model });
    change(byLabel("Keep history"), false);
    await flush();
    expect(api.saved.at(-1)).toEqual({ ...DEFAULTS, model, keepHistory: false });
  });

  it("clears an old failure once a model is saved", async () => {
    await open("models");
    api.rejectWith = "The disk is full";
    button("Use Demo").click();
    await flush();
    api.rejectWith = null;
    button("Save").click();
    await flush();
    expect(text()).toContain("Saved openrouter/");
    expect(text()).not.toContain("The disk is full");
  });

  it("stops saying Demo is on when another window saves a model", async () => {
    api.settings.model = { provider: "demo", model: "scripted" };
    await open("models");
    view.update({ ...api.settings, model: DEFAULTS.model });
    expect(root.querySelector("p[hidden]")?.textContent).toContain("Demo is on");
    expect(button("Use Demo").disabled).toBe(false);
  });

  it("turns Demo off when a model is saved", async () => {
    api.settings.model = { provider: "demo", model: "scripted" };
    await open("models");
    button("Save").click();
    await flush();
    expect(api.saved.at(-1)?.model).toEqual(DEFAULTS.model);
    expect(root.querySelector("p[hidden]")?.textContent).toContain("Demo is on");
    expect(button("Use Demo").disabled).toBe(false);
  });
});

describe("how tasks run", () => {
  const row = (value: string): HTMLElement => root.querySelector(`[data-part=task-model-${value}]`) as HTMLElement;
  const radio = (value: string): HTMLInputElement => row(value).querySelector("input[type=radio]") as HTMLInputElement;
  const hint = (value: string): string => row(value).querySelector(".hint")?.textContent ?? "";
  const key = (): HTMLInputElement => row("gemini-live").querySelector("input[type=password]") as HTMLInputElement;
  const note = (): string => root.querySelector("[data-part=task-model-note]")?.textContent ?? "";
  const picked = (): string[] =>
    [...root.querySelectorAll<HTMLInputElement>("input[name=taskModel]")].filter((r) => r.checked).map((r) => r.value);
  const pick = async (value: string): Promise<void> => {
    change(radio(value), true);
    await flush();
  };
  const without = (id: BrainId, missing: string[]): void => {
    api.brains = { ...(api.brains as Record<BrainId, BrainStatus>), [id]: { available: false, missing, capUsd: 3 } };
  };

  it("starts on the cloud model, below the model form, and says what Streaming sends and may spend", async () => {
    await open("models");
    expect(picked()).toEqual(["configured"]);
    expect(row("configured").textContent).toContain("Cloud model");
    expect(hint("configured")).toContain("More reliable.");
    expect(row("gemini-live").textContent).toContain("Experimental");
    expect(hint("gemini-live")).toContain("It may get steps wrong.");
    expect(hint("gemini-live")).toContain("Google gets your request, window text and screenshots.");
    expect(hint("gemini-live")).toContain("$3.00");
    const form = root.querySelector(".model-picker") as HTMLElement;
    expect(row("gemini-live").compareDocumentPosition(form) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });

  it("switches between all three, one at a time, and saves each pick", async () => {
    await open("models");
    for (const value of ["gemini-live", "configured", "qwen-omni", "gemini-live", "qwen-omni", "configured"]) {
      await pick(value);
      expect(api.saved.at(-1)?.taskModel).toBe(value);
      expect(picked()).toEqual([value]);
      expect(root.querySelector("[data-part=task-model-saved]")?.textContent).toContain("It applies from the next task.");
    }
    expect(api.saved).toHaveLength(6);
  });

  it("shows the saved pick when the page opens again, with Qwen Omni unfolded only when it is in use", async () => {
    const folded = (): boolean => !(row("qwen-omni").closest("details") as HTMLDetailsElement).open;
    api.settings = { ...api.settings, taskModel: "gemini-live" };
    await open("models");
    expect(picked()).toEqual(["gemini-live"]);
    expect(folded()).toBe(true);
    api.settings = { ...api.settings, taskModel: "qwen-omni" };
    await open("models");
    expect(picked()).toEqual(["qwen-omni"]);
    expect(folded()).toBe(false);
  });

  it("asks for a Gemini key right there, and can be picked once it is saved", async () => {
    without("gemini-live", ["GEMINI_API_KEY"]);
    await open("models");
    expect(radio("gemini-live").disabled).toBe(true);
    expect(hint("gemini-live")).toContain("Needs a Gemini API key");
    expect(key().closest<HTMLElement>("[data-part=task-model-key]")?.hidden).toBe(false);
    key().value = "  fake-gemini-key ";
    api.storeKey = async (variable, value) => {
      api.storedKeys.push([variable, value]);
      api.brains = { ...(api.brains as Record<BrainId, BrainStatus>), "gemini-live": { available: true, missing: [], capUsd: 3 } };
    };
    button("Save key").click();
    await flush();
    expect(api.storedKeys).toEqual([["GEMINI_API_KEY", "fake-gemini-key"]]);
    expect(key().value).toBe("");
    expect(key().closest<HTMLElement>("[data-part=task-model-key]")?.hidden).toBe(true);
    // The key alone switches nothing: the person still picks, and the cloud model stays as it was.
    expect(picked()).toEqual(["configured"]);
    expect(api.saved).toEqual([]);
    await pick("gemini-live");
    expect(api.saved.at(-1)).toEqual({ ...DEFAULTS, taskModel: "gemini-live" });
  });

  it("refuses an empty key, and says when the keychain does", async () => {
    without("gemini-live", ["GEMINI_API_KEY"]);
    await open("models");
    button("Save key").click();
    await flush();
    expect(text()).toContain("Paste your Gemini key.");
    api.storeKey = async () => {
      throw new Error("locked");
    };
    key().value = "fake-gemini-key";
    button("Save key").click();
    await flush();
    expect(text()).toContain("Could not confirm that GEMINI_API_KEY was saved.");
    expect(text()).not.toContain("Paste your Gemini key.");
    expect(radio("gemini-live").disabled).toBe(true);
  });

  it("stores a key once, however often Save key is clicked, and can be used again after a failure", async () => {
    without("gemini-live", ["GEMINI_API_KEY"]);
    await open("models");
    let fail: () => void = () => {};
    let asked = 0;
    api.storeKey = () => new Promise((_resolve, reject) => ((asked += 1), (fail = () => reject(new Error("locked")))));
    key().value = "fake-gemini-key";
    button("Save key").click();
    button("Save key").click();
    expect(asked).toBe(1);
    fail();
    await flush();
    button("Save key").click();
    expect(asked).toBe(2);
  });

  it("saves a Qwen task workspace and key without picking a voice or a task model", async () => {
    without("qwen-omni", ["DASHSCOPE_API_KEY", "DASHSCOPE_REGION", "DASHSCOPE_WORKSPACE_ID"]);
    await open("models");
    const qwen = row("qwen-omni");
    const secret = qwen.querySelector<HTMLInputElement>("input[type=password]")!;
    expect(secret).not.toBeNull();
    secret.value = "  placeholder  ";
    qwen.querySelector("select")!.value = "cn-beijing";
    qwen.querySelector<HTMLInputElement>("input[type=text]")!.value = "  ws-example  ";
    api.storeKey = async (name, value) => {
      api.storedKeys.push([name, value]);
      api.brains = { ...(api.brains as Record<BrainId, BrainStatus>), "qwen-omni": { available: true, missing: [], capUsd: 3 } };
    };
    button("Save Qwen setup").click();
    await flush();
    expect(api.voiceSetup.saved).toEqual({ region: "cn-beijing", id: "ws-example" });
    expect(api.storedKeys).toEqual([["DASHSCOPE_API_KEY", "placeholder"]]);
    expect(secret.value).toBe("");
    expect(api.voiceSetup.picks).toBe(0);
    expect(api.saved).toEqual([]);
    expect(picked()).toEqual(["configured"]);
    expect(radio("qwen-omni").disabled).toBe(false);
  });

  it("uses an existing key and keeps the selected voice when editing a workspace", async () => {
    api.voiceSetup.source = "openai";
    api.settings = { ...api.settings, qwenWorkspace: { region: "ap-southeast-1", id: "ws-test" } };
    await open("models");
    button("Change Qwen setup").click();
    expect(row("qwen-omni").querySelector("select")!.value).toBe("ap-southeast-1");
    view.voiceBusy(true);
    button("Save Qwen setup").click();
    await flush();
    expect(api.voiceSetup.saved).toBeNull();
    view.voiceBusy(false);
    button("Save Qwen setup").click();
    await flush();
    expect(api.voiceSetup.saved).toEqual(api.settings.qwenWorkspace);
    expect(api.storedKeys).toEqual([]);
    expect(api.voiceSetup.source).toBe("openai");
  });

  it("keeps an invalid workspace editable without writing a key and clears it in Private mode", async () => {
    without("qwen-omni", ["DASHSCOPE_API_KEY"]);
    await open("models");
    const qwen = row("qwen-omni");
    const secret = qwen.querySelector<HTMLInputElement>("input[type=password]")!;
    secret.value = "placeholder";
    qwen.querySelector("select")!.value = "cn-beijing";
    api.voiceSetup.refuseWorkspace = "Invalid workspace";
    button("Save Qwen setup").click();
    await flush();
    expect(qwen.textContent).toContain("Invalid workspace");
    expect(api.storedKeys).toEqual([]);
    expect(secret.value).toBe("placeholder");
    view.update({ ...api.settings, privateMode: true });
    expect(qwen.querySelector("input[type=password]")).toBeNull();
  });

  it("reports a partial save without echoing a keychain error and lets the person retry", async () => {
    without("qwen-omni", ["DASHSCOPE_API_KEY"]);
    api.settings = { ...api.settings, qwenWorkspace: { region: "cn-beijing", id: "ws-test" } };
    await open("models");
    const qwen = row("qwen-omni");
    const secret = qwen.querySelector<HTMLInputElement>("input[type=password]")!;
    secret.value = "placeholder";
    api.storeKey = async () => { throw new Error("sensitive detail"); };
    button("Save Qwen setup").click();
    await flush();
    expect(qwen.textContent).toContain("Workspace saved");
    expect(qwen.textContent).not.toContain("sensitive detail");
    expect(secret.value).toBe("placeholder");
    expect(button("Save Qwen setup").matches(":disabled")).toBe(false);
    expect(api.voiceSetup.picks).toBe(0);
  });

  it("can add just the key when both workspace variables are already set", async () => {
    without("qwen-omni", ["DASHSCOPE_API_KEY"]);
    await open("models");
    const qwen = row("qwen-omni");
    qwen.querySelector<HTMLInputElement>("input[type=password]")!.value = "placeholder";
    button("Save Qwen setup").click();
    await flush();
    expect(api.storedKeys).toEqual([["DASHSCOPE_API_KEY", "placeholder"]]);
    expect(api.voiceSetup.saved).toBeNull();
    expect(api.voiceSetup.picks).toBe(0);
  });

  it("says what Qwen Omni sends and may spend, or the one variable it misses", async () => {
    await open("models");
    expect(hint("qwen-omni")).toContain("Alibaba Cloud Model Studio gets your request, window text and screenshots");
    expect(hint("qwen-omni")).toContain("$3.00");
    without("qwen-omni", ["DASHSCOPE_REGION"]);
    await open("models");
    expect(row("qwen-omni").querySelector("details")?.textContent).toContain("Missing DASHSCOPE_REGION.");
  });

  it("names the DashScope variables that Qwen Omni misses", async () => {
    without("qwen-omni", ["DASHSCOPE_REGION", "DASHSCOPE_WORKSPACE_ID"]);
    await open("models");
    expect(radio("qwen-omni").disabled).toBe(true);
    expect(radio("gemini-live").disabled).toBe(false);
    expect(row("qwen-omni").querySelector("details")?.textContent).toContain("Missing DASHSCOPE_REGION, DASHSCOPE_WORKSPACE_ID.");
  });

  it.each(["gemini-live", "qwen-omni"] as const)("runs the cloud model in Private mode, even after %s was picked", async (brain) => {
    api.settings = { ...api.settings, privateMode: true, taskModel: brain };
    without("gemini-live", ["GEMINI_API_KEY"]);
    await open("models");
    expect(picked()).toEqual(["configured"]);
    expect(radio("gemini-live").disabled && radio("qwen-omni").disabled).toBe(true);
    expect(hint(brain)).toContain("Off in Private mode");
    expect(hint(brain)).toContain("comes back when you turn Private mode off");
    expect(key().closest<HTMLElement>("[data-part=task-model-key]")?.hidden).toBe(true);
  });

  it("goes back to the mode in effect when the core refuses the pick", async () => {
    api.rejectWith = "Streaming is off in Private mode.";
    await open("models");
    await pick("gemini-live");
    expect(root.querySelector(".pane-body [role=alert]:not(:empty)")?.textContent).toBe("Streaming is off in Private mode.");
    expect(picked()).toEqual(["configured"]);
    expect(text()).not.toContain("It applies from the next task.");
  });

  it("offers neither when the check fails, and says so", async () => {
    api.brains = new Error("no answer");
    await open("models");
    expect(radio("gemini-live").disabled && radio("qwen-omni").disabled).toBe(true);
    expect(text()).toContain("Streaming and Qwen Omni: not checked (no answer)");
    expect(key().closest<HTMLElement>("[data-part=task-model-key]")?.hidden).toBe(true);
  });

  it("says how to talk to Streaming with the voice that is set up", async () => {
    await open("models");
    expect(note()).toBe("");
    for (const [voiceSource, said] of [
      ["gemini", "Gemini listens when you open the bar"],
      [null, "Gemini listens when you open the bar"],
      ["dictation", "pick Gemini under Voice"],
      ["openai", "Your voice goes to OpenAI and your tasks to Google"],
    ] as const) {
      api.settings = { ...api.settings, taskModel: "gemini-live", voiceSource };
      await open("models");
      expect(note()).toContain(said);
    }
  });

  const inUse = (): string => root.querySelector("[data-part=in-use]")?.textContent ?? "";
  const savedModel = (): string => root.querySelector("[data-part=model-saved]")?.textContent ?? "";
  const saveLocal = async (): Promise<void> => {
    change(byLabel("Provider"), "ollama");
    change(byLabel("Model"), "qwen3.5:9b");
    button("Save").click();
    await flush();
  };

  it.each([
    ["gemini-live", "Your tasks are set to run on Streaming: Google gets your request, window text and screenshots."],
    ["qwen-omni", "Your tasks are set to run on Qwen Omni: Alibaba Cloud Model Studio gets your request, window text and screenshots."],
  ] as const)("says that %s still runs the tasks after a local model is saved, until that model is picked", async (brain, runs) => {
    api.settings = { ...api.settings, taskModel: brain };
    await open("models");
    await saveLocal();
    expect(api.saved.at(-1)?.taskModel).toBe(brain);
    expect(inUse()).toContain(runs);
    expect(savedModel()).toBe(`Saved ollama/qwen3.5:9b. It is not in use yet. ${runs} To use the saved model, pick “Your model” under Live models.`);
    await pick("configured");
    expect(inUse()).toContain("Your tasks are set to run on ollama/qwen3.5:9b.");
    expect(savedModel()).toBe("Saved ollama/qwen3.5:9b. It applies from the next task.");
    await pick(brain);
    expect(savedModel()).toContain("It is not in use yet.");
  });

  it("says that a saved local model runs the tasks in Private mode, whatever was picked before", async () => {
    api.settings = { ...api.settings, taskModel: "gemini-live", privateMode: true, voiceSource: "gemini" };
    await open("models");
    await saveLocal();
    expect(inUse()).toBe("Your tasks are set to run on ollama/qwen3.5:9b. Cloud voice is off in Private mode.");
    expect(savedModel()).toBe("Saved ollama/qwen3.5:9b. It applies from the next task.");
  });

  it("drops what it said about a saved model once another window saved a different one", async () => {
    await open("models");
    await saveLocal();
    view.update({ ...api.settings, model: DEFAULTS.model });
    expect(savedModel()).toBe("");
  });

  it("names the voice that is set, with and without a pick", async () => {
    for (const [taskModel, voiceSource, said] of [
      ["configured", "dictation", "Your voice is set to dictation."],
      ["configured", "openai", "Your voice is set to GPT Realtime."],
      ["configured", null, "Your voice is set to dictation."],
      ["gemini-live", null, "Your voice is set to Gemini."],
    ] as const) {
      api.settings = { ...api.settings, taskModel, voiceSource };
      await open("models");
      expect(inUse()).toContain(said);
    }
  });

  it("names no voice where there is no dictation, or while the voice cannot be read", async () => {
    await openWithVoice("models", false);
    expect(inUse()).toBe("Your tasks are set to run on openrouter/qwen/qwen4-35b-a3b.");
    api.voiceInUse = async () => Promise.reject(new Error("no answer"));
    await open("models");
    expect(inUse()).toBe("Your tasks are set to run on openrouter/qwen/qwen4-35b-a3b.");
  });

  it.each([
    [true, " Your voice is set to dictation."],
    [false, ""],
  ])("names no cloud voice on Linux, where none runs (dictation there: %s)", async (dictates, said) => {
    api.os = "linux";
    api.settings = { ...api.settings, voiceSource: null };
    api.voiceInUse = async () => "gemini"; // the core goes by the key alone
    await openWithVoice("models", dictates);
    expect(inUse()).toBe(`Your tasks are set to run on openrouter/qwen/qwen4-35b-a3b.${said}`);
  });

  it("does not show a voice read before a change", async () => {
    await open("models");
    let answer: (source: VoiceSource) => void = () => {};
    api.voiceInUse = () => new Promise((done) => (answer = done));
    view.update({ ...api.settings, voiceSource: "openai" });
    await flush();
    const late = answer;
    api.voiceInUse = async () => "dictation";
    view.update({ ...api.settings, voiceSource: "dictation" });
    await flush();
    late("openai");
    await flush();
    expect(inUse()).toContain("Your voice is set to dictation.");
  });

  it("says nothing of a model or voice in use while Demo is on", async () => {
    api.settings.model = { provider: "demo", model: "scripted" };
    await open("models");
    expect(inUse()).toBe("");
  });

  it("is not offered on Linux, whose package cannot connect to it, and asks for no key there", async () => {
    api.os = "linux";
    without("gemini-live", ["GEMINI_API_KEY"]);
    await open("models");
    expect(radio("gemini-live").disabled).toBe(true);
    expect(hint("gemini-live")).toBe("Not available on Linux yet.");
    expect(key().closest<HTMLElement>("[data-part=task-model-key]")?.hidden).toBe(true);
  });

  it("can be picked once its key is saved in the model form or by another window", async () => {
    const found = api.brains;
    without("gemini-live", ["GEMINI_API_KEY"]);
    const missing = api.brains;
    await open("models");
    const provider = byLabel<HTMLSelectElement>("Provider");
    provider.value = "google";
    provider.dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
    byLabel<HTMLInputElement>("Model").value = "some-gemini";
    byLabel<HTMLInputElement>("API key").value = "fake-gemini-key";
    api.brains = found;
    button("Save").click();
    await flush();
    expect(radio("gemini-live").disabled).toBe(false);
    api.brains = missing;
    await open("models");
    expect(radio("gemini-live").disabled).toBe(true);
    api.brains = found;
    view.update({ ...api.settings, voiceSource: "gemini" });
    await flush();
    expect(radio("gemini-live").disabled).toBe(false);
  });

  it("follows what another window saves", async () => {
    const view = await createSettingsView(root, api, "models", true);
    view.update({ ...api.settings, taskModel: "gemini-live" });
    expect(picked()).toEqual(["gemini-live"]);
    view.update({ ...api.settings, taskModel: "gemini-live", privateMode: true });
    expect(picked()).toEqual(["configured"]);
  });

  it("calls a model that may run on this computer yours, also after the form saves another provider", async () => {
    api.settings = { ...api.settings, model: { provider: "ollama", model: "qwen3-vl" } };
    await open("models");
    expect(row("configured").textContent).toContain("Your model");
    expect(row("configured").textContent).not.toContain("Cloud model");
    view.update({ ...api.settings, model: DEFAULTS.model });
    expect(row("configured").textContent).toContain("Cloud model");
  });

  const modelForm = (): HTMLDetailsElement => root.querySelector("[data-part=model-form]") as HTMLDetailsElement;
  const formTitle = (): string => modelForm().querySelector("summary")?.textContent ?? "";

  it.each([["gemini-live", "Streaming"], ["qwen-omni", "Qwen Omni"]] as const)("folds the model form away while %s runs the tasks, and says why", async (brain, name) => {
    await open("models");
    expect([modelForm().open, formTitle()]).toEqual([true, "Add a model or change a key"]);
    await pick(brain);
    expect([modelForm().open, formTitle()]).toEqual([false, `Add a model or change a key (not used while ${name} is on)`]);
    expect(modelForm().contains(byLabel("Provider"))).toBe(true);
    expect(radio("configured").disabled).toBe(false);
    await pick("configured");
    expect([modelForm().open, formTitle()]).toEqual([true, "Add a model or change a key"]);
  });

  it("opens the page with the form folded away when Streaming was picked before", async () => {
    api.settings = { ...api.settings, taskModel: "gemini-live" };
    await open("models");
    expect(modelForm().open).toBe(false);
  });

  it.each([
    ["in Private mode", { privateMode: true }],
    ["in Demo", { model: { provider: "demo", model: "scripted" } }],
  ])("keeps the form open %s, where Streaming does not run", async (_where, now) => {
    api.settings = { ...api.settings, taskModel: "gemini-live", ...now };
    await open("models");
    expect([modelForm().open, formTitle()]).toEqual([true, "Add a model or change a key"]);
  });

  it("leaves the form as the person put it when another setting changes or the model is saved", async () => {
    api.settings = { ...api.settings, taskModel: "gemini-live" };
    await open("models");
    modelForm().open = true;
    view.update({ ...api.settings, showMascot: false });
    await flush();
    expect(modelForm().open).toBe(true);
    await saveLocal();
    expect([modelForm().open, formTitle()]).toEqual([true, "Add a model or change a key (not used while Streaming is on)"]);
  });

  it.each([["as suggested", null], ["typed", "claude-haiku-5-5"]])("keeps the form open, with the cursor on Save, when saving a model %s turns Demo off", async (_how, typed) => {
    api.settings = { ...api.settings, taskModel: "gemini-live", model: { provider: "demo", model: "scripted" } };
    await open("models");
    if (typed !== null) change(byLabel("Model"), typed);
    button("Save").click();
    await flush();
    expect([modelForm().open, formTitle()]).toEqual([true, "Add a model or change a key (not used while Streaming is on)"]);
    expect(document.activeElement).toBe(button("Save"));
  });

  it.each(["Save", "Use Demo"])("keeps in sight why %s was refused when Streaming is picked before the answer", async (name) => {
    await open("models");
    const save = api.save.bind(api);
    let refuse: () => void = () => {};
    api.save = () => new Promise((_done, reject) => (refuse = () => reject(new Error("The disk is full"))));
    button(name).click();
    await flush();
    change(radio("gemini-live"), true);
    api.save = save;
    refuse();
    await flush();
    expect(picked()).toEqual(["gemini-live"]);
    expect(modelForm().textContent).toContain("The disk is full");
    expect(modelForm().open).toBe(true);
  });

  it("shows what a save did outside the form, which folds away once Streaming is picked", async () => {
    await open("models");
    await saveLocal();
    await pick("gemini-live");
    expect(modelForm().open).toBe(false);
    expect(savedModel()).toContain("It is not in use yet.");
    expect(modelForm().querySelector("[data-part=model-saved]")).toBeNull();
  });

  it("says that Demo plays its script in any mode", async () => {
    api.settings = { ...api.settings, model: { provider: "demo", model: "demo" }, taskModel: "gemini-live" };
    await open("models");
    expect(note()).toBe("Demo is on, so a scripted task plays in any mode.");
  });
});

describe("appearance", () => {
  it("opens the bar at the top of the screen, with the mascot beside it", async () => {
    await open("appearance");
    expect(byLabel<HTMLInputElement>("Show mascot").checked).toBe(true);
    expect(byLabel<HTMLInputElement>("Top of screen").checked).toBe(true);
    expect(byLabel<HTMLInputElement>("Under the menu bar icon").checked).toBe(false);
  });

  it("turns the mascot off and leaves the bar where it is", async () => {
    await open("appearance");
    change(byLabel("Show mascot"), false);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ showMascot: false, appearance: "pill" });
  });

  it("moves the bar and leaves the mascot on", async () => {
    await open("appearance");
    change(byLabel("Under the menu bar icon"), true);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ showMascot: true, appearance: "popover" });
  });

  it("says on Linux that the bar opens at the top either way", async () => {
    api.os = "linux";
    await open("appearance");
    expect(text()).toContain("On Linux the bar opens at the top of the screen either way.");
  });

  it("shows the current step unless you choose all steps, and says when that applies", async () => {
    await open("appearance");
    expect(byLabel<HTMLInputElement>("Current step").checked).toBe(true);
    expect(text()).toContain("Applies to the next task you send.");
    change(byLabel("All steps"), true);
    await flush();
    expect(api.saved.at(-1)?.defaultView).toBe("panel");
  });

  it("leaves My language on Automatic until you pick one, and saves a pick at once", async () => {
    await open("appearance");
    const select = byLabel<HTMLSelectElement>("My language");
    expect(select.value).toBe("auto");
    expect([...select.options].map((option) => option.textContent)).toEqual([
      "Automatic", "English", "中文（简体）", "日本語", "한국어", "Español", "Français", "Deutsch",
    ]);
    select.value = "zh-CN";
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(api.saved.at(-1)?.language).toBe("zh-CN");
  });

  it("shows the language still in effect when the core refuses the change", async () => {
    await open("appearance");
    api.rejectWith = "Could not save";
    const select = byLabel<HTMLSelectElement>("My language");
    select.value = "en";
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(select.value).toBe("auto");
    expect(text()).toContain("Could not save");
  });

  it("turns the mic on when the bar opens unless switched off", async () => {
    await open("appearance");
    const box = byLabel<HTMLInputElement>("Microphone on when the bar opens");
    expect(box.checked).toBe(true);
    expect(box.disabled).toBe(false);
    expect(text()).toContain("Turning it off also ends Cloud voice. You can always type instead.");
    change(box, false);
    await flush();
    expect(api.saved.at(-1)?.micOn).toBe(false);
  });

  it("greys out the mic switch, shown off, and says why when voice is not available", async () => {
    await openWithVoice("appearance", false);
    const box = byLabel<HTMLInputElement>("Microphone on when the bar opens");
    expect(box.disabled).toBe(true);
    expect(box.checked).toBe(false);
    expect(text()).toContain("Voice is not available here.");
    expect(text()).not.toContain("You can always type instead.");
    expect(api.saved).toEqual([]);
  });
});

describe("start at login", () => {
  const LABEL = "Start at login";
  const box = () => byLabel<HTMLInputElement>(LABEL);

  it("is off when the system has no login item", async () => {
    await open("appearance");
    expect(box().checked).toBe(false);
    expect(box().disabled).toBe(false);
    expect(text()).toContain("Opens openSkydive when you sign in. The microphone stays off and no task starts.");
  });

  it("is on when the system has the login item", async () => {
    api.loginItem = true;
    await open("appearance");
    expect(box().checked).toBe(true);
  });

  it("adds the login item when switched on and shows what the system then says", async () => {
    await open("appearance");
    expect(api.loginItemReads).toBe(1);
    change(box(), true);
    await flush();
    expect(api.loginItemSets).toEqual([true]);
    expect(api.loginItemReads).toBe(2);
    expect(box().checked).toBe(true);
    expect(root.querySelector("[role=alert]")).toBeNull();
  });

  it("says so when the system accepts switching on but keeps the item off", async () => {
    api.loginItemKeeps = true;
    await open("appearance");
    change(box(), true);
    await flush();
    expect(api.loginItemSets).toEqual([true]);
    expect(box().checked).toBe(false);
    expect(root.querySelector("[role=alert]")?.textContent).toBe("The system did not change Start at login. It is still off.");
  });

  it("says so when the system accepts switching off but keeps the item on", async () => {
    api.loginItem = true;
    api.loginItemKeeps = true;
    await open("appearance");
    change(box(), false);
    await flush();
    expect(api.loginItemSets).toEqual([false]);
    expect(box().checked).toBe(true);
    expect(root.querySelector("[role=alert]")?.textContent).toBe("The system did not change Start at login. It is still on.");
  });

  it("ignores a second click until the system has answered the first", async () => {
    await open("appearance");
    // A click, not the change helper: a disabled checkbox ignores a click but not a dispatched event.
    box().click();
    box().click();
    await flush();
    expect(api.loginItemSets).toEqual([true]);
    expect(box().checked).toBe(true);
    expect(box().disabled).toBe(false);
    expect(root.querySelector("[role=alert]")).toBeNull();
  });

  it("clears an earlier refusal once a change works", async () => {
    api.loginItemRefusal = "Access is denied. (os error 5)";
    await open("appearance");
    change(box(), true);
    await flush();
    expect(root.querySelector("[role=alert]")).not.toBeNull();
    api.loginItemRefusal = null;
    change(box(), true);
    await flush();
    expect(box().checked).toBe(true);
    expect(root.querySelector("[role=alert]")).toBeNull();
  });

  it("removes the login item when switched off", async () => {
    api.loginItem = true;
    await open("appearance");
    change(box(), false);
    await flush();
    expect(api.loginItemSets).toEqual([false]);
    expect(box().checked).toBe(false);
  });

  it("shows the system's refusal and what the system still says", async () => {
    api.loginItemRefusal = "Access is denied. (os error 5)";
    await open("appearance");
    change(box(), true);
    await flush();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("Access is denied. (os error 5)");
    expect(box().checked).toBe(false);
  });

  it("is greyed out with the reason when the system cannot be read, and the rest of the pane is there", async () => {
    api.loginItem = new Error("The system cannot find the path specified. (os error 3)");
    await open("appearance");
    expect(box().disabled).toBe(true);
    expect(box().checked).toBe(false);
    expect(text()).toContain("The system cannot find the path specified. (os error 3)");
    expect(byLabel<HTMLInputElement>("Top of screen").checked).toBe(true);
    expect(byLabel<HTMLInputElement>("Microphone on when the bar opens").checked).toBe(true);
  });

  it("shows off once the item is switched off outside the app and the pane is shown again", async () => {
    api.loginItem = true;
    await open("appearance");
    expect(box().checked).toBe(true);
    api.loginItem = false;
    await view.show("appearance");
    expect(box().checked).toBe(false);
  });

  it("saves no settings", async () => {
    await open("appearance");
    change(box(), true);
    await flush();
    change(box(), false);
    await flush();
    expect(api.loginItemSets).toEqual([true, false]);
    expect(api.saved).toEqual([]);
  });
});

describe("shortcuts", () => {
  const recorder = (action: string): HTMLButtonElement => {
    const found = root.querySelector<HTMLButtonElement>(`button[data-action=${action}]`);
    if (found === null) throw new Error(`no recorder for ${action}`);
    return found;
  };
  const press = (target: HTMLElement, code: string, mods: { meta?: boolean; ctrl?: boolean } = {}) =>
    target.dispatchEvent(new KeyboardEvent("keydown", { code, metaKey: mods.meta === true, ctrlKey: mods.ctrl === true, bubbles: true }));
  const record = async (action: string, code: string, mods: { meta?: boolean; ctrl?: boolean } = {}) => {
    recorder(action).click();
    press(recorder(action), code, mods);
    await flush();
  };

  it("lists each action with its keys as this system writes them", async () => {
    await open("shortcuts");
    expect(recorder("toggle").textContent).toBe("⌥Space");
    expect(recorder("pause").textContent).toBe("⌘P");
    expect(recorder("mic").closest(".shortcut-row")?.textContent).not.toContain("Voice is not available here.");
  });

  it("separates the keys that work anywhere from the ones that work in the panel", async () => {
    await open("shortcuts");
    const headings = [...root.querySelectorAll("h3")].map((h) => h.textContent);
    expect(headings).toEqual(["Anywhere", "In the panel"]);
  });

  it("says Esc twice stops, and that it cannot be changed", async () => {
    await open("shortcuts");
    expect(text()).toContain("Stop: Esc Esc");
  });

  it("records the next keys pressed and saves them", async () => {
    await open("shortcuts");
    recorder("pause").click();
    expect(recorder("pause").textContent).toBe("Press keys…");
    press(recorder("pause"), "KeyK", { meta: true });
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({ pause: "Cmd+K" });
    expect(recorder("pause").textContent).toBe("⌘K");
  });

  const typed = async (action: string, code: string, key: string, mods: KeyboardEventInit): Promise<string | undefined> => {
    recorder(action).click();
    recorder(action).dispatchEvent(new KeyboardEvent("keydown", { code, key, bubbles: true, ...mods }));
    await flush();
    return api.saved.at(-1)?.shortcuts[action];
  };

  it("records and shows the letter on the key where a US keyboard has another one there", async () => {
    api.os = "windows";
    await open("shortcuts");
    expect(await typed("pause", "KeyQ", "a", { ctrlKey: true })).toBe("Ctrl+letter:A");
    expect(recorder("pause").textContent).toBe("Ctrl+A");
  });

  it("refuses a letter that is taken, whatever its place", async () => {
    await open("shortcuts");
    expect(await typed("mic", "KeyR", "p", { metaKey: true })).toBeUndefined();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("⌘P is used by Pause or resume and Microphone");
  });

  it.each([["allow", "Allow a confirmation"], ["skip", "Skip a confirmation"], ["rerun", "Run again"]])(
    "refuses a key on which %s was set by its place in an earlier version",
    async (action, label) => {
      api.os = "windows";
      api.settings.shortcuts = { [action]: "Ctrl+Q" };
      await open("shortcuts");
      expect(await typed("pause", "KeyQ", "a", { ctrlKey: true })).toBeUndefined();
      expect(root.querySelector("[role=alert]")?.textContent).toBe(`Ctrl+A is used by ${label}`);
      expect(await typed(action, "KeyQ", "a", { ctrlKey: true })).toBe("Ctrl+letter:A");
    },
  );

  it("refuses the key that opens the panel, which a Mac registers by its place", async () => {
    api.settings.shortcuts = { toggle: "Shift+Cmd+Q" };
    await open("shortcuts");
    expect(await typed("pause", "KeyQ", "A", { metaKey: true, shiftKey: true })).toBeUndefined();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("⇧⌘A is used by Open or close");
  });

  it.each([
    ["Russian K", "KeyK", "л", { metaKey: true }, "Cmd+K"],
    ["Option and K", "KeyK", "˚", { metaKey: true, altKey: true }, "Alt+Cmd+K"],
    ["Option and Q on AZERTY", "KeyQ", "a", { metaKey: true, altKey: true }, "Alt+Cmd+Q"],
    ["the number pad's minus", "NumpadSubtract", "-", { metaKey: true }, "Cmd+NumpadSubtract"],
    ["a number key that types another character", "Digit6", "-", { metaKey: true }, "Cmd+6"],
  ])("records %s by its place", async (_, code, key, mods, stored) => {
    await open("shortcuts");
    expect(await typed("pause", code, key, mods)).toBe(stored);
  });

  it.each([["mac", "Shift+Cmd+Q"], ["windows", "Shift+Cmd+A"], ["linux", "Shift+Cmd+A"]] as const)(
    "records the open key as the system on %s registers it: by place on a Mac, by letter elsewhere",
    async (os, stored) => {
      api.os = os;
      await open("shortcuts");
      expect(await typed("toggle", "KeyQ", "A", { metaKey: true, shiftKey: true })).toBe(stored);
    },
  );

  /** A key goes to what has the focus. As in WebKit on a Mac, a click in jsdom gives a button none. */
  const typeKey = (code: string, mods: { meta?: boolean; ctrl?: boolean; shift?: boolean } = {}): boolean =>
    (document.activeElement as HTMLElement).dispatchEvent(
      new KeyboardEvent("keydown", { code, metaKey: mods.meta === true, ctrlKey: mods.ctrl === true, shiftKey: mods.shift === true, bubbles: true, cancelable: true }),
    );

  it("hears the keys typed after a click, and Esc", async () => {
    await open("shortcuts");
    recorder("pause").click();
    typeKey("Escape");
    expect(recorder("pause").textContent).toBe("⌘P");
    recorder("pause").click();
    typeKey("KeyK", { meta: true });
    await flush();
    expect(api.saved.map(({ shortcuts }) => shortcuts)).toEqual([{ pause: "Cmd+K" }]);
  });

  it("stops recording when another shortcut is clicked, which then gets the keys", async () => {
    await open("shortcuts");
    recorder("pause").click();
    recorder("mic").click();
    expect([recorder("pause").textContent, recorder("mic").textContent]).toEqual(["⌘P", "Press keys…"]);
    typeKey("KeyK", { meta: true });
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({ mic: "Cmd+K" });
  });

  it("changes nothing when it is left without a key, and does not listen when it is reached again", async () => {
    await open("shortcuts");
    recorder("pause").click();
    recorder("pause").blur();
    expect(recorder("pause").textContent).toBe("⌘P");
    recorder("pause").focus();
    typeKey("KeyK", { meta: true });
    await flush();
    expect(api.saved).toEqual([]);
  });

  // WebKit sends no click when the pressed button's text is replaced between the mouse going down, which takes the focus, and up.
  it("does not touch its text when it loses the focus while it waits for nothing", async () => {
    await open("shortcuts");
    const shown = recorder("pause").firstChild;
    recorder("pause").focus();
    recorder("pause").blur();
    expect(recorder("pause").firstChild).toBe(shown);
    recorder("pause").click();
    typeKey("Escape");
    const restored = recorder("pause").firstChild;
    recorder("pause").blur();
    expect(recorder("pause").firstChild).toBe(restored);
  });

  it.each([false, true])("leaves on Tab and records nothing (Shift: %s)", async (shift) => {
    await open("shortcuts");
    recorder("pause").click();
    expect(typeKey("Tab", { shift })).toBe(true); // not prevented, so the browser moves the focus on
    await flush();
    expect([api.saved, recorder("pause").textContent]).toEqual([[], "⌘P"]);
  });

  it("still records Tab with Ctrl", async () => {
    await open("shortcuts");
    recorder("pause").click();
    expect(typeKey("Tab", { ctrl: true })).toBe(false);
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({ pause: "Ctrl+Tab" });
  });

  it("waits while only a modifier is down", async () => {
    await open("shortcuts");
    await record("pause", "MetaLeft", { meta: true });
    expect(api.saved).toEqual([]);
    expect(recorder("pause").textContent).toBe("Press keys…");
  });

  it("cancels on Esc and keeps the keys it had", async () => {
    await open("shortcuts");
    await record("pause", "Escape");
    expect(api.saved).toEqual([]);
    expect(recorder("pause").textContent).toBe("⌘P");
  });

  it("shows why a change was refused", async () => {
    await open("shortcuts");
    await record("mic", "KeyP", { meta: true });
    expect(root.querySelector("[role=alert]")?.textContent).toBe("⌘P is used by Pause or resume and Microphone");
    expect(api.saved).toEqual([]);
    expect(recorder("mic").textContent).toBe("⌘D");
  });

  it("refuses an open shortcut without a modifier, which would take that key from every app", async () => {
    await open("shortcuts");
    await record("toggle", "KeyK");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("The open shortcut needs Ctrl, ⌥, ⇧ or ⌘ with the key.");
    expect(api.saved).toEqual([]);
  });

  it("ignores keys pressed before the shortcut is clicked", async () => {
    await open("shortcuts");
    press(recorder("pause"), "KeyK", { meta: true });
    await flush();
    expect(api.saved).toEqual([]);
  });

  it("stops recording once a shortcut is cancelled", async () => {
    await open("shortcuts");
    await record("pause", "Escape");
    press(recorder("pause"), "KeyK", { meta: true });
    await flush();
    expect(api.saved).toEqual([]);
  });

  it("lets a panel shortcut be a single key, since it works only in the panel", async () => {
    await open("shortcuts");
    await record("pause", "KeyK");
    expect(api.saved.at(-1)?.shortcuts).toEqual({ pause: "K" });
  });

  it("puts a changed shortcut back to its default", async () => {
    api.settings.shortcuts = { pause: "Cmd+K" };
    await open("shortcuts");
    button("Reset").click();
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({});
    expect(recorder("pause").textContent).toBe("⌘P");
  });

  it("offers Reset only for a changed shortcut", async () => {
    await open("shortcuts");
    expect([...root.querySelectorAll("button")].some((b) => b.textContent === "Reset")).toBe(false);
  });

  it("keeps the Microphone shortcut usable and says why voice is missing when voice is not available", async () => {
    await openWithVoice("shortcuts", false);
    expect(recorder("mic").disabled).toBe(false);
    expect(recorder("mic").closest(".shortcut-row")?.textContent).toContain("Voice is not available here.");
    expect(recorder("pause").closest(".shortcut-row")?.textContent).not.toContain("Voice is not available here.");
  });

  it("puts a changed Microphone shortcut back to its default when voice is not available", async () => {
    api.settings.shortcuts = { mic: "Cmd+K" };
    await openWithVoice("shortcuts", false);
    expect(recorder("mic").textContent).toBe("⌘K");
    button("Reset").click();
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({});
    expect(recorder("mic").textContent).toBe("⌘D");
  });

  it("frees the Microphone key for another shortcut once the mic is moved when voice is not available", async () => {
    await openWithVoice("shortcuts", false);
    await record("pause", "KeyD", { meta: true });
    expect(root.querySelector("[role=alert]")?.textContent).toBe("⌘D is used by Pause or resume and Microphone");
    expect(api.saved).toEqual([]);
    await record("mic", "KeyJ", { meta: true });
    await record("pause", "KeyD", { meta: true });
    expect(root.querySelector("[role=alert]")).toBeNull();
    expect(api.saved.at(-1)?.shortcuts).toEqual({ mic: "Cmd+J", pause: "Cmd+D" });
  });

  it("shows shortcuts on the overlay's buttons until switched off", async () => {
    await open("shortcuts");
    const box = byLabel<HTMLInputElement>("Show shortcuts on buttons");
    expect(box.checked).toBe(true);
    change(box, false);
    await flush();
    expect(api.saved.at(-1)?.showShortcutHints).toBe(false);
  });
});

describe("privacy and safety", () => {
  it("asks before risky steps by default", async () => {
    await open("privacy");
    expect(byLabel<HTMLInputElement>("Ask before sending, deleting or paying").checked).toBe(true);
  });

  it("asks before every step only when chosen", async () => {
    await open("privacy");
    const every = byLabel<HTMLInputElement>("Ask before every click or keystroke");
    expect(every.checked).toBe(false);
    change(every, true);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ confirmAll: true });
  });

  it("pauses for your own mouse and keyboard unless turned off", async () => {
    await open("privacy");
    const pause = byLabel<HTMLInputElement>("Pause when I use the mouse or keyboard");
    expect(pause.closest("label")?.textContent).toContain("Act mode only");
    expect(pause.checked).toBe(true);
    change(pause, false);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ pauseOnInput: false });
  });

  it("has no background switch: Background is a mode in the overlay", async () => {
    await open("privacy");
    expect(() => byLabel("Work in the background")).toThrow();
    expect(root.textContent).not.toContain("Work in the background");
  });

  it("explains voice confirmation, mishearing and speaker limitations before opt-out", async () => {
    await open("privacy");
    const voice = byLabel<HTMLInputElement>("Approve confirmations by voice");
    expect(voice.checked).toBe(true);
    expect(root.textContent).toContain("“Okay” and “好的” leave the question open");
    expect(root.textContent).toContain("Voice can mishear you and cannot identify speakers");
    change(voice, false);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ voiceApprovals: false });
  });

  it("lets Windows users opt into background input independently of pausing for their own input", async () => {
    api.os = "windows";
    await open("privacy");
    const box = byLabel<HTMLInputElement>("Send input directly to controls (Windows)");
    expect(box.checked).toBe(false);
    change(box, true);
    await flush();
    expect(api.saved.at(-1)).toEqual({ ...DEFAULTS, backgroundInput: true });
    await view.show("privacy");
    expect(byLabel<HTMLInputElement>("Send input directly to controls (Windows)").checked).toBe(true);
  });

  it.each(["mac", "linux"] as const)("hides background input on %s", async (platform) => {
    api.os = platform;
    await open("privacy");
    expect(text()).not.toContain("Send input directly to controls (Windows)");
  });

  it("says that spotting risky steps is best effort", async () => {
    await open("privacy");
    expect(root.textContent).toContain("best effort");
  });

  it("saves each switch at once", async () => {
    await open("privacy");
    change(byLabel("Private mode"), true);
    await flush();
    change(byLabel("Let other agents use openSkydive (MCP)"), true);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ privateMode: true, mcpEnabled: true });
  });
});

describe("private mode", () => {
  const shared = () => byLabel<HTMLSelectElement>("Shared app");
  const options = () => [...shared().options].map((option) => option.value);

  it("says what it shares and that it keeps History off", async () => {
    await open("privacy");
    expect(text()).toContain("only the app you pick");
    expect(text()).toContain("Turning this on, or picking another app, ends a task that runs.");
    expect(text()).toContain("Nothing is written to History");
  });

  it("asks for the shared app only while it is on", async () => {
    await open("privacy");
    expect(() => shared()).toThrow();
    change(byLabel("Private mode"), true);
    await flush();
    await flush();
    expect(options()).toEqual(["", "Mail", "Notes"]);
  });

  it("saves the app picked from the running apps", async () => {
    api.settings.privateMode = true;
    await open("privacy");
    const select = shared();
    select.value = "Notes";
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ privateMode: true, privateApp: "Notes" });
  });

  it("keeps an app picked earlier on the list when it is not running now", async () => {
    api.settings = { ...api.settings, privateMode: true, privateApp: "Numbers" };
    await open("privacy");
    expect(options()).toEqual(["", "Numbers", "Mail", "Notes"]);
    expect(shared().value).toBe("Numbers");
  });

  it("says when the running apps cannot be listed", async () => {
    api.settings.privateMode = true;
    api.appsError = new Error("Couldn't list the running apps.");
    await open("privacy");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("Couldn't list the running apps.");
  });

  it("shows a failure that is only text as it is", async () => {
    api.settings.privateMode = true;
    api.appsError = "The helper is not set up";
    await open("privacy");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("The helper is not set up");
  });

  it("forgets the shared app when the empty choice is picked", async () => {
    api.settings = { ...api.settings, privateMode: true, privateApp: "Mail" };
    await open("privacy");
    const select = shared();
    select.value = "";
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ privateMode: true, privateApp: null });
  });

  it("stays as it was when turning it on cannot be saved", async () => {
    await open("privacy");
    api.rejectWith = "disk full";
    change(byLabel("Private mode"), true);
    await flush();
    await flush();
    expect(() => shared()).toThrow();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("disk full");
  });
});

describe("history", () => {
  it("says when there is nothing yet", async () => {
    await open("history");
    expect(text()).toContain("No tasks yet");
  });

  it("shows a spoken request as a sentence", async () => {
    api.entries = [{ atMs: 1, request: "GO TO MY CALENDAR", mode: "act", outcome: "done", summary: "Done", steps: 1 }];
    await open("history");
    expect(root.querySelector("[data-part=history] .request")?.textContent).toBe("Go to my calendar");
  });

  it("lists what was asked and how it ended", async () => {
    api.entries = [
      { atMs: 1, request: "Export this report", mode: "act", outcome: "done", summary: "Saved it", steps: 4 },
    ];
    await open("history");
    const row = root.querySelector("[data-part=history] li")?.textContent ?? "";
    expect(row).toContain("Export this report");
    expect(row).toContain("Saved it");
  });

  it("shows the step count and how long each task took, and old entries without a duration still list", async () => {
    api.entries = [
      { atMs: 2, request: "Export this report", mode: "act", outcome: "done", summary: "Saved it", steps: 4, durationMs: 12_000 },
      { atMs: 1, request: "An older task", mode: "act", outcome: "done", summary: "Done", steps: 1 },
    ];
    await open("history");
    const metas = [...root.querySelectorAll("[data-part=history] .meta")].map((node) => node.textContent);
    expect(metas).toEqual(["4 steps · 12s", "1 step"]);
  });

  it("clears the list", async () => {
    api.entries = [{ atMs: 1, request: "x", mode: "act", outcome: "done", summary: "", steps: 0 }];
    await open("history");
    button("Clear history").click();
    await flush();
    expect(text()).toContain("No tasks yet");
  });
});


describe("notes for one app", () => {
  const notesList = () => root.querySelector("[data-part=app-notes]")?.textContent ?? "";
  const addNote = async (app: string, note: string) => {
    change(byLabel("App"), app);
    change(byLabel("Note"), note);
    button("Add note").click();
    await flush();
  };

  it("says when there are no notes yet", async () => {
    await open("notes");
    expect(notesList()).toContain("No notes yet.");
  });

  it("lists each app with its notes", async () => {
    api.notes.apps = [{ app: "Mail", notes: ["Sign emails with 'Best, Sam'"] }];
    await open("notes");
    expect(notesList()).toContain("Mail");
    expect(notesList()).toContain("Sign emails with 'Best, Sam'");
  });

  it("adds a note for an app and clears the note field", async () => {
    await open("notes");
    await addNote("Mail", "Sign emails with 'Best, Sam'");
    expect(api.notes.apps).toEqual([{ app: "Mail", notes: ["Sign emails with 'Best, Sam'"] }]);
    expect(notesList()).toContain("Sign emails with 'Best, Sam'");
    expect(byLabel<HTMLInputElement>("Note").value).toBe("");
  });

  it("shows why a note was refused and keeps what was typed", async () => {
    api.refuseNote = "Mail has 5 notes, the most one app can have. Remove one to add another.";
    await open("notes");
    await addNote("Mail", "One more");
    expect(root.querySelector("[role=alert]")?.textContent).toBe(api.refuseNote);
    expect(byLabel<HTMLInputElement>("Note").value).toBe("One more");
  });

  it("removes a note", async () => {
    api.notes.apps = [{ app: "Mail", notes: ["Be brief", "Sign emails"] }];
    await open("notes");
    root.querySelector<HTMLButtonElement>("[data-part=app-notes] button")?.click();
    await flush();
    expect(api.notes.apps).toEqual([{ app: "Mail", notes: ["Sign emails"] }]);
    expect(notesList()).not.toContain("Be brief");
  });

  it("sends notes unless switched off", async () => {
    await open("notes");
    const never = byLabel<HTMLInputElement>("Never send notes");
    expect(never.checked).toBe(false);
    change(never, true);
    await flush();
    expect(api.notes.neverSend).toBe(true);
  });

  it("shows why the notes cannot be read", async () => {
    api.unreadableNotes = "Your app notes could not be read: expected value at line 1 column 3";
    await open("notes");
    expect(root.querySelector("h1")?.textContent).toBe("Notes for one app");
    expect(root.querySelector("[role=alert]")?.textContent).toBe(api.unreadableNotes);
    expect(byLabel<HTMLInputElement>("Never send notes").disabled).toBe(true);
    expect(button("Add note").disabled).toBe(true);
  });

  it("puts the switch back when turning it on was refused", async () => {
    await open("notes");
    api.refuseNote = "Your app notes could not be saved: disk full";
    const never = byLabel<HTMLInputElement>("Never send notes");
    change(never, true);
    await flush();
    expect(never.checked).toBe(false);
    expect(root.querySelector("[role=alert]")?.textContent).toBe(api.refuseNote);
  });

  it("says notes go to the model provider only with requests for that app", async () => {
    await open("notes");
    expect(text()).toContain("only with a request for that app");
  });
});

describe("a change that is refused or still being saved", () => {
  const beside = (control: HTMLElement): string | null => {
    const next = control.closest(".field-row, section, form")?.nextElementSibling;
    return next?.getAttribute("role") === "alert" ? next.textContent : null;
  };
  const shownIn = <T extends string>(name: string): T | undefined =>
    root.querySelector<HTMLInputElement>(`input[name=${name}]:checked`)?.value as T | undefined;
  /** Saves wait here, in order, until the test answers each one: an error text refuses it. */
  const holdSaves = (): ((refusal?: string) => Promise<void>) => {
    const save = api.save.bind(api);
    const waiting: ((refusal?: string) => void)[] = [];
    api.save = (next) =>
      new Promise((resolve, reject) => {
        const sent = structuredClone(next);
        waiting.push((refusal) => (refusal === undefined ? resolve(save(sent)) : reject(new Error(refusal))));
      });
    return async (refusal) => {
      waiting.shift()?.(refusal);
      await flush();
    };
  };

  it.each([
    ["privacy", "Ask before every click", "confirmAll"],
    ["privacy", "Private mode", "privateMode"],
    ["privacy", "Keep history", "keepHistory"],
    ["privacy", "Approve confirmations by voice", "voiceApprovals"],
    ["appearance", "Show mascot", "showMascot"],
    ["updates", "Check for updates", "checkUpdates"],
  ] as const)("in %s puts “%s” back and says why under it", async (pane, label, key) => {
    await open(pane);
    api.rejectWith = "No space left on device (os error 28)";
    const input = byLabel<HTMLInputElement>(label);
    change(input, !DEFAULTS[key]);
    await flush();
    expect(input.checked).toBe(DEFAULTS[key]);
    expect(beside(input)).toBe("No space left on device (os error 28)");
    api.rejectWith = null;
    change(input, !DEFAULTS[key]);
    await flush();
    expect(input.checked).toBe(!DEFAULTS[key]);
    expect(api.settings[key]).toBe(!DEFAULTS[key]);
    expect(root.querySelector("[role=alert]")).toBeNull();
  });

  it.each([["appearance", "popover"], ["defaultView", "panel"]] as const)("puts the %s choice back and says why under it", async (name, picked) => {
    await open("appearance");
    api.rejectWith = "disk full";
    const input = root.querySelector<HTMLInputElement>(`input[name=${name}][value=${picked}]`) as HTMLInputElement;
    change(input, true);
    await flush();
    expect(shownIn(name)).toBe(DEFAULTS[name]);
    expect(beside(input)).toBe("disk full");
  });

  it("puts the shared app and the language back and says why under them", async () => {
    api.settings = { ...api.settings, privateMode: true, privateApp: "Mail" };
    await open("privacy");
    api.rejectWith = "disk full";
    const app = byLabel<HTMLSelectElement>("Shared app");
    change(app as unknown as HTMLInputElement, "Notes");
    await flush();
    expect([app.value, beside(app)]).toEqual(["Mail", "disk full"]);
    await view.show("appearance");
    const language = byLabel<HTMLSelectElement>("My language");
    change(language as unknown as HTMLInputElement, "ja");
    await flush();
    expect([language.value, beside(language)]).toEqual(["auto", "disk full"]);
  });

  it("says under Start at login why the system refused it", async () => {
    api.loginItemRefusal = "Access is denied. (os error 5)";
    await open("appearance");
    change(byLabel("Start at login"), true);
    await flush();
    expect(root.querySelector("[data-part=start-at-login]")?.nextElementSibling?.textContent).toBe("Access is denied. (os error 5)");
  });

  it("brings the reason into view", async () => {
    const seen: (string | null)[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      seen.push(this.textContent);
    };
    await open("privacy");
    api.rejectWith = "disk full";
    change(byLabel("Private mode"), true);
    await flush();
    expect(seen).toEqual(["disk full"]);
  });

  it("keeps both of two changes made before the first is saved, and never shows either as undone", async () => {
    await open("privacy");
    const answer = holdSaves();
    const [every, history] = [byLabel<HTMLInputElement>("Ask before every click"), byLabel<HTMLInputElement>("Keep history")];
    change(every, true);
    change(history, false);
    await flush();
    await answer();
    expect([every.checked, history.checked]).toEqual([true, false]);
    await answer();
    expect(api.settings).toEqual({ ...DEFAULTS, confirmAll: true, keepHistory: false });
    expect([every.checked, history.checked]).toEqual([true, false]);
  });

  it("puts only the refused one of two changes back, and its reason stays", async () => {
    await open("privacy");
    const answer = holdSaves();
    const [every, history] = [byLabel<HTMLInputElement>("Ask before every click"), byLabel<HTMLInputElement>("Keep history")];
    change(every, true);
    change(history, false);
    await flush();
    await answer("disk full");
    await answer();
    expect(api.settings).toEqual({ ...DEFAULTS, keepHistory: false });
    expect([every.checked, history.checked]).toEqual([false, false]);
    expect(beside(every)).toBe("disk full");
  });

  it("ends on the last click when a switch is clicked twice", async () => {
    await open("privacy");
    const answer = holdSaves();
    const every = byLabel<HTMLInputElement>("Ask before every click");
    change(every, true);
    change(every, false);
    await flush();
    await answer();
    await answer();
    expect([every.checked, api.settings.confirmAll]).toEqual([false, false]);
  });

  it("keeps two shortcuts recorded before the first is saved", async () => {
    await open("shortcuts");
    const answer = holdSaves();
    press("pause", "KeyJ");
    press("mic", "KeyL");
    await flush();
    await answer();
    await answer();
    expect(api.settings.shortcuts).toEqual({ pause: "Cmd+J", mic: "Cmd+L" });
  });

  it("says on the page now open that a change made on another one was refused", async () => {
    await open("privacy");
    const answer = holdSaves();
    change(byLabel("Private mode"), true);
    await view.show("updates");
    await answer("disk full");
    expect(root.querySelector("h1")?.textContent).toBe("Updates");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("Your last change was not saved: disk full");
  });

  it("puts a switch back while the page picked after it is still loading", async () => {
    await open("privacy");
    const answer = holdSaves();
    const on = byLabel<HTMLInputElement>("Private mode");
    change(on, true);
    api.brainStatus = () => new Promise(() => {});
    void view.show("models");
    await flush();
    await answer("disk full");
    expect([on.isConnected, on.checked, beside(on)]).toEqual([true, false, "disk full"]);
  });

  it("stops asking for the running apps once its page is gone", async () => {
    await open("privacy");
    await view.show("updates");
    let asked = 0;
    api.runningApps = async () => ((asked += 1), []);
    view.update({ ...api.settings, privateMode: true });
    expect(asked).toBe(0);
  });

  const press = (action: string, code: string, modifiers: KeyboardEventInit = { metaKey: true }): HTMLElement => {
    const recorder = root.querySelector<HTMLElement>(`[data-action="${action}"]`) as HTMLElement;
    recorder.click();
    recorder.dispatchEvent(new KeyboardEvent("keydown", { code, key: code.slice(-1).toLowerCase(), bubbles: true, cancelable: true, ...modifiers }));
    return recorder;
  };
  const alerts = (): (string | null)[] =>
    [...root.querySelectorAll("[role=alert]")].map((said) => said.textContent).filter((said) => said !== "");

  it.each([
    ["another action's keys", "KeyP", { metaKey: true }, "⌘P is used by Open or close and Pause or resume"],
    ["no modifier", "KeyK", {}, "The open shortcut needs Ctrl, ⌥, ⇧ or ⌘ with the key."],
  ])("says under a shortcut why it was refused: %s", async (_why, code, modifiers, reason) => {
    await open("shortcuts");
    const recorder = press("toggle", code, modifiers);
    expect(beside(recorder)).toBe(reason);
    press("toggle", "KeyJ");
    await flush();
    expect(alerts()).toEqual([]);
  });

  it.each([
    ["the model", () => holdSaves(), "disk full", "disk full"],
    ["its key", () => {
      let refuse: (error: Error) => void = () => {};
      api.storeKey = () => new Promise((_, reject) => (refuse = reject));
      return async (reason: string) => (refuse(new Error(reason)), await flush());
    }, "locked", "Could not confirm that OPENROUTER_API_KEY was saved. Check your system keychain and try again."],
  ] as const)("says on the page now open that %s from the model form was refused", async (_what, hold, refusal, reason) => {
    await open("models");
    const answer = hold();
    root.querySelector<HTMLInputElement>("form.model-picker input[type=password]")!.value = "a key";
    button("Save").click();
    await flush();
    await view.show("updates");
    await answer(refusal);
    expect(alerts()).toEqual([`Your last change was not saved: ${reason}`]);
  });

  it("says a refused model once, in its form, while the form is on the page", async () => {
    await open("models");
    api.rejectWith = "disk full";
    button("Save").click();
    await flush();
    expect(alerts()).toEqual(["disk full"]);
  });

  it.each([
    ["a switch", "privacy", () => change(byLabel("Private mode"), true)],
    ["the model form", "models", () => button("Save").click()],
  ])("still says why %s was refused once the page that was loading is there", async (_what, from, act) => {
    await open(from);
    const answer = holdSaves();
    act();
    let load: () => void = () => {};
    api.updateStatus = () => new Promise((resolve) => (load = () => resolve(api.update)));
    const loaded = view.show("updates");
    await flush();
    await answer("disk full");
    expect(alerts()).toEqual(["disk full"]);
    load();
    await loaded;
    expect(root.querySelector("h1")?.textContent).toBe("Updates");
    expect(alerts()).toEqual(["Your last change was not saved: disk full"]);
    change(byLabel("Check for updates"), false);
    expect(alerts()).toEqual([]);
  });

  it("does not say a reason again on the next page once it was said on its own", async () => {
    await open("privacy");
    api.rejectWith = "disk full";
    change(byLabel("Private mode"), true);
    await flush();
    expect(alerts()).toEqual(["disk full"]);
    await view.show("updates");
    expect(alerts()).toEqual([]);
  });

  it("brings into view why Never send notes was refused", async () => {
    const seen: (string | null)[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      seen.push(this.textContent);
    };
    await open("notes");
    api.refuseNote = "Your app notes could not be saved: disk full";
    change(byLabel("Never send notes"), true);
    await flush();
    expect(seen).toEqual([api.refuseNote]);
  });

  it("shows what another window saved", async () => {
    await open("privacy");
    view.update({ ...api.settings, confirmAll: true, privateMode: true, privateApp: "Mail" });
    await flush();
    expect(byLabel<HTMLInputElement>("Ask before every click").checked).toBe(true);
    expect(byLabel<HTMLInputElement>("Private mode").checked).toBe(true);
    expect(byLabel<HTMLSelectElement>("Shared app").value).toBe("Mail");
    view.update({ ...api.settings, privateMode: false });
    expect(() => byLabel("Shared app")).toThrow();
  });

  it("does not undo a click that waits when another window saves", async () => {
    await open("privacy");
    const answer = holdSaves();
    const every = byLabel<HTMLInputElement>("Ask before every click");
    change(every, true);
    view.update({ ...api.settings, language: "ja" });
    expect(every.checked).toBe(true);
    await flush();
    await answer();
    expect(api.settings).toMatchObject({ confirmAll: true, language: "ja" });
  });
});

it("shows Chinese Windows settings, optional billing and voice controls without translating model IDs", async () => {
  api.os = "windows";
  api.settings.uiLanguage = "zh-CN";
  await open("models");
  expect(text()).toContain("任务执行方式");
  expect(text()).toContain("可能产生费用");
  expect(text()).toContain(api.settings.model.model);
  api.setupRows = [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null }];
  byLabel<HTMLInputElement>("同时测试连接").click();
  button("检查配置").click();
  await flush();
  expect(text()).toContain("请检查服务商和 API 密钥");
  await view.show("voice");
  expect(byLabel<HTMLSelectElement>("语音方式").selectedOptions[0]?.textContent).toBe("系统听写");
  await view.show("privacy");
  expect(text()).toContain("直接向控件发送输入");
  await view.show("history");
  expect(text()).toContain("暂无任务");
});

it("defaults to English independently of speech, switches immediately and keeps the choice", async () => {
  api.settings.language = "zh-CN";
  await open("appearance");
  const pick = () => root.querySelector<HTMLSelectElement>("nav select[name=uiLanguage]")!;
  expect(pick().value).toBe("en");
  expect(text()).toContain("Show mascot");
  pick().value = "zh-CN";
  pick().dispatchEvent(new Event("change"));
  await flush();
  expect(api.saved.at(-1)).toMatchObject({ uiLanguage: "zh-CN", language: "zh-CN" });
  expect(text()).toContain("显示吉祥物");
  await open("voice");
  expect(byLabel<HTMLSelectElement>("语音方式")).toBeTruthy();
  pick().value = "en";
  pick().dispatchEvent(new Event("change"));
  await flush();
  expect(api.saved.at(-1)).toMatchObject({ uiLanguage: "en", language: "zh-CN" });
  expect(root.querySelector("h1")?.textContent).toBe("Voice");
});

it("keeps English when saving the interface language fails", async () => {
  await open("appearance");
  api.rejectWith = "Could not save";
  const pick = root.querySelector<HTMLSelectElement>("nav select[name=uiLanguage]")!;
  pick.value = "zh-CN";
  pick.dispatchEvent(new Event("change"));
  await flush();
  expect(pick.value).toBe("en");
  expect(text()).toContain("Could not save");
});

it("preserves typed notes across interface language changes from the shell", async () => {
  await open("notes");
  byLabel<HTMLInputElement>("Note").value = "Keep this draft";
  view.update({ ...api.settings, uiLanguage: "zh-CN" });
  await flush();
  expect(byLabel<HTMLInputElement>("备注").value).toBe("Keep this draft");
  view.update({ ...api.settings, uiLanguage: "en" });
  await flush();
  expect(byLabel<HTMLInputElement>("Note").value).toBe("Keep this draft");
});
