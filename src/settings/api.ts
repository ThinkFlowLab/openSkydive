import type { UiLocale } from "../core/uiLocale";
import type { OverlayState, View } from "../core/overlayState";
import type { ModelRef } from "../core/modelRef";
import type { OverlayMode } from "../core/protocol";
import type { Platform } from "../core/shortcuts";
import type { VoiceKeeper } from "../ui/controller";
import type { QwenWorkspace, VoiceSetupApi, VoiceSource } from "../ui/voiceChecklist";

/** Where the bar opens: the top of the screen, or under the tray icon. */
export type Appearance = "pill" | "popover";

/** A realtime model that can take the configured model's seat; `gemini-live` is "Streaming" in the window. */
export type BrainId = "qwen-omni" | "gemini-live";

/** What decides desktop tasks: the configured `model`, or a realtime model. */
export type TaskModel = "configured" | BrainId;

/** "My language": the language the person speaks and types in, as a tag; "auto" lets each model guess (src-tauri/src/language.rs). */
export type Language = "auto" | "en" | "zh-CN" | "ja" | "ko" | "es" | "fr" | "de";

/** A custom server's model has its address, and none for the one in the shell's variable. */
export type SavedModel = ModelRef & { address?: string };

/** Mirrors `Settings` in src-tauri/src/settings.rs. */
export interface Settings {
  model: ModelRef;
  /** The models the person connected. The core adds the one in use with each save. */
  savedModels: SavedModel[];
  /** The Custom provider's server; `null` until one is entered. Kept while another provider is in use. */
  customAddress: string | null;
  /** Where the servers that need no key run, by provider id; one without an entry runs at its listed address. */
  serverAddresses: Record<string, string>;
  /** The Model Studio workspace Qwen is reached in; null while the shell's variables decide. */
  qwenWorkspace: QwenWorkspace | null;
  /** Off ("configured") until picked here; the core refuses a realtime model in Private mode and without its key. */
  taskModel: TaskModel;
  appearance: Appearance;
  showMascot: boolean;
  /** Where a task goes once it is sent: the steady pill, or the full panel. */
  defaultView: View;
  /** The mode the person last picked in the overlay, which starts in it. */
  mode: OverlayMode;
  micOn: boolean;
  confirmRisky: boolean;
  confirmAll: boolean;
  /** Pause before a click or keystroke when you have just used the mouse or keyboard. */
  pauseOnInput: boolean;
  /** A spoken yes or no through Qwen cloud voice may answer the question on screen. On by default; can be turned off here. */
  voiceApprovals: boolean;
  /** The voice the person picked, which may use its key; null until they pick one, and then their keys decide. */
  voiceSource: VoiceSource | null;
  /** Where the person left cloud voice's switch; null until they click it. The core resets it with another voice. */
  voiceOn: boolean | null;
  /** The picture boxes ticked for each provider. The core forgets them in Private mode. */
  voicePictures: OverlayState["voicePictures"];
  /** Sent with each request and with cloud voice turned on; local speech recognition listens for it. */
  language: Language;
  /** UI copy only. Older profiles default to English. */
  uiLanguage?: UiLocale;
  /** Windows only. Send input directly to supported app controls. */
  backgroundInput: boolean;
  /** The agent sees and acts only in `privateApp`, and nothing is written to History. */
  privateMode: boolean;
  /** The app Private mode shares, as computer-use names it; `null` until one is picked. */
  privateApp: string | null;
  keepHistory: boolean;
  mcpEnabled: boolean;
  shortcuts: Record<string, string>;
  /** Draw each button's shortcut on it in the overlay. */
  showShortcutHints: boolean;
  /** Ask GitHub once a day whether a newer release exists. */
  checkUpdates: boolean;
  /** Whether the setup window was shown. The core never lets a save take it back. */
  setupSeen: boolean;
}

export interface HistoryItem {
  atMs: number;
  request: string;
  mode: string;
  outcome: string;
  summary: string;
  steps: number;
  /** How long the task took. Absent on entries written before durations were kept. */
  durationMs?: number | null;
}

/** The variable a provider's key lives in, or null when it needs none, and whether a key was found. */
export interface KeyStatus {
  variable: string | null;
  found: boolean;
  /** Where the key is; an environment variable wins over a saved key. Null without a key. */
  source: "environment" | "keychain" | null;
  /** Whether OPENSKYDIVE_API_BASE gives an address for a provider without one of its own. */
  addressFound: boolean;
}

/** Whether a realtime model can be picked (`brain_status`, src-tauri/src/brain.rs): variable names only, never a value. */
export interface BrainStatus {
  available: boolean;
  missing: string[];
  /** What it may spend before it stops, in dollars, until the agent restarts. */
  capUsd: number;
}

/** Whether the fast local model is on, or why not: the `--doctor` check's line (src-tauri/src/doctor.rs). */
export interface LocalModelStatus {
  /** Stable row identifier from `doctor::Line` (e.g. "model", "model_key", "model_reply", "realtime", "microphone", "voice"). */
  name?: string;
  status: "ok" | "warn" | "missing";
  text: string;
  /** Where to read how to turn it on, or null when it is on. */
  fix: string | null;
}

