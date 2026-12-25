import { emit } from "@tauri-apps/api/event";
import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** The settings as the core tells them once something was saved. */
const SAVED = { model: { provider: "openrouter", model: "m" }, voiceSource: "gemini", voiceOn: null, voicePictures: {}, appearance: "pill", micOn: true, defaultView: "pill", privateMode: false, privateApp: null };
const MODEL = { provider: "openrouter", model: "anthropic/claude-haiku-5.5" };

/** The app's commands as the windows call them, on this platform. */
function app(platform: string, asked: string[], answer: (command: string, args: unknown) => unknown = () => undefined): void {
  mockIPC((command, args) => {
    const readies = command === "send_command" && (args as { line: string }).line.includes('"get_ready"');
    asked.push(readies ? "get_ready" : command);
    const own = answer(command, args);
    if (own !== undefined) return own;
    switch (command) {
      case "platform": return platform;
      case "get_settings": return { model: MODEL, taskModel: "configured", customAddress: null, voiceSource: "gemini", appearance: "pill", micOn: true };
      case "key_status": return { variable: "OPENROUTER_API_KEY", found: true, addressFound: false };
      case "permission_status": return { accessibility: true, screen: true };
      case "get_bindings": return { toggle: "Alt+Space" };
      case "voice_status": return { available: true, reason: null };
      case "voice_key": return { state: "missing", variables: ["GEMINI_API_KEY"], demo: false };
      case "voice_models": return { missingBytes: 135_013_862, problem: null };
      case "voice_in_use": return "gemini";
      case "voice_on_open": return "gemini";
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
/** Windows and Linux always show the model page first. */
async function skipModel(): Promise<void> {
  await expect.poll(page).toContain("What should run your tasks?");
  button("Not now")?.click();
}

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
  clearMocks();
});

describe.each(["windows", "mac"])("on %s", (platform) => {
  let asked: string[];
  beforeEach(() => app(platform, (asked = [])));

  it("greys the bar's microphone out while the picked voice is not set up, and leads to Settings", async () => {
    vi.stubGlobal("ResizeObserver", class { observe(): void {} });
    app(platform, asked, (command) => (command === "voice_on_open" ? null : undefined));
    await open("bar");
    await expect.poll(() => asked).toContain("bar_listening");
    await emit("shortcut", "toggle");
    await expect.poll(page).toContain("Gemini is not set up yet.");
    expect(button("Microphone")?.disabled).toBe(true);
    button("Set up in Settings")?.click();
    await expect.poll(() => asked).toContain("open_settings");
  });

  it.each(["a download ended", "a key was saved", "the bar opened again"])("lets the microphone start the voice once all is there: %s", async (how) => {
    vi.stubGlobal("ResizeObserver", class { observe(): void {} });
    let ready = false;
    app(platform, asked, (command) => {
      if (command === "voice_on_open") return null;
      if (!ready) return undefined;
      if (command === "voice_key") return { state: "ready", variables: [], demo: false };
      return command === "voice_models" ? { missingBytes: 0, problem: null } : undefined;
    });
    await open("bar");
    await expect.poll(() => asked).toContain("bar_listening");
    await emit("shortcut", "toggle");
    await expect.poll(() => button("Microphone")?.disabled).toBe(true);
    ready = true;
    if (how === "a download ended") await emit("voice-models", null);
    else if (how === "a key was saved") await emit("settings-changed", { ...SAVED });
    else for (let press = 0; press < 2; press++) await emit("shortcut", "toggle"); // closed and opened again
    await expect.poll(() => button("Microphone")?.disabled).toBe(false);
    expect(page()).not.toContain("is not set up yet");
  });

  it("turns on the voice that starts with the bar when it opens", async () => {
    vi.stubGlobal("ResizeObserver", class { observe(): void {} });
    app(platform, asked, (command) => {
      if (command === "voice_key") return { state: "ready", variables: [], demo: false };
      return command === "voice_models" ? { missingBytes: 0, problem: null } : undefined;
    });
    await open("bar");
    await expect.poll(() => asked).toContain("bar_listening");
    expect(asked).not.toContain("voice_on_open");
    await emit("shortcut", "toggle");
    await expect.poll(page).toContain("Starting cloud voice with Gemini");
  });
});

describe("on linux, where Cloud voice has no audio device yet", () => {
  let asked: string[];
  beforeEach(() => app("linux", (asked = [])));

  it("starts the picked voice from the microphone alone, and saves no choice, since none starts with the bar", async () => {
    vi.stubGlobal("ResizeObserver", class { observe(): void {} });
    app("linux", asked, (command) => {
      if (command === "voice_key") return { state: "ready", variables: [], demo: false };
      return command === "voice_models" ? { missingBytes: 0, problem: null } : undefined;
    });
    await open("bar");
    await expect.poll(() => asked).toContain("voice_models");
    await emit("shortcut", "toggle");
    await expect.poll(() => button("Microphone")?.title).toBe("Talk. Speech goes to Gemini");
    expect(asked).not.toContain("send_command");
    button("Microphone")?.click();
    await expect.poll(() => asked).toContain("send_command");
    expect(asked).not.toContain("keep_voice_on");
    expect(asked).not.toContain("voice_on_open");
  });
});

it("the bar listens to nothing until the picked voice was read", async () => {
  vi.stubGlobal("ResizeObserver", class { observe(): void {} });
  const asked: string[] = [];
  let answer: (source: string) => void = () => {};
  app("mac", asked, (command) => (command === "voice_in_use" ? new Promise((done) => (answer = done)) : undefined));
  await open("bar");
  await expect.poll(() => asked).toContain("bar_listening");
  await emit("shortcut", "toggle");
  await new Promise((done) => setTimeout(done, 50));
  expect([asked.includes("voice_start"), button("Microphone")?.disabled]).toEqual([false, true]);
  answer("dictation");
  await expect.poll(() => asked).toContain("voice_start");
});

it("a voice picked or ticked in Settings ends an earlier stop of the bar", async () => {
  vi.stubGlobal("ResizeObserver", class { observe(): void {} });
  sessionStorage.setItem("openskydive.micOff", "yes");
  const asked: string[] = [];
  app("windows", asked, (command) => {
    if (command === "voice_key") return { state: "ready", variables: [], demo: false };
    return command === "voice_models" ? { missingBytes: 0, problem: null } : undefined;
  });
  await open("bar");
  await expect.poll(() => asked).toContain("voice_models");
  await emit("shortcut", "toggle");
  await new Promise((done) => setTimeout(done, 50));
  expect(asked).not.toContain("send_command");
  await emit("shortcut", "toggle");
  await emit("voice-wanted", null);
  await emit("shortcut", "toggle");
  await expect.poll(() => asked).toContain("send_command");
});

it("tells Settings at once that no voice is on after the bar's page is loaded again, and when one is", async () => {
  vi.stubGlobal("ResizeObserver", class { observe(): void {} });
  const busy: unknown[] = [];
  app("linux", [], (command, args) => {
    if (command === "set_voice_busy") busy.push(args);
    if (command === "voice_key") return { state: "ready", variables: [], demo: false };
    return command === "voice_models" ? { missingBytes: 0, problem: null } : undefined;
  });
  await open("bar");
  await expect.poll(() => busy).toEqual([{ on: false }]);
  await emit("shortcut", "toggle");
  await expect.poll(() => button("Microphone")?.title).toBe("Talk. Speech goes to Gemini");
  button("Microphone")?.click();
  await expect.poll(() => busy).toEqual([{ on: false }, { on: true }]);
});

it("Settings tells the bar that a voice is wanted after a pick and after a tick, and after nothing else", async () => {
  const asked: string[] = [];
  app("mac", asked, (command) => {
    if (command === "voice_key") return { state: "ready", variables: [], demo: false };
    if (command === "voice_models") return { missingBytes: 0, problem: null };
    return command === "get_settings" ? { model: MODEL, voiceSource: "gemini", voiceOn: true, voicePictures: {}, privateMode: false } : undefined;
  });
  window.history.replaceState(null, "", "/?view=settings&pane=voice");
  document.body.innerHTML = '<div id="root"></div>';
  vi.resetModules();
  await import("../src/main");
  const box = (name: string): HTMLInputElement => document.querySelector(`input[name=${name}]`) as HTMLInputElement;
  const wanted = (): number => asked.filter((command) => command === "want_voice").length;
  await expect.poll(() => box("voiceOn")?.disabled).toBe(false);
  box("pictureTask").click();
  await expect.poll(() => asked).toContain("keep_voice_pictures");
  box("voiceOn").click();
  await expect.poll(() => asked).toContain("keep_voice_on");
  expect(wanted()).toBe(0);
  box("voiceOn").click();
  await expect.poll(wanted).toBe(1);
  const list = document.querySelector("select[name=voiceSource]") as HTMLSelectElement;
  list.value = "openai";
  list.dispatchEvent(new Event("change"));
  await expect.poll(wanted).toBe(2);
  expect(asked).toContain("choose_voice");
});

it("Settings opens on a locked Voice page while a voice is on, and unlocks as the bar says so", async () => {
  app("mac", [], (command) => {
    if (command === "voice_busy") return true;
    return command === "get_settings" ? { model: MODEL, voiceSource: "gemini", voiceOn: null, voicePictures: {}, privateMode: false } : undefined;
  });
  window.history.replaceState(null, "", "/?view=settings&pane=voice");
  document.body.innerHTML = '<div id="root"></div>';
  vi.resetModules();
  await import("../src/main");
  await expect.poll(page).toContain("Voice is on or a task runs");
  await emit("voice-busy", false);
  await expect.poll(page).not.toContain("Voice is on or a task runs");
});

describe.each(["mac", "windows", "linux"])("setup on %s", (platform) => {
  it.each([[true], [false]])("says how the microphone works, and starts no voice download (speech recognition: %s)", async (recognizes) => {
    const asked: string[] = [];
    app(platform, asked, (command) => (command === "voice_in_use" ? "dictation" : undefined));
    if (recognizes) vi.stubGlobal("webkitSpeechRecognition", class {});
    await open("welcome");
    if (platform !== "mac") await skipModel();
    await expect.poll(page).toContain("You're set");
    await expect.poll(() => page().includes("on this Mac")).toBe(platform === "mac");
    expect(page().includes("may send your audio to its maker")).toBe(platform !== "mac" && recognizes);
    expect(asked).not.toContain("voice_models");
    expect(asked).not.toContain("download_voice_models");
  });
});
