import { emit } from "@tauri-apps/api/event";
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
      case "voice_status": return { available: true, reason: null };
      case "voice_key": return { state: "missing", variables: ["GEMINI_API_KEY"], demo: false };
      case "voice_models": return { missingBytes: 135_013_862, problem: null };
      default: return null;
    }
  }, { shouldMockEvents: true });
}

async function open(view: string): Promise<void> {
  window.history.replaceState(null, "", `/?view=${view}`);
  document.body.innerHTML = '<div id="root"></div>';
  vi.resetModules();
  await import("../src/main");
}

const button = (name: string): HTMLButtonElement | undefined =>
  [...document.querySelectorAll("button")].find((each) => each.textContent === name || each.getAttribute("aria-label") === name);
const page = (): string => document.body.textContent ?? "";

afterEach(() => {
  vi.unstubAllGlobals();
  clearMocks();
});

describe.each(["windows", "mac"])("on %s", (platform) => {
  let asked: string[];
  beforeEach(() => app(platform, (asked = [])));

  it("offers the voice step in setup, with the missing key and the models", async () => {
    await open("welcome");
    await expect.poll(page).toContain("Choose how you talk");
    await expect.poll(page).toContain("Needs your Gemini key");
    expect(page()).toContain("Needs local speech models, 135 MB");
    expect(page()).toContain(platform === "mac" ? "DictationYour speech becomes text on this Mac." : "TypingThis computer has no dictation.");
    expect(asked).not.toContain("download_voice_models");
  });

  it("shows the missing key and the models in the bar's Voice list", async () => {
    vi.stubGlobal("ResizeObserver", class { observe(): void {} });
    await open("bar");
    await expect.poll(() => asked).toContain("bar_listening");
    await emit("shortcut", "toggle");
    await expect.poll(() => button("Voice")).toBeDefined();
    button("Voice")?.click();
    await expect.poll(page).toContain("Needs your Gemini key");
    await expect.poll(page).toContain("Needs local speech models, 135 MB");
    expect(button("Download")).toBeDefined();
  });
});

describe("on linux, where Cloud voice has no audio device yet", () => {
  let asked: string[];
  beforeEach(() => app("linux", (asked = [])));

  it("leaves the voice step out of setup", async () => {
    await open("welcome");
    await expect.poll(() => asked).toContain("get_settings");
    await new Promise((done) => setTimeout(done, 50));
    expect(page()).not.toContain("Choose how you talk");
    expect(page()).not.toContain("Needs your Gemini key");
    expect(asked).not.toContain("voice_models");
  });

  it("offers no Cloud voice setup in the bar's Voice list", async () => {
    vi.stubGlobal("ResizeObserver", class { observe(): void {} });
    await open("bar");
    await expect.poll(() => asked).toContain("bar_listening");
    await emit("shortcut", "toggle");
    button("Voice")?.click();
    await new Promise((done) => setTimeout(done, 50));
    expect(page()).not.toContain("Needs your Gemini key");
    expect(page()).not.toContain("Needs local speech models");
    expect(asked).not.toContain("voice_models");
  });
});

it.each(["windows"])("offers dictation in setup on %s where the web view has speech recognition", async (platform) => {
  app(platform, []);
  vi.stubGlobal("webkitSpeechRecognition", class {});
  await open("welcome");
  await expect.poll(page).toContain("DictationThe system's speech recognition may send your audio to its maker.");
  expect(page()).not.toContain("Typing");
});
