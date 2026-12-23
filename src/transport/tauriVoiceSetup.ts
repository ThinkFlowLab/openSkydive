import { invoke } from "@tauri-apps/api/core";
import { listenJson } from "./tauriShell";
import type { Settings } from "../settings/api";
import type { VoiceKeeper } from "../ui/controller";
import type { VoiceKey, VoiceModels, VoiceSetupApi, VoiceSource } from "../ui/voiceChecklist";

async function readable<T>(command: Promise<T>): Promise<T> {
  try {
    return await command;
  } catch (error) {
    throw new Error(String(error));
  }
}

/** Saves what the person picked or ticked, and tells the bar that they want a voice: that ends an earlier stop. */
export async function wanted(saved: Promise<void>): Promise<void> {
  await readable(saved);
  await invoke<void>("want_voice");
}

export const tauriVoiceSetup: VoiceSetupApi = {
  chosen: () => readable(invoke<VoiceSource>("voice_in_use")),
  key: (source) => readable(invoke<VoiceKey>("voice_key", { source })),
  choose: (source) => wanted(invoke<void>("choose_voice", { source })),
  keepDictation: () => readable(invoke<void>("choose_voice", { source: "dictation" })),
  storeKey: (variable, key) => readable(invoke<void>("store_key", { variable, key })),
  workspace: async () => (await readable(invoke<Settings>("get_settings"))).qwenWorkspace,
  saveWorkspace: (workspace) => readable(invoke<void>("save_qwen_workspace", { workspace })),
  check: (source) => readable(invoke<void>("check_voice", { source })),
  models: () => readable(invoke<VoiceModels>("voice_models")),
  download: () => readable(invoke<void>("download_voice_models")),
  watchDownload: (heard) => void listenJson<{ done: number; total: number } | null>("voice-models", heard),
};

/** For the Settings window. The bar counts its own clicks itself. */
export const settingsVoiceKeeper: VoiceKeeper = {
  on: (source) => (source === null ? tauriVoiceKeeper.on(null) : wanted(tauriVoiceKeeper.on(source))),
  pictures: (source, pictures) => tauriVoiceKeeper.pictures(source, pictures),
};

export const tauriVoiceKeeper: VoiceKeeper = {
  on: (source) => readable(invoke<void>("keep_voice_on", { source })),
  pictures: (source, pictures) => readable(invoke<void>("keep_voice_pictures", { source, pictures })),
};
