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

export const tauriVoiceSetup: VoiceSetupApi = {
  chosen: () => readable(invoke<VoiceSource>("voice_in_use")),
  key: (source) => readable(invoke<VoiceKey>("voice_key", { source })),
  choose: (source) => readable(invoke<void>("choose_voice", { source })),
  storeKey: (variable, key) => readable(invoke<void>("store_key", { variable, key })),
  workspace: async () => (await readable(invoke<Settings>("get_settings"))).qwenWorkspace,
  saveWorkspace: (workspace) => readable(invoke<void>("save_qwen_workspace", { workspace })),
  check: (source) => readable(invoke<void>("check_voice", { source })),
  models: () => readable(invoke<VoiceModels>("voice_models")),
  download: () => readable(invoke<void>("download_voice_models")),
  watchDownload: (heard) => void listenJson<{ done: number; total: number } | null>("voice-models", heard),
};

export const tauriVoiceKeeper: VoiceKeeper = {
  on: (source) => readable(invoke<void>("keep_voice_on", { source })),
  pictures: (source, pictures) => readable(invoke<void>("keep_voice_pictures", { source, pictures })),
};
