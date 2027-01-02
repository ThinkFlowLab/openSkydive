import type { ChatGPTApi } from "./chatgptSignIn";
import { textIn, type UiLocale, type UiText } from "../i18n";
import type { OverlayState } from "../core/overlayState";
import type { ModelRef } from "../core/modelRef";
import { codesOf, englishOf, wordsOf, type Said } from "../core/said";
import type { OverlayMode } from "../core/protocol";
import type { KeyTrouble, Platform } from "../core/shortcuts";
import type { VoiceKeeper } from "../ui/controller";
import type { QwenWorkspace, VoiceSetupApi, VoiceSource } from "../ui/voiceChecklist";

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
  showMascot: boolean;
  /** The mode the person last picked in the overlay, which starts in it. */
  mode: OverlayMode;
  micOn: boolean;
  /** Dictation listens again after each task of the person's. */
  keepListening: boolean;
  /** The final answer and each question are spoken with this computer's own voice. Off by default. */
  speakAnswers: boolean;
  confirmRisky: boolean;
  confirmAll: boolean;
  /** Pause before a click or keystroke when you have just used the mouse or keyboard. */
  pauseOnInput: boolean;
  /** A spoken yes or no through Qwen cloud voice may answer the question on screen. On by default; can be turned off here. */
  voiceApprovals: boolean;
  /** The voice the person picked, which may use its key; null until they pick one, and then their keys decide. */
  voiceSource: VoiceSource | null;
  voiceChatAddress?: string | null;
  voiceChatModel?: string | null;
  /** Where the person left cloud voice's switch; null until they click it. The core resets it with another voice. */
  voiceOn: boolean | null;
  /** The picture boxes ticked for each provider. The core forgets them in Private mode. */
  voicePictures: OverlayState["voicePictures"];
  /** Sent with each request and with cloud voice turned on; local speech recognition listens for it. */
  language: Language;
  /** What the windows and questions are in; "system" while none is picked. */
  uiLanguage?: UiLocale | "system";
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
  text: Said;
  /** Where to read how to turn it on, or null when it is on. */
  fix: Said | null;
  /** Whether the check was made. */
  tested: boolean;
}

type Hints = UiText["settings"]["modelHints"];
/** What to do about the bridge's own sentences (messages.json). */
const STEPS: ReadonlyMap<string, keyof Hints> = new Map(Object.entries({
  quota: ["failed.noCredits", "failed.noCreditsAt", "voiceLink.noCredit", "voiceLink.openaiNoCredit", "voiceLink.openrouterNoCredit", "voiceLink.qwenNoCredit", "voiceLink.geminiLimited"],
  key: ["failed.keyRefused", "failed.keyRefusedMac"],
  notFound: ["failed.notAvailable", "failed.notAvailableSaid", "failed.notOffered", "failed.notOfferedSaid"],
  network: ["setup.unreached", "voiceLink.late", "voiceLink.lateProxy", "voiceLink.unreached", "voiceLink.unreachedProxy", "voiceLink.unreachedRegion", "voiceLink.unreachedRegionProxy"],
} satisfies Record<keyof Hints, string[]>).flatMap(([step, codes]) => codes.map((code): [string, keyof Hints] => [code, step as keyof Hints])));

/** The same for a provider's own words, which have no code. */
function stepIn(words: string): keyof Hints | undefined {
  if (/\b402\b|insufficient[_ ]quota|balance|billing|credits|余额|额度/i.test(words)) return "quota";
  if (/\b401\b|invalid[_ ]api[_ ]key|unauthorized/i.test(words)) return "key";
  if (/\b404\b|model.+not found|model_not_found/i.test(words)) return "notFound";
  return /timed? ?out|connection refused|network|dns|超时/i.test(words) ? "network" : undefined;
}

/** What to do next about a failed check of the model. */
function nextStep({ name, text, fix }: LocalModelStatus, hints: Hints): string {
  const told = [text, ...(fix === null ? [] : [fix])];
  const coded = told.flatMap(codesOf).map((code) => STEPS.get(code)).find((step) => step !== undefined);
  const said = coded ?? stepIn(told.map(englishOf).join(" "));
  const signIn = told.flatMap(codesOf).some((code) => code.startsWith("core.setup.plan.")); // its own words say what to do
  const step = signIn ? undefined : name === "model_key" && said !== "quota" ? "key" : said;
  return step === undefined ? "" : hints[step];
}

const MODEL_CHECKS: readonly string[] = ["model_reply", "realtime", "model_key"];

/** Add a next step only to the relevant failed check. Retain the provider diagnostic. */
export function modelCheckHint(row: LocalModelStatus, locale: UiLocale): string {
  const { name = "", text, status, fix } = row;
  const found = englishOf(text);
  const repair = fix === null ? "" : englishOf(fix);
  const failed = status === "missing" && MODEL_CHECKS.includes(name);
  const steps = [
    fix === null || found.includes(repair) ? "" : wordsOf(fix, locale),
    failed ? nextStep(row, textIn(locale).settings.modelHints) : "",
  ];
  return steps.filter((step) => step !== "").map((step) => ` — ${step}`).join("");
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
  return probe.status === "ok" && probe.tested === true ? "verified" : "not_tested";
}

export interface UpdateStatus {
  current: string;
  /** The newer release the last check found, and the download for this system. */
  available: { version: string; url: string } | null;
  /** How the last check ended. A failed one says why, as a person can read it. */
  lastCheck: "notYet" | "done" | { failed: Said };
  /** Whether this copy of the app can install that release itself. */
  canInstall: boolean;
  install: Install;
}

/** Where installing the newer release stands. `why` says what to do first, or what went wrong. */
export type Install =
  | { state: "idle" | "installing" }
  | { state: "downloading"; percent: number | null }
  | { state: "ready" | "failed"; why: Said };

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
  /** The global keys that the system did not give the app. */
  keyTrouble(): Promise<KeyTrouble>;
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
  /** Opens what the running version changed, on GitHub; rejects like `openUpdate`. */
  openReleaseNotes(): Promise<void>;
  /** Opens a listed provider's API key page in the browser. */
  openKeyPage?(provider: string): Promise<void>;
  chatgpt: ChatGPTApi;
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
