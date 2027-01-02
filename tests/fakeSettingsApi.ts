import { defaultBindings, NO_KEY_TROUBLE, type KeyTrouble, type Platform } from "../src/core/shortcuts";
import { PROVIDER_LIST } from "../src/core/providers";
import type { AppNotes, BrainId, BrainStatus, HistoryItem, Install, KeyStatus, LocalModelStatus, Settings, SettingsApi, UpdateStatus } from "../src/settings/api";
import type { VoiceSource } from "../src/ui/voiceChecklist";
import { FakeChatGPT } from "./fakeChatGPT";
import { FakeVoiceSetup } from "./fakeVoiceSetup";

export const DEFAULTS: Settings = {
  model: { provider: "openrouter", model: "qwen/qwen4-35b-a3b" },
  savedModels: [],
  customAddress: null,
  serverAddresses: {},
  qwenWorkspace: null,
  taskModel: "configured",
  showMascot: true,
  mode: "act",
  micOn: true, keepListening: false, speakAnswers: false,
  confirmRisky: false,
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
export const PLAIN = { canInstall: false, install: { state: "idle" } } as const;

export class FakeSettingsApi implements SettingsApi {
  settings: Settings = structuredClone(DEFAULTS);
  saved: Settings[] = [];
  rejectWith: string | null = null;
  entries: HistoryItem[] = [];
  chatgpt = new FakeChatGPT();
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
  trouble: KeyTrouble = NO_KEY_TROUBLE;
  async keyTrouble() {
    return this.trouble;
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
    return { variable, found: provider === "chatgpt" ? this.chatgpt.now.plan === true : variable === null || this.keyFound, source, addressFound: false };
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
  releaseNotesOpens = 0;
  releaseNotesFail: string | null = null;
  async openReleaseNotes() {
    if (this.releaseNotesFail !== null) throw new Error(this.releaseNotesFail);
    this.releaseNotesOpens += 1;
  }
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
  localModel: LocalModelStatus | Error = { status: "ok", text: "Fast local model: on (locate and watch_and_click).", fix: null, tested: true };
  setupCalls: boolean[] = [];
  setupRows: LocalModelStatus[] = [{ status: "missing", text: "Microphone blocked", fix: "Open system settings", tested: true }];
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
