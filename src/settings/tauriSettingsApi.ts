import { invoke } from "@tauri-apps/api/core";
import { readable } from "../core/said";
import type { KeyTrouble, Platform } from "../core/shortcuts";
import { listenJson } from "../transport/tauriShell";
import { settingsVoiceKeeper, tauriVoiceSetup } from "../transport/tauriVoiceSetup";
import type { AppNotes, BrainId, BrainStatus, HistoryItem, Install, KeyStatus, LocalModelStatus, Settings, SettingsApi, UpdateStatus } from "./api";
import type { VoiceSource } from "../ui/voiceChecklist";
import type { ChatGPTApi, PlanModel, PlanStatus } from "./chatgptSignIn";

function notesCall(command: string, args: Record<string, unknown>): Promise<AppNotes> {
  return readable(invoke<AppNotes>(command, args));
}

export const openRepository = (): Promise<void> => readable(invoke<void>("open_repository"));
export const openKeyPage = (provider: string): Promise<void> => readable(invoke<void>("open_key_page", { provider }));

let planHeard: (() => void) | null = null;

export const chatgpt: ChatGPTApi = {
  status: (again) => readable(invoke<PlanStatus>("chatgpt_status", { again })),
  signIn: (another) => readable(invoke<boolean>("chatgpt_sign_in", { another })),
  cancel: () => invoke<void>("chatgpt_cancel"),
  signOut: () => readable(invoke<boolean>("chatgpt_sign_out")),
  models: () => readable(invoke<PlanModel[]>("chatgpt_models")),
  openUsage: () => readable(invoke<void>("open_chatgpt_usage")),
  watch: (heard) => {
    if (planHeard === null) void listenJson("chatgpt-changed", () => planHeard?.());
    planHeard = heard;
  },
};

export function tauriSettingsApi(platform: Platform): SettingsApi {
  return {
    load: () => invoke<Settings>("get_settings"),
    save: (settings) => readable(invoke<void>("save_settings", { settings })),
    bindings: () => invoke<Record<string, string>>("get_bindings"),
    keyTrouble: () => invoke<KeyTrouble>("key_trouble"),
    platform: () => platform,
    history: () => invoke<HistoryItem[]>("list_history"),
    clearHistory: () => readable(invoke<void>("clear_history")),
    keyStatus: (provider, server) => invoke<KeyStatus>("key_status", { provider, server }),
    brainStatus: () => invoke<Record<BrainId, BrainStatus>>("brain_status"),
    voiceSetup: tauriVoiceSetup,
    voiceKeeper: settingsVoiceKeeper,
    voiceInUse: () => invoke<VoiceSource>("voice_in_use"),
    storeKey: (variable, key, server) => readable(invoke<void>("store_key", { variable, key, server })),
    updateStatus: () => invoke<UpdateStatus>("update_status"),
    checkForUpdate: () => readable(invoke<UpdateStatus>("check_for_update")),
    installUpdate: (version) => readable(invoke<void>("install_update", { version })),
    cancelInstall: () => invoke<void>("cancel_install"),
    onInstall: (heard) => void listenJson<Install>("update-install", heard),
    openKeyPage,
    chatgpt,
    openRepository,
    openUpdate: () => readable(invoke<void>("open_update")),
    openReleaseNotes: () => readable(invoke<void>("open_release_notes")),
    appNotes: () => notesCall("get_app_notes", {}),
    addAppNote: (app, note) => notesCall("add_app_note", { app, note }),
    removeAppNote: (app, index) => notesCall("remove_app_note", { app, index }),
    setNeverSendNotes: (on) => notesCall("set_never_send_notes", { on }),
    runningApps: () => readable(invoke<string[]>("list_running_apps")),
    checkSetup: (online) => readable(invoke<LocalModelStatus[]>("check_setup", { online })),
    localModelStatus: () => invoke<LocalModelStatus>("local_model_status"),
    startAtLogin: () => readable(invoke<boolean>("start_at_login")),
    setStartAtLogin: (on) => readable(invoke<void>("set_start_at_login", { on })),
  };
}
