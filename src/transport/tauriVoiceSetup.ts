import { invoke } from "@tauri-apps/api/core";
import type { Settings } from "../settings/api";
import { listenJson } from "./tauriShell";
import type { VoiceKey, VoiceModels, VoiceSetupApi } from "../ui/voiceChecklist";

async function readable<T>(command: Promise<T>): Promise<T> {
  try {
    return await command;
  } catch (error) {
    throw new Error(String(error));
  }
}

export const tauriVoiceSetup: VoiceSetupApi = {
  chosen: async () => (await readable(invoke<Settings>("get_settings"))).voiceSource,
  key: (source) => readable(invoke<VoiceKey>("voice_key", { source })),
  choose: (source) => readable(invoke<void>("choose_voice", { source })),
  storeKey: (variable, key) => readable(invoke<void>("store_key", { variable, key })),
  models: () => readable(invoke<VoiceModels>("voice_models")),
  download: () => readable(invoke<void>("download_voice_models")),
  watchDownload: (heard) => void listenJson<{ done: number; total: number } | null>("voice-models", heard),
};
