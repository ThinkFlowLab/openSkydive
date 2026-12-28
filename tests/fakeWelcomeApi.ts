import { FakeChatGPT } from "./fakeChatGPT";
import type { Permissions } from "../src/welcome/permissionsPage";
import type { WelcomeApi } from "../src/welcome/welcomeView";
import type { ModelRef } from "../src/core/modelRef";
import { PROVIDER_LIST } from "../src/core/providers";
import type { KeyTrouble, Platform } from "../src/core/shortcuts";
import type { KeyStatus, LocalModelStatus, Settings } from "../src/settings/api";
import type { TaskChoice } from "../src/settings/inUse";
import type { ModelChange, ModelChoice } from "../src/settings/modelPicker";
import { FakeVoiceSetup } from "./fakeVoiceSetup";

export const NONE: Permissions = { accessibility: false, screen: false };
export const ALL: Permissions = { accessibility: true, screen: true };

export class FakeWelcomeApi implements WelcomeApi {
  voice: FakeVoiceSetup | null = null;
  dictation = true;
  /** The variables set in the environment, as the app knows them, and as they are set now. */
  inEnvironment = new Set<string>();
  setNow: string[] = [];
  recheckKeys = async (): Promise<void> => void (this.inEnvironment = new Set(this.setNow));
  granted: Permissions = { ...NONE };
  inUse: ModelRef = { provider: "openrouter", model: "anthropic/claude-haiku-5.5" };
  keyFound = false;
  guides = 0;
  stored: [string, string][] = [];
  closed = false;
  openedBar: boolean | undefined;
  failCheck = false;
  platform = (): Platform => "mac";
  permissions = async (): Promise<Permissions> => {
    if (this.failCheck) throw new Error("Couldn't check permissions: run scripts/start.sh once to set up the agent.");
    return { ...this.granted };
  };
  openGuide = async (): Promise<void> => void this.guides++;
  resets: string[] = [];
  failReset = false;
  resetPermission = async (permission: "accessibility" | "screen"): Promise<void> => {
    if (this.failReset) throw new Error("tccutil: Failed to reset Accessibility approval status");
    this.resets.push(permission);
  };
  customAddress: string | null = null;
  taskModel: Settings["taskModel"] = "configured";
  pauseOnInput = true;
  confirmRisky = false;
  confirmAll = false;
  uiLanguage: "en" | "zh-CN" = "en";
  checkSetup = async (_online: boolean): Promise<LocalModelStatus[]> => [{ name: "model_reply", status: "ok", text: "answered", fix: null, tested: true }];
  /** Another window saves settings. */
  settingsChanged = (): void => {};
  private readonly watching: (() => void)[] = [];
  watchSettings = (changed: () => void): void => {
    this.watching.push(changed);
    this.settingsChanged = () => this.watching.forEach((tell) => tell());
  };
  choice = async (): Promise<ModelChoice & TaskChoice & Partial<Pick<Settings, "pauseOnInput" | "confirmRisky" | "confirmAll" | "language">>> => ({
    model: this.inUse,
    customAddress: this.customAddress,
    serverAddresses: {},
    taskModel: this.taskModel,
    privateMode: false,
    pauseOnInput: this.pauseOnInput,
    confirmRisky: this.confirmRisky,
    confirmAll: this.confirmAll,
    uiLanguage: this.uiLanguage,
  });
  openRepository = async (): Promise<void> => {};
  keyStatus = async (provider: string): Promise<KeyStatus> => {
    const variable = PROVIDER_LIST.find((listed) => listed.id === provider)?.keyVariable ?? null;
    const source = variable === null ? null : this.inEnvironment.has(variable) ? "environment" : this.keyFound ? "keychain" : null;
    const signedIn = this.chatgpt.now.signedIn && this.chatgpt.now.plan === true;
    return { variable, found: provider === "chatgpt" ? signedIn : variable === null || source !== null, source, addressFound: false };
  };
  storeKey = async (variable: string, key: string): Promise<void> => {
    this.stored.push([variable, key]);
    this.keyFound = true;
  };
  failSave = false;
  chatgpt = new FakeChatGPT();
  saveModel = async ({ model, customAddress }: ModelChange): Promise<void> => {
    if (this.failSave) throw new Error("The disk is full");
    this.inUse = model;
    if (customAddress !== undefined) this.customAddress = customAddress;
  };
  openShortcut = async (): Promise<string> => "Alt+Space";
  openTrouble: KeyTrouble["open"] = null;
  openKeyTrouble = async (): Promise<KeyTrouble["open"]> => this.openTrouble;
  close = (openBar?: boolean): void => {
    this.closed = true;
    this.openedBar = openBar;
  };
}
