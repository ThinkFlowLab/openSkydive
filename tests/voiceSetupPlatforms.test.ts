import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const MODEL = { provider: "openrouter", model: "anthropic/claude-haiku-5.5" };

/** The app's commands as the windows call them, on this platform. */
function app(platform: string, asked: string[]): void {
  mockIPC((command) => {
    asked.push(command);
    switch (command) {
      case "platform": return platform;
      case "get_settings": return { model: MODEL, customAddress: null, voiceSource: "gemini", appearance: "pill" };
      case "key_status": return { variable: "OPENROUTER_API_KEY", found: true, addressFound: false };
      case "permission_status": return { accessibility: true, screen: true };
      case "get_bindings": return { toggle: "Alt+Space" };
      case "voice_key": return { state: "missing", variables: ["GEMINI_API_KEY"], demo: false };
      case "voice_models": return { missingBytes: 135_013_862, problem: null };
      default: return null;
    }
  });
}

async function open(view: string): Promise<void> {
  window.history.replaceState(null, "", `/?view=${view}`);
  document.body.innerHTML = '<div id="root"></div>';
  vi.resetModules();
  await import("../src/main");
}

const page = (): string => document.body.textContent ?? "";

describe.each(["linux", "windows", "mac"])("on %s", (platform) => {
  let asked: string[];
  beforeEach(() => app(platform, (asked = [])));
  afterEach(clearMocks);

  it("offers the voice step in setup, with the missing key and the models", async () => {
    await open("welcome");
    await expect.poll(page).toContain("Choose how you talk");
    await expect.poll(page).toContain("Needs your Gemini key");
    expect(page()).toContain("Needs local speech models, 135 MB");
    expect(page()).toContain(platform === "mac" ? "DictationYour speech becomes text on this Mac." : "TypingThis computer has no dictation.");
    expect(asked).not.toContain("download_voice_models");
  });
});