/** Add a next step only to the relevant failed check. Retain the provider diagnostic. */
export function modelCheckHint({ name, text, status, fix }: LocalModelStatus, locale: UiLocale): string {
  const detail = fix && !text.includes(fix) ? " — " + fix : "";
  if (status !== "missing" || (name !== "model_reply" && name !== "realtime" && name !== "model_key")) return detail;
  const zh = locale === "zh-CN";
  const reason = text + detail;
  let hint = "";
  if (/\b402\b|insufficient[_ ]quota|balance|billing|credits|余额|额度/i.test(reason))
    hint = zh ? "请检查账户余额和用量限额。" : "Check your balance and usage limits.";
  else if (/\b401\b|invalid[_ ]api[_ ]key|model key was refused|unauthorized/i.test(reason) || name === "model_key")
    hint = zh ? "请检查服务商和 API 密钥。" : "Check the provider and API key.";
  else if (/\b404\b|model.+not found|model_not_found|model isn't available/i.test(reason))
    hint = zh ? "请检查模型 ID、服务地址和模型访问权限。" : "Check the model ID, endpoint and model access.";
  else if (/timed? ?out|connection refused|network|dns|超时/i.test(reason))
    hint = zh ? "请检查网络和服务地址后重试。" : "Check the network and endpoint, then retry.";
  return hint ? detail + " — " + hint : detail;
}

/** Explicit verdict for the task model's own network probe, independent from unrelated setup warnings. */
export type ModelConnectionState = "verified" | "failed" | "not_tested";

/**
 * Classifies the task model's actual connection probe independently from overall setup warnings (such as Windows/Linux
 * microphone reminders). A missing or skipped model probe never counts as verified.
 */
export function classifyModelConnection(rows: readonly LocalModelStatus[], testedOnline: boolean): ModelConnectionState {
  if (!testedOnline) return "not_tested";
  const probe = rows.find((row) => row.name === "model_reply" || row.name === "realtime");
  if (probe === undefined) return "not_tested";
  if (probe.status === "missing") return "failed";
  if (probe.status === "warn") return "not_tested";
  if (/\bnot (?:tried|tested)\b/i.test(probe.text)) return "not_tested";
  return "verified";
}

export interface UpdateStatus {
  current: string;
  /** The newer release the last check found, and the download for this system. */
  available: { version: string; url: string } | null;
  /** How the last check ended. A failed one says why, as a person can read it. */
  lastCheck: "notYet" | "done" | { failed: string };
  /** Whether this copy of the app can install that release itself. */
  canInstall: boolean;
  install: Install;
}

/** Where installing the newer release stands. `why` says what to do first, or what went wrong. */
export type Install =
  | { state: "idle" | "installing" }
  | { state: "downloading"; percent: number | null }
  | { state: "ready" | "failed"; why: string };

/** Mirrors `AppNotes` in src-tauri/src/notes.rs. */
export interface AppNotes {
  neverSend: boolean;
  apps: { app: string; notes: string[] }[];
}

/** The notes kept for one app at a time. Each change returns all notes; a refused one rejects with the reason. */
export interface NotesApi {
  appNotes(): Promise<AppNotes>;
  addAppNote(app: string, note: string): Promise<AppNotes>;
  removeAppNote(app: string, index: number): Promise<AppNotes>;
  setNeverSendNotes(on: boolean): Promise<AppNotes>;
}

/** Everything the Settings window needs from the core. */
export interface SettingsApi extends NotesApi {
  load(): Promise<Settings>;
  /** Rejects with a message a person can read. */
  save(settings: Settings): Promise<void>;
  bindings(): Promise<Record<string, string>>;
  platform(): Platform;
  history(): Promise<HistoryItem[]>;
  clearHistory(): Promise<void>;
  /** `server` is a custom server's address, whose key is kept by it: empty for the shell's, and the one in use without it. */
  keyStatus(provider: string, server?: string): Promise<KeyStatus>;
  brainStatus(): Promise<Record<BrainId, BrainStatus>>;
  /** The voice in use: the one the person picked, or the one their keys decide. */
  voiceInUse(): Promise<VoiceSource>;
  voiceSetup: VoiceSetupApi;
  voiceKeeper: VoiceKeeper;
  /** Keeps the key in the system keychain. It is never written to a file. */
  storeKey(variable: string, key: string, server?: string): Promise<void>;
  updateStatus(): Promise<UpdateStatus>;
  /** Asks GitHub now, also with the daily check off. Resolves once it has answered or failed to. */
  checkForUpdate(): Promise<UpdateStatus>;
  /** Downloads and installs `version`, the release shown, or installs what an earlier click downloaded. `onInstall` tells
   * the rest. Rejects with a message a person can read when it cannot begin. */
  installUpdate(version: string): Promise<void>;
  cancelInstall(): Promise<void>;
  /** Calls `heard` each time an install moves on, while the window is open. */
  onInstall(heard: (install: Install) => void): void;
  /** Opens the newer release's download in the browser. */
  openUpdate(): Promise<void>;
  /** Opens a listed provider's API key page in the browser. */
  openKeyPage?(provider: string): Promise<void>;
  openRepository(): Promise<void>;
  /** The apps that are running now. Rejects with a message a person can read. */
  runningApps(): Promise<string[]>;
  /** Takes several seconds: the check starts the agent's runtime. */
  checkSetup(online: boolean): Promise<LocalModelStatus[]>;
  localModelStatus(): Promise<LocalModelStatus>;
  /** Whether the system has openSkydive's login item switched on. Rejects with a message a person can read. */
  startAtLogin(): Promise<boolean>;
  /** Adds or removes the login item. Rejects with a message a person can read. */
  setStartAtLogin(on: boolean): Promise<void>;
}
