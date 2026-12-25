// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { createWelcomeView, STALE_MS, type Permissions, type WelcomeApi } from "../src/welcome/welcomeView";
import { DEMO_MODEL, type ModelRef } from "../src/core/modelRef";
import { PROVIDER_LIST } from "../src/core/providers";
import type { Platform } from "../src/core/shortcuts";
import type { KeyStatus, LocalModelStatus, Settings } from "../src/settings/api";
import type { TaskChoice } from "../src/settings/inUse";
import { onboardingCopy } from "../src/core/uiLocale";
import type { VoiceSource } from "../src/ui/voiceChecklist";
import { FakeVoiceSetup } from "./fakeVoiceSetup";
import type { ModelChange, ModelChoice } from "../src/settings/modelPicker";

const NONE: Permissions = { accessibility: false, screen: false };
const ALL: Permissions = { accessibility: true, screen: true };

class FakeApi implements WelcomeApi {
  voice: FakeVoiceSetup | null = null;
  dictation = true;
  streaming: WelcomeApi["streaming"] = null;
  picked = true;
  voicePicked = async (): Promise<VoiceSource | null> => (this.picked && this.voice !== null ? this.voice.source : null);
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
  confirmRisky = true;
  confirmAll = false;
  uiLanguage: "en" | "zh-CN" = "en";
  checkSetup = async (_online: boolean): Promise<LocalModelStatus[]> => [{ name: "model_reply", status: "ok", text: "answered", fix: null }];
  /** Another window saves settings. */
  settingsChanged = (): void => {};
  watchSettings = (changed: () => void): void => void (this.settingsChanged = changed);
  choice = async (): Promise<ModelChoice & TaskChoice & Partial<Pick<Settings, "pauseOnInput" | "confirmRisky" | "confirmAll" | "language">>> => ({
    model: this.inUse,
    customAddress: this.customAddress,
    taskModel: this.taskModel,
    privateMode: false,
    pauseOnInput: this.pauseOnInput,
    confirmRisky: this.confirmRisky,
    confirmAll: this.confirmAll,
    uiLanguage: this.uiLanguage,
  });
  keyStatus = async (provider: string): Promise<KeyStatus> => {
    const variable = PROVIDER_LIST.find((listed) => listed.id === provider)?.keyVariable ?? null;
    const source = variable === null ? null : this.inEnvironment.has(variable) ? "environment" : this.keyFound ? "keychain" : null;
    return { variable, found: variable === null || source !== null, source, addressFound: false };
  };
  storeKey = async (variable: string, key: string): Promise<void> => {
    this.stored.push([variable, key]);
    this.keyFound = true;
  };
  failSave = false;
  saveModel = async ({ model, customAddress }: ModelChange): Promise<void> => {
    if (this.failSave) throw new Error("The disk is full");
    this.inUse = model;
    if (customAddress !== undefined) this.customAddress = customAddress;
  };
  openShortcut = async (): Promise<string> => "Alt+Space";
  close = (openBar?: boolean): void => {
    this.closed = true;
    this.openedBar = openBar;
  };
}

/** A clock the test moves by hand. */
class FakeTimer {
  private tasks: { at: number; every: number | null; fn: () => void; live: boolean }[] = [];
  now = 0;
  every = (ms: number, fn: () => void): (() => void) => {
    const task = { at: this.now + ms, every: ms, fn, live: true };
    this.tasks.push(task);
    return () => void (task.live = false);
  };
  after = (ms: number, fn: () => void): void => void this.tasks.push({ at: this.now + ms, every: null, fn, live: true });
  async advance(ms: number): Promise<void> {
    const end = this.now + ms;
    for (;;) {
      const due = this.tasks.filter((t) => t.live && t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (due === undefined) break;
      this.now = due.at;
      if (due.every === null) due.live = false;
      else due.at += due.every;
      due.fn();
      await flush();
    }
    this.now = end;
  }
}

const flush = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0));

let root: HTMLElement;
let api: FakeApi;
let timer: FakeTimer;

beforeEach(() => {
  document.body.innerHTML = "";
  root = document.createElement("div");
  document.body.append(root);
  api = new FakeApi();
  timer = new FakeTimer();
});

const start = async (): Promise<void> => {
  await createWelcomeView(root, api, timer);
  await flush();
};
const title = (): string => root.querySelector("h1")?.textContent ?? "";
const button = (label: string): HTMLButtonElement => {
  const found = [...root.querySelectorAll("button")].find((b) => b.textContent === label);
  if (found === undefined) throw new Error(`no button ${label} in: ${root.textContent}`);
  return found;
};
const modelRow = (label = "Model ID"): HTMLElement =>
  [...root.querySelectorAll("label")].find((l) => l.querySelector(".label")?.textContent === label)!;
/** Opens the Connect page from the first one, on this provider. */
const connectToHere = async (provider: string): Promise<void> => {
  root.querySelector<HTMLInputElement>(`input[name=provider][value=${provider}]`)!.click();
  await flush();
};
const connectTo = async (provider: string): Promise<void> => {
  const own = ["ollama", "lmstudio"].includes(provider);
  root.querySelectorAll<HTMLButtonElement>(".start-card")[own ? 1 : 0]!.click();
  root.querySelector<HTMLInputElement>(`input[name=provider][value=${provider}]`)!.click();
  await flush();
};
const click = async (label: string): Promise<void> => {
  button(label).click();
  await flush();
};

const demoCard = async (): Promise<void> => {
  root.querySelectorAll<HTMLButtonElement>(".start-card")[2]!.click();
  await flush();
};
const START = "What should run your tasks?";
const CONNECT = "Connect a cloud model";

describe("the first page", () => {
  it("asks what runs the tasks, then connects it, then asks for the permissions", async () => {
    await start();
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual([START, "Step 1 of 5 · Choose"]);
    await connectTo("openai");
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual([CONNECT, "Step 2 of 5 · Connect"]);
    expect(root.querySelector(".progress")?.getAttribute("aria-label")).toBe("Step 2 of 5");
    expect([...root.querySelectorAll(".step-mark")].map((each) => each.className)).toEqual(["step-mark done", "step-mark on", "step-mark", "step-mark", "step-mark"]);
    root.querySelector<HTMLInputElement>("input[type=password]")!.value = "sk-test";
    await click("Connect");
    await click("Continue");
    expect(title()).toBe("Let openSkydive use your apps");
    await click("Not now");
    expect(title()).toBe("Let openSkydive see your screen");
  });

  it("leaves the model out on Not now, and goes back to the first page", async () => {
    await start();
    await click("Not now");
    expect(title()).toBe("Let openSkydive use your apps");
    await click("Back");
    expect(title()).toBe(START);
  });

  it("offers a cloud provider or a server of the person's own, and any address on both", async () => {
    await start();
    const offered = (): string[] => [...root.querySelectorAll<HTMLInputElement>("input[name=provider]")].map(({ value }) => value);
    await connectTo("openrouter");
    const cloud = offered();
    const names = (): (string | null | undefined)[] => [...root.querySelectorAll(".provider-chip")].map((each) => each.children[1]?.textContent);
    expect([title(), names().at(0), names().at(-1)]).toEqual([CONNECT, "OpenRouter", "Other provider"]);
    expect(button("Check again").closest<HTMLElement>("p")?.hidden).toBe(false);
    await click("Back");
    await connectTo("ollama");
    expect([title(), names().at(0), names().at(-1)]).toEqual(["Connect your own model", "Ollama", "Other server"]);
    // Ollama takes no key, so there is none to look for.
    expect(button("Check again").closest<HTMLElement>("p")?.hidden).toBe(true);
    const own = offered();
    expect([cloud, own]).toEqual([["openrouter", "anthropic", "openai", "google", "deepseek", "custom"], ["ollama", "lmstudio", "custom"]]);
    expect(new Set([...cloud, ...own])).toEqual(new Set(PROVIDER_LIST.map(({ id }) => id)));
  });

  it("says who gets the screen content", async () => {
    await start();
    const goes = (): string => root.querySelector("[data-part=goes-to]")?.textContent ?? "";
    await connectTo("google");
    expect(goes()).toBe("Tasks and screen content go to Google.");
    await connectToHere("custom");
    expect(goes()).toBe("Tasks and screen content go to the server at this address.");
  });

  it("starts at the provider in use, and at the first one on the other route", async () => {
    api.inUse = { provider: "lmstudio", model: "" };
    api.platform = () => "windows";
    await start();
    const cards = root.querySelectorAll<HTMLButtonElement>(".start-card");
    cards[1]!.click();
    const picked = (): string => root.querySelector<HTMLInputElement>("input[name=provider]:checked")!.value;
    expect(picked()).toBe("lmstudio");
    await click("Back");
    root.querySelectorAll<HTMLButtonElement>(".start-card")[0]!.click();
    expect(picked()).toBe("openrouter");
  });

  it("reads only the picked provider's key on a Mac, where each one can bring up a keychain prompt", async () => {
    await start();
    const read = new Set<string>();
    const status = api.keyStatus;
    api.keyStatus = async (provider) => (read.add(provider), status(provider));
    await connectTo("openrouter");
    expect([...read]).toEqual(["openrouter"]);
  });

  it("connects a real model after Demo, and asks for the permissions then", async () => {
    api.inUse = DEMO_MODEL;
    await start();
    expect(root.textContent).toContain("Step 1 of 2");
    await connectTo("ollama");
    expect(root.textContent).toContain("Step 2 of 5");
    await click("Connect");
    await click("Continue");
    expect([api.inUse.provider, title()]).toEqual(["ollama", "Let openSkydive use your apps"]);
  });

  it("stays on Demo when its Connect page is left", async () => {
    api.inUse = DEMO_MODEL;
    await start();
    await connectTo("openai");
    await click("Not now");
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("Demo is on");
  });

  it("offers Demo where the helper is not set up", async () => {
    api.inUse = DEMO_MODEL;
    api.failCheck = true;
    await start();
    expect(title()).toBe(START);
    // A real model needs both permissions, which could not be read.
    await connectTo("ollama");
    await click("Connect");
    await click("Continue");
    await click("Not now");
    await click("Not now");
    expect(root.textContent).toContain("until it has Accessibility and Screen Recording.");
  });

  it("forgets a failed connection once Demo is picked", async () => {
    api.platform = () => "windows";
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null }];
    await start();
    await connectTo("ollama");
    await click("Connect");
    await click("Back");
    await demoCard();
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual(["You're set", "Step 2 of 2 · Ready"]);
  });

  it("closes without the bar where the connection failed, and leads with the first thing that is missing", async () => {
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null }];
    api.granted = { ...ALL };
    await start();
    await click("Not now");
    expect(button("Set up model").classList.contains("primary")).toBe(true);
    await click("Set up model");
    await connectTo("ollama");
    await click("Connect");
    await click("Not now");
    await click("Not now");
    expect([api.closed, api.openedBar]).toEqual([true, false]);
    api.granted = { ...NONE };
    api.inUse = { provider: "openai", model: "m" };
    await start();
    while (title() !== "Almost set") await click("Not now");
    expect([button("Finish permissions"), button("Set up model")].map((each) => each.classList.contains("primary"))).toEqual([true, false]);
  });

  it("asks again what runs the tasks when a failed connection was left through the first page", async () => {
    api.platform = () => "windows";
    api.keyFound = true;
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null }];
    await start();
    expect([...root.querySelectorAll("button")].map(({ textContent }) => textContent)).not.toContain("Back");
    await connectTo("openai");
    await click("Connect");
    await click("Not now");
    await click("Set up model");
    expect(title()).toBe(CONNECT);
    await click("Back");
    await click("Not now");
    await click("Set up model");
    expect(title()).toBe(START);
  });
});

describe("welcome", () => {

  describe("the permission pages", () => {
  beforeEach(() => void (api.keyFound = true));

  it("names the helper to turn on, since that is what System Settings lists", async () => {
    await start();
    expect(root.textContent).toContain("Jiuwen CUA");
    // It is the first page here, so there is none to go back to.
    expect([...root.querySelectorAll("button")].map(({ textContent }) => textContent)).not.toContain("Back");
  });

  it("opens System Settings with the guide", async () => {
    await start();
    await click("Open System Settings");
    expect(api.guides).toBe(1);
  });

  it("moves on by itself once the permission is turned on", async () => {
    await start();
    expect(root.textContent).toContain("Waiting for Accessibility");
    api.granted.accessibility = true;
    await timer.advance(1000);
    expect(root.textContent).toContain("Done");
    await timer.advance(600);
    expect(title()).toBe("Let openSkydive see your screen");
  });

  it("offers a reset when the permission still does not arrive", async () => {
    await start();
    expect(root.textContent).not.toContain("Reset and ask again");
    await timer.advance(STALE_MS);
    expect(root.textContent).toContain("another copy of Jiuwen CUA");
    button("Reset and ask again");
  });

  it("does not offer a reset once the permission arrives", async () => {
    await start();
    api.granted.accessibility = true;
    await timer.advance(1000);
    await timer.advance(STALE_MS);
    expect(title()).toBe("Let openSkydive see your screen");
    expect(root.textContent).not.toContain("Reset and ask again");
  });

  it("resets the permission of its own page and opens System Settings again", async () => {
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(api.resets).toEqual(["accessibility"]);
    expect(api.guides).toBe(1);
    expect(root.textContent).toContain("Drag Jiuwen CUA from the guide into the list, then turn it on");
    expect(root.textContent).toContain("Waiting for Accessibility");
  });

  it("does not offer a reset on a page whose permission arrived as the wait ran out", async () => {
    await start();
    await timer.advance(STALE_MS - 1000);
    api.granted.accessibility = true;
    await timer.advance(1000);
    expect(root.textContent).toContain("Done");
    expect(root.textContent).not.toContain("Reset and ask again");
  });

  it("resets Screen Recording on its page", async () => {
    api.granted = { accessibility: true, screen: false };
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(api.resets).toEqual(["screen"]);
  });

  it("disables the reset button while the reset runs", async () => {
    let finish: () => void = () => {};
    api.resetPermission = () => new Promise<void>((resolve) => (finish = resolve));
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(button("Reset and ask again").disabled).toBe(true);
    finish();
    await flush();
    expect(button("Reset and ask again").disabled).toBe(false);
  });

  it("says why when the reset fails", async () => {
    api.failReset = true;
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(root.querySelector("[role=alert]")?.textContent).toContain("Failed to reset Accessibility");
    expect(api.guides).toBe(0);
  });

  it("still moves on after a reset once the permission is turned on", async () => {
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    api.granted.accessibility = true;
    await timer.advance(1000);
    await timer.advance(600);
    expect(title()).toBe("Let openSkydive see your screen");
  });
  });

  it("stops checking once it has left the permission pages", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    let checks = 0;
    const permissions = api.permissions;
    api.permissions = async () => (checks++, permissions());
    await start();
    const before = checks;
    await timer.advance(5000);
    expect(checks).toBe(before);
  });

  it("skips what is already in place", async () => {
    api.granted = { accessibility: true, screen: false };
    api.keyFound = true;
    await start();
    expect(title()).toBe("Let openSkydive see your screen");
    expect(root.textContent).toContain("Step 1 of 2");
  });

  it("skips the model when its key is already found, for example in the shell", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    await start();
    expect(title()).toBe("You're set");
  });

  it("saves the pasted key and the model, tests them in the same press, then moves on", async () => {
    api.granted = { ...ALL };
    const asked: boolean[] = [];
    const check = api.checkSetup;
    api.checkSetup = async (online) => (asked.push(online), check(online));
    await start();
    await connectTo("openai");
    modelRow().querySelector("input")!.value = "some-model";
    root.querySelector<HTMLInputElement>("input[type=password]")!.value = "  sk-test  ";
    expect(root.textContent).toContain("sends the model one short request. A provider may charge for it.");
    await click("Connect");
    expect(api.stored).toEqual([["OPENAI_API_KEY", "sk-test"]]);
    expect(api.inUse).toEqual({ provider: "openai", model: "some-model" });
    expect(asked).toEqual([true]);
    expect(root.textContent).toContain("Connection verified. openai/some-model replied.");
    expect([button("Connect").hidden, button("Not now").hidden, document.activeElement]).toEqual([true, true, button("Continue")]);
    await click("Continue");
    expect(title()).toBe("You're set");
  });

  it("stays on the page while no key is given, and names the model as missing when skipped", async () => {
    api.granted = { ...ALL };
    await start();
    await connectTo("openrouter");
    await click("Connect");
    expect([title(), root.textContent?.includes("Paste your OpenRouter key.")]).toEqual([CONNECT, true]);
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(root.textContent).toContain("until it has a model");
  });

  it("skips the model when the one in use needs no key", async () => {
    api.granted = { ...ALL };
    api.inUse = { provider: "ollama", model: "qwen3-vl" };
    await start();
    expect(title()).toBe("You're set");
  });

  it("asks for a custom server's address, and keeps it when Demo is chosen", async () => {
    api.granted = { ...ALL };
    api.inUse = { provider: "custom", model: "my-model" };
    api.keyFound = true;
    await start();
    expect(title()).toBe(START);
    api.customAddress = "https://my-server/v1";
    await start();
    expect(title()).toBe("You're set");
    api.inUse = { provider: "openai", model: "some-model" };
    api.keyFound = false;
    await start();
    await demoCard();
    expect(api.customAddress).toBe("https://my-server/v1");
  });

  it("says why Demo could not be chosen", async () => {
    api.granted = { ...ALL };
    api.failSave = true;
    await start();
    await demoCard();
    expect(root.textContent).toContain("The disk is full");
    expect(title()).toBe(START);
    expect([...root.querySelectorAll("button")].some(({ disabled }) => disabled)).toBe(false);
  });

  it("shows the shortcut that opens the bar, and closes on Start", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    await start();
    expect(root.textContent).toContain("⌥Space");
    await click("Start");
    expect(api.closed).toBe(true);
  });

  it("says what is still missing when a step was skipped", async () => {
    api.granted = { accessibility: true, screen: false };
    api.keyFound = true;
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(root.textContent).toContain("Screen Recording");
    expect(root.textContent).toContain("Permissions and key");
  });

  const inUse = (): string => root.querySelector("[data-part=in-use]")?.textContent ?? "";

  it.each(["mac", "windows"] as const)("says on the last page on %s that Streaming still runs the tasks after a local model was saved", async (platform) => {
    api.platform = () => platform;
    api.granted = ALL;
    api.taskModel = "gemini-live";
    api.voice = new FakeVoiceSetup();
    api.voice.source = "gemini";
    await start();
    await connectTo("ollama");
    await click("Connect");
    await click("Continue");
    await click("Not now");
    expect(api.inUse).toEqual({ provider: "ollama", model: "qwen3.5:9b" });
    expect(inUse()).toBe("Your tasks are set to run on Streaming: Google gets your request, window text and screenshots. Your voice is set to Gemini.");
  });

  it.each([
    [true, " Your voice is set to dictation."],
    [false, ""],
  ])("names no cloud voice on Linux (dictation there: %s)", async (dictates, said) => {
    api.platform = () => "linux";
    api.keyFound = true;
    api.dictation = dictates;
    await start();
    await click("Not now");
    expect(inUse()).toBe(`Your tasks are set to run on openrouter/anthropic/claude-haiku-5.5.${said}`);
  });

  it("follows what Settings changes while the last page is open, and reads nothing before it is", async () => {
    api.granted = ALL;
    api.keyFound = true;
    api.voice = new FakeVoiceSetup();
    let reads = 0;
    const choice = api.choice;
    api.choice = async () => ((reads += 1), choice());
    await start();
    const atStart = reads;
    api.settingsChanged();
    await flush();
    expect(reads).toBe(atStart);
    await click("Not now");
    expect(inUse()).toContain("anthropic/claude-haiku-5.5. Your voice is set to dictation.");
    api.taskModel = "gemini-live";
    api.voice.source = "gemini";
    api.settingsChanged();
    await flush();
    expect(inUse()).toBe("Your tasks are set to run on Streaming: Google gets your request, window text and screenshots. Your voice is set to Gemini.");
  });

  it.each(["mac", "windows"] as const)("says on the last page on %s which model runs the tasks, and names none while it is missing", async (platform) => {
    api.platform = () => platform;
    api.granted = ALL;
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(inUse()).toBe("");
    api.keyFound = true;
    api.dictation = false;
    await start();
    if (platform === "windows") await click("Not now");
    expect(title()).toBe(platform === "mac" ? "You're set" : "How it works");
    expect(inUse()).toBe("Your tasks are set to run on openrouter/anthropic/claude-haiku-5.5.");
  });

  it("explains when the agent is not set up yet", async () => {
    api.failCheck = true;
    await start();
    expect(root.textContent).toContain("scripts/start.sh");
  });

  it("offers Demo on the first page and needs no permissions or key after picking it", async () => {
    await start();
    expect(root.textContent).toContain("No model runs");
    expect(root.textContent).toContain("nothing is clicked");
    await demoCard();
    expect(api.inUse).toEqual(DEMO_MODEL);
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("Step 2 of 2");
    expect(root.textContent).not.toContain("can't act");
  });

  it("skips the permissions when Demo is already chosen", async () => {
    api.inUse = DEMO_MODEL;
    await start();
    await click("Not now");
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("Demo");
  });

  it("asks only for the model on Windows", async () => {
    api.platform = () => "windows";
    await start();
    expect(title()).toBe(START);
    expect(root.textContent).toContain("Step 1 of 3");
  });
});

describe.each(["windows", "linux"] as const)("setup on %s", (platform) => {
  const state = (provider: string): string =>
    root.querySelector(`input[name=provider][value=${provider}]`)?.closest("label")?.querySelector(".hint")?.textContent ?? "";
  const pick = connectToHere;
  const key = (): HTMLInputElement => root.querySelector("input[type=password]") as HTMLInputElement;
  beforeEach(() => (api.platform = () => platform as "windows"));

  it("shows the model pages and the instructions even when the key is found", async () => {
    api.keyFound = true;
    await start();
    expect(title()).toBe(START);
    await connectTo("openrouter");
    await click("Connect");
    await click("Continue");
    expect(title()).toBe("How it works");
    expect(api.stored).toEqual([]);
    expect(root.textContent).toContain("twice to stop it");
  });

  it("says where each key was found, and never asks for permissions", async () => {
    api.permissions = async () => Promise.reject(new Error("asked"));
    api.inEnvironment.add("OPENAI_API_KEY");
    await start();
    await connectTo("openai");
    expect([state("openai"), state("anthropic"), state("custom")]).toEqual(["Key found", "", ""]);
    expect(root.textContent).toContain("OPENAI_API_KEY is set on this computer and wins over a saved key.");
    api.keyFound = true;
    await start();
    await connectTo("anthropic");
    expect([state("openai"), state("anthropic")]).toEqual(["Key found", "Key found"]);
    expect(root.textContent).toContain("Saved in the system keychain.");
  });

  it("replaces a saved key, and takes none where a variable would win over it", async () => {
    api.keyFound = true;
    api.inEnvironment.add("OPENAI_API_KEY");
    await start();
    await connectTo("openai");
    expect([key().disabled, key().placeholder]).toEqual([true, "Using OPENAI_API_KEY"]);
    await pick("openrouter");
    expect(key().disabled).toBe(false);
    key().value = "sk-new";
    await click("Connect");
    expect(api.stored).toEqual([["OPENROUTER_API_KEY", "sk-new"]]);
  });

  it("finds a variable that was set while the app runs, and keeps the typed model", async () => {
    await start();
    await connectTo("openrouter");
    const model = root.querySelector<HTMLInputElement>("input[type=text]:not([hidden])")!;
    expect(state("openrouter")).toBe("");
    const typed = modelRow().querySelector("input")!;
    typed.value = "typed/model";
    api.setNow = ["OPENROUTER_API_KEY"];
    await click("Check again");
    await flush();
    expect(model.isConnected).toBe(true);
    expect([state("openrouter"), key().disabled, typed.value]).toEqual(["Key found", true, "typed/model"]);
    await click("Not now");
    expect(title()).toBe("How it works");
  });

  it("keeps the list when the variables cannot be read again", async () => {
    api.recheckKeys = async () => Promise.reject(new Error("no answer"));
    await start();
    await connectTo("openrouter");
    await click("Check again");
    await flush();
    expect([state("openrouter"), button("Check again").disabled]).toEqual(["", false]);
  });

  it("names a missing model, and goes back to it", async () => {
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(root.textContent).toContain("Setup and keys");
    expect(root.textContent).toContain("until it has a model");
    await click("Back");
    expect(title()).toBe(START);
  });

  it("opens each page at its top, also after the one before was scrolled down", async () => {
    await start();
    document.documentElement.scrollTop = 139;
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(document.documentElement.scrollTop).toBe(0);
  });

  it("offers a real model again after Demo", async () => {
    api.inUse = DEMO_MODEL;
    await start();
    expect(title()).toBe(START);
    await click("Not now");
    expect(root.textContent).toContain("Demo is on");
  });

  it("says that Linux has no Cloud voice, and only there", async () => {
    api.keyFound = true;
    api.voice = platform === "linux" ? null : new FakeVoiceSetup();
    await start();
    await click("Not now");
    if (platform === "windows") await click("Not now");
    expect(root.textContent?.includes("not available on Linux")).toBe(platform === "linux");
  });
});

describe("what the voice step says of Streaming", () => {
  it.each(["en", "zh-CN"] as const)("does not call it faster (%s)", (locale) => {
    const { streamingTitle, streamingAbout } = onboardingCopy(locale);
    expect(streamingTitle + streamingAbout).toContain("Streaming");
    expect(streamingTitle + streamingAbout).not.toMatch(/fast|quick|更快|快速/i);
  });
});

describe("Streaming on the voice step", () => {
  let voice: FakeVoiceSetup;
  let kept: [string, boolean][];
  const pick = async (value: string): Promise<void> => {
    (root.querySelector(`input[value=${value}]`) as HTMLInputElement).click();
    await flush();
  };
  const open = async (on = false): Promise<void> => {
    api.streaming = { chosen: async () => on, choose: async (source, now) => void kept.push([source, now]) };
    await start();
    await click("Not now");
  };
  beforeEach(() => {
    kept = [];
    api.platform = () => "windows";
    api.keyFound = true;
    voice = api.voice = new FakeVoiceSetup();
    voice.missing = { missingBytes: 0, problem: null };
  });

  it("needs the Gemini key, says what Google gets, and keeps voice and tasks together", async () => {
    await open();
    await pick("streaming");
    expect(voice.asked).toEqual(["gemini"]);
    expect(root.textContent).toContain("window text and screenshots");
    expect(root.querySelector<HTMLElement>("select")?.hidden).toBe(true);
    expect(button("Save and continue").disabled).toBe(true);
    await click("Use this key");
    await click("Save and continue");
    expect(kept).toEqual([["gemini", true]]);
    expect(title()).toBe("How it works");
  });

  it("starts on Streaming when it is in use, and turns it off with another choice", async () => {
    await open(true);
    expect(root.querySelector<HTMLInputElement>("input[name=voice]:checked")?.value).toBe("streaming");
    await pick("dictation");
    await click("Save and continue");
    expect(kept).toEqual([["dictation", false]]);
  });

  it("is not offered where setup leaves it to Settings", async () => {
    api.streaming = null;
    await start();
    await click("Not now");
    expect(root.textContent).not.toContain("Streaming (experimental)");
  });
});

describe("the voice step", () => {
  const pick = async (value: string): Promise<void> => {
    (root.querySelector(`input[value=${value}]`) as HTMLInputElement).click();
    await flush();
  };
  const chosen = (): string | undefined => root.querySelector<HTMLInputElement>("input[name=voice]:checked")?.value;
  let voice: FakeVoiceSetup;
  beforeEach(() => {
    api.granted = { ...ALL };
    api.keyFound = true;
    voice = api.voice = new FakeVoiceSetup();
  });

  it.each(["gpt-live", "asr-chat"] as const)("keeps %s when reopening Setup", async (source) => {
    voice.source = source;
    await start();
    expect(chosen()).toBeUndefined();
    await click("Not now");
    expect(voice.source).toBe(source);
  });

  it("starts on dictation, with nothing to set up, looked for or billed", async () => {
    await start();
    expect(title()).toBe("Choose how you talk");
    expect([voice.asked, chosen()]).toEqual([[], "dictation"]);
    await click("Save and continue");
    expect([voice.source, title()]).toEqual(["dictation", "You're set"]);
  });

  it("offers typing where the computer has no dictation, and keeps cloud voice off", async () => {
    api.dictation = false;
    await start();
    expect(chosen()).toBe("dictation");
    expect(root.textContent).toContain("TypingThis computer has no dictation. Free.");
    expect(root.textContent).not.toContain("speech recognition");
    await click("Save and continue");
    expect([voice.source, title()]).toEqual(["dictation", "You're set"]);
  });

  it("keeps a cloud voice once its key and models are there", async () => {
    await start();
    await pick("cloud");
    expect(button("Save and continue").disabled).toBe(true);
    await click("Use this key");
    button("Download").click();
    voice.finish();
    await flush();
    expect(button("Save and continue").disabled).toBe(false);
    await click("Save and continue");
    expect([voice.source, title()]).toEqual(["gemini", "You're set"]);
  });

  it("waits for the checks before it keeps a cloud voice", async () => {
    const answer = voice.holdKey();
    voice.missing = { missingBytes: 0, problem: null };
    voice.keys["gemini"] = { state: "ready", variables: ["GEMINI_API_KEY"], demo: false };
    await start();
    await pick("cloud");
    expect(button("Save and continue").disabled).toBe(true);
    answer();
    await flush();
    expect(button("Save and continue").disabled).toBe(false);
  });

  it("does not put the kept voice over one picked before it was read", async () => {
    let read: (kept: "gemini") => void = () => {};
    voice.chosen = () => new Promise((done) => (read = done));
    await start();
    await pick("cloud");
    await pick("dictation");
    read("gemini");
    await flush();
    expect(chosen()).toBe("dictation");
  });

  it("comes after the permissions, and says who turns speech into text on each system", async () => {
    api.granted = { accessibility: false, screen: true };
    await start();
    api.granted = { ...ALL };
    await timer.advance(5000);
    expect(title()).toBe("Choose how you talk");
    expect(root.textContent).toContain("on this Mac");
    api.platform = () => "windows";
    await start();
    await click("Not now");
    expect(root.textContent).toContain("may send your audio");
  });

  it("keeps a choice once, however often the button is clicked", async () => {
    let kept = 0;
    voice.choose = () => new Promise(() => void kept++);
    await start();
    button("Save and continue").click();
    button("Save and continue").click();
    expect(kept).toBe(1);
  });

  it("checks the provider that is picked and says who gets the speech", async () => {
    await start();
    await pick("cloud");
    const list = root.querySelector("select") as HTMLSelectElement;
    list.value = "openai";
    list.dispatchEvent(new Event("change"));
    await flush();
    expect(voice.asked).toEqual(["gemini", "openai"]);
    expect(root.textContent).toContain("When you turn it on, your speech goes to OpenAI");
    list.value = "gemini";
    list.dispatchEvent(new Event("change"));
    expect(root.textContent).toContain("Gemini listens whenever you open the bar, and gets your speech");
  });

  it("can go back to dictation while something is missing", async () => {
    await start();
    await pick("cloud");
    await pick("dictation");
    expect(button("Save and continue").disabled).toBe(false);
  });

  it("changes nothing on Not now, and shows an earlier choice when opened again", async () => {
    voice.source = "openai";
    await start();
    expect([chosen(), (root.querySelector("select") as HTMLSelectElement).value]).toEqual(["cloud", "openai"]);
    await click("Not now");
    expect([voice.source, title()]).toEqual(["openai", "You're set"]);
  });

  /** As in the core: with no voice picked, Gemini is the voice once its key is stored. */
  let wanted = 0;
  const unpicked = (): void => {
    [wanted, api.picked] = [0, false];
    const { choose, storeKey } = voice;
    voice.keys["gemini"] = { state: "missing", variables: ["GEMINI_API_KEY"], demo: false };
    voice.keys["openai"] = { state: "missing", variables: ["OPENAI_API_KEY"], demo: false };
    voice.missing = { missingBytes: 0, problem: null };
    voice.choose = async (source) => {
      wanted++;
      await choose(source);
      api.picked = true;
    };
    voice.keepDictation = async () => {
      voice.source = "dictation";
      api.picked = true;
    };
    voice.storeKey = async (variable, key) => {
      await storeKey(variable, key);
      if (!api.picked && variable === "GEMINI_API_KEY") voice.source = "gemini";
    };
  };
  const pickProvider = async (provider: string): Promise<void> => {
    const list = root.querySelector("select") as HTMLSelectElement;
    list.value = provider;
    list.dispatchEvent(new Event("change"));
    await flush();
  };
  const pasteKey = async (): Promise<void> => {
    (root.querySelector("input[type=password]") as HTMLInputElement).value = "fake-gemini-key";
    await click("Save key");
  };

  it.each([["dictation"], ["cloud"]])("keeps a pasted key and leaves the voice as it was on Not now, with %s selected", async (selected) => {
    unpicked();
    await start();
    await pick("cloud");
    await pasteKey();
    expect(root.textContent).toContain("Cloud voice is ready");
    expect([voice.source, wanted]).toEqual(["dictation", 0]); // a pasted key ends no stop: nobody asked for a voice
    await pick(selected);
    await click("Not now");
    expect([voice.stored, voice.source]).toEqual([[["GEMINI_API_KEY", "fake-gemini-key"]], "dictation"]);
  });

  it("keeps the voice with a pasted key on Save and continue", async () => {
    unpicked();
    await start();
    await pick("cloud");
    await pasteKey();
    await click("Save and continue");
    expect([voice.source, title()]).toEqual(["gemini", "You're set"]);
  });

  it("leaves the voice as it was on Not now after Use this key", async () => {
    voice.missing = { missingBytes: 0, problem: null };
    await start();
    await pick("cloud");
    await click("Use this key");
    expect(button("Save and continue").disabled).toBe(false);
    await pick("dictation");
    await click("Not now");
    expect(voice.source).toBe("dictation");
  });

  it("asks for each provider's key on its own, and leaves another cloud voice in use on Not now", async () => {
    unpicked();
    await voice.choose("openrouter");
    await start();
    for (const provider of ["openai", "gemini"]) {
      await pickProvider(provider);
      expect(button("Save and continue").disabled).toBe(true);
      await pasteKey();
      expect(button("Save and continue").disabled).toBe(false);
    }
    await click("Not now");
    expect(voice.source).toBe("openrouter");
  });

  it("picks no voice when another provider's key was saved, so a later Gemini key still counts", async () => {
    unpicked();
    await start();
    await pick("cloud");
    await pickProvider("openai");
    await pasteKey();
    await pick("dictation");
    await click("Not now");
    expect([voice.stored, voice.source, api.picked]).toEqual([[["OPENAI_API_KEY", "fake-gemini-key"]], "dictation", false]);
  });

  it("keeps Dictation that was selected on Not now where only a key had made Gemini the voice", async () => {
    unpicked();
    voice.source = "gemini"; // its key was saved with a Google model on the page before
    await start();
    expect(chosen()).toBe("cloud");
    await pick("dictation");
    await click("Not now");
    expect([voice.source, api.picked, title()]).toEqual(["dictation", true, "You're set"]);
  });

  it("leaves Gemini on Not now where Dictation was not selected, or Gemini had been picked", async () => {
    unpicked();
    voice.source = "gemini";
    await start();
    await click("Not now");
    expect([voice.source, api.picked]).toEqual(["gemini", false]);
    await start();
    await pick("dictation");
    await pick("cloud");
    await click("Not now");
    expect([voice.source, api.picked]).toEqual(["gemini", false]);
    api.picked = true;
    await start();
    await pick("dictation");
    await click("Not now");
    expect(voice.source).toBe("gemini");
  });

  it("says why Dictation could not be kept on Not now, and moves on once however often it is clicked", async () => {
    unpicked();
    voice.source = "gemini";
    await start();
    await pick("dictation");
    voice.refuse = "The disk is full";
    await click("Not now");
    expect([title(), root.querySelector("[role=alert]")?.textContent]).toEqual(["Choose how you talk", "The disk is full"]);
    voice.refuse = null;
    button("Not now").click();
    expect(button("Not now").disabled).toBe(true);
    await flush();
    expect([voice.source, title()]).toEqual(["dictation", "You're set"]);
  });

  it("says why a key could not be stored, and does not take it as given", async () => {
    unpicked();
    await start();
    await pick("cloud");
    voice.refuse = "The keychain is locked";
    await pasteKey();
    expect(root.querySelector(".voice-error")?.textContent).toBe("The keychain is locked");
    expect([voice.stored, button("Save and continue").disabled]).toEqual([[], true]);
  });

  it("says why a choice could not be kept, and stays", async () => {
    voice.refuse = "The disk is full";
    await start();
    await click("Save and continue");
    expect([title(), root.querySelector("[role=alert]")?.textContent]).toEqual(["Choose how you talk", "The disk is full"]);
    expect(button("Save and continue").disabled).toBe(false);
  });

  it("is left out after Demo is picked", async () => {
    api.keyFound = false;
    await start();
    await demoCard();
    expect(title()).toBe("You're set");
  });
});

describe("getting started polish", () => {
  it("labels each step clearly, lets Mac users go back to skipped steps, and skips already-granted permissions", async () => {
    await start();
    await click("Not now");
    expect(root.textContent).toContain("Step 3 of 5 · Accessibility");
    // Grant Accessibility: wizard auto-advances to Screen Recording.
    api.granted.accessibility = true;
    await timer.advance(1600);
    expect(title()).toBe("Let openSkydive see your screen");
    expect(root.textContent).toContain("Step 4 of 5 · Screen Recording");
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(root.textContent).toContain("Step 5 of 5 · Ready");
    await click("Back");
    expect(title()).toBe("Let openSkydive see your screen");
    // Accessibility is granted, so Back leads past it.
    await click("Back");
    expect(title()).toBe(START);
  });

  it("opens the bar when clicking Start, and shows quick-start safety tips on Mac", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    await start();
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("In Act mode, moving your mouse or typing pauses it");
    expect(root.textContent).toContain("in Background mode, only during steps that take over input");
    expect(root.textContent).toContain("best effort");
    expect(root.textContent).toContain("Dry run or Guide");
    await click("Start");
    expect(api.closed).toBe(true);
    expect(api.openedBar).toBe(true);
  });

  it("matches Mac safety tips to disabled pauseOnInput, disabled confirmRisky, and confirmAll", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    api.pauseOnInput = false;
    api.confirmRisky = false;
    await start();
    const tips = (): string => root.querySelector("[data-part=mac-tips]")?.textContent ?? "";
    expect(tips()).toContain("Esc twice to stop");
    expect(tips()).toContain("Pause on mouse or keyboard is off");
    expect(tips()).not.toContain("moving your mouse or typing pauses it");
    expect(tips()).toContain("Risky-step confirmations are off");
    expect(tips()).not.toContain("Tries to ask before risky steps");
    api.confirmAll = true;
    api.settingsChanged();
    await flush();
    expect(tips()).toContain("Asks before every click or keystroke");
  });

  it("does not request opening the bar when closing the setup error screen", async () => {
    api.failCheck = true;
    await start();
    await click("Close");
    expect(api.closed).toBe(true);
    expect(api.openedBar).toBeUndefined();
  });

  it("keeps polling Screen Recording and hides Back when Accessibility is granted while on Screen Recording", async () => {
    api.keyFound = true;
    await start();
    await click("Not now");
    expect(title()).toBe("Let openSkydive see your screen");
    const backBtn = button("Back");
    api.granted.accessibility = true;
    await timer.advance(1100);
    // Back is now ineligible and hidden/disabled; even if triggered, polling must keep running.
    expect(backBtn.hidden || backBtn.disabled).toBe(true);
    backBtn.click();
    await flush();
    api.granted.screen = true;
    await timer.advance(3000);
    expect(title()).toBe("You're set");
  });

  it("locks navigation while voice save is pending and ignores stale completions after leaving the page", async () => {
    api.granted = { ...ALL };
    api.keyFound = false;
    const voice = (api.voice = new FakeVoiceSetup());
    let finishSave: () => void = () => {};
    voice.choose = () => new Promise<void>((resolve) => (finishSave = resolve));
    await start();
    await click("Not now");
    expect(title()).toBe("Choose how you talk");
    const backBtn = button("Back");
    const skipBtn = button("Not now");
    const saveBtn = button("Save and continue");
    saveBtn.click();
    expect([saveBtn.disabled, skipBtn.disabled, backBtn.disabled]).toEqual([true, true, true]);
    backBtn.click();
    await flush();
    expect(title()).toBe("Choose how you talk");
    finishSave();
    await flush();
    expect(title()).toBe("Almost set");
  });

  it("restores Save, Not now and Back when voice save fails", async () => {
    api.granted = { ...ALL };
    api.keyFound = false;
    const voice = (api.voice = new FakeVoiceSetup());
    let failSave: (error: Error) => void = () => {};
    voice.choose = () => new Promise<void>((_, reject) => (failSave = reject));
    await start();
    await click("Not now");
    const backBtn = button("Back");
    const skipBtn = button("Not now");
    const saveBtn = button("Save and continue");
    saveBtn.click();
    expect([saveBtn.disabled, skipBtn.disabled, backBtn.disabled]).toEqual([true, true, true]);
    failSave(new Error("Save failed"));
    await flush();
    expect([saveBtn.disabled, skipBtn.disabled, backBtn.disabled]).toEqual([false, false, false]);
    expect(root.querySelector("[role=alert]")?.textContent).toBe("Save failed");
    await click("Back");
    expect(title()).toBe(START);
  });

  it.each(["windows", "linux"] as const)("matches %s safety summary to disabled pauseOnInput, disabled confirmRisky, and confirmAll", async (platform) => {
    api.platform = () => platform;
    api.pauseOnInput = false;
    api.confirmRisky = false;
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    const how = (): string => root.querySelector(".how")?.textContent ?? "";
    expect(how()).toContain("Esc twice to stop it");
    expect(how()).toContain("Pause on mouse or keyboard is off");
    expect(how()).not.toContain("Use them yourself, and it pauses");
    expect(how()).not.toContain("moving your mouse or typing pauses it");
    expect(how()).toContain("Risky-step confirmations are off");
    expect(how()).not.toContain("asks before steps that look risky");
    api.confirmAll = true;
    api.settingsChanged();
    await flush();
    expect(how()).toContain("Asks before every click or keystroke");
  });

  it("locks voice radios, provider picker and checklist during pending save so displayed selection matches submitted value", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    const voice = (api.voice = new FakeVoiceSetup());
    const submitted: VoiceSource[] = [];
    let finishSave: () => void = () => {};
    voice.choose = (source) => {
      submitted.push(source);
      return new Promise<void>((resolve) => (finishSave = resolve));
    };
    await start();
    expect(title()).toBe("Choose how you talk");
    const cloudRadio = root.querySelector<HTMLInputElement>("input[name=voice][value=cloud]")!;
    const dictRadio = root.querySelector<HTMLInputElement>("input[name=voice][value=dictation]")!;
    const providerSelect = root.querySelector<HTMLSelectElement>("select[aria-label='Voice provider']")!;
    button("Save and continue").click();
    // Entire voice section is locked while save is in flight.
    expect(cloudRadio.matches(":disabled")).toBe(true);
    expect(dictRadio.matches(":disabled")).toBe(true);
    expect(providerSelect.matches(":disabled")).toBe(true);
    cloudRadio.click();
    await flush();
    expect(dictRadio.checked).toBe(true);
    expect(cloudRadio.checked).toBe(false);
    expect(submitted).toEqual(["dictation"]);
    finishSave();
    await flush();
    expect(title()).toBe("You're set");
  });

  it("restores voice controls after a failed voice save so the user can change selection", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    const voice = (api.voice = new FakeVoiceSetup());
    let failSave: (error: Error) => void = () => {};
    voice.choose = () => new Promise<void>((_, reject) => (failSave = reject));
    await start();
    const cloudRadio = root.querySelector<HTMLInputElement>("input[name=voice][value=cloud]")!;
    button("Save and continue").click();
    expect(cloudRadio.matches(":disabled")).toBe(true);
    failSave(new Error("Keychain busy"));
    await flush();
    expect(cloudRadio.matches(":disabled")).toBe(false);
    cloudRadio.click();
    await flush();
    expect(cloudRadio.checked).toBe(true);
  });

  it("highlights the recommended choice on the voice page", async () => {
    api.granted = { ...ALL };
    api.voice = new FakeVoiceSetup();
    await start();
    await click("Not now");
    expect(title()).toBe("Choose how you talk");
    expect(root.querySelector("[data-part=voice-optional-note]")?.textContent).toContain("Live cloud voice is optional");
    expect(root.querySelector(".recommended-badge")?.textContent).toBe("Recommended");
  });

  const verdict = (): string => root.querySelector("[data-part=verify-status]")?.textContent ?? "";
  const retype = (text: string): void => {
    const box = modelRow().querySelector("input")!;
    box.value = text;
    box.dispatchEvent(new Event("input", { bubbles: true }));
  };

  it("says why a connection failed, keeps what was typed, and connects on a second try", async () => {
    let rows: LocalModelStatus[] = [
      { name: "model", status: "ok", text: "Model: ollama/bad-model", fix: null },
      { name: "model_reply", status: "missing", text: "Model bad-model not found (404)", fix: "Check model ID" },
    ];
    api.platform = () => "windows";
    api.checkSetup = async () => rows;
    await start();
    await connectTo("ollama");
    retype("bad-model");
    await click("Connect");
    expect(verdict()).toBe("Connection check failed for ollama/bad-model. Edit your fields above and try again.");
    expect(root.querySelector("[data-part=verify-status]")?.className).toBe("warn");
    expect(root.textContent).toContain("Check the model ID, endpoint and model access.");
    expect(root.textContent).not.toContain("Model: ollama/bad-model");
    expect([modelRow().querySelector("input")!.value, button("Continue").hidden]).toEqual(["bad-model", true]);
    button("Try again");
    // A skipped request never counts as an answer.
    rows = [{ name: "model_reply", status: "warn", text: "Model reply: not tried until the model and its key are set", fix: null }];
    await click("Try again");
    expect([verdict().startsWith("Connection not tested"), button("Continue").hidden]).toEqual([true, true]);
    retype("qwen3.5:9b");
    expect(root.querySelector<HTMLElement>("[data-part=model-verify]")?.hidden).toBe(true);
    rows = [
      { name: "model_reply", status: "ok", text: "Model reply: ollama/qwen3.5:9b answered", fix: null },
      { name: "microphone", status: "warn", text: "Check microphone access in system settings.", fix: null },
    ];
    await click("Connect");
    expect(verdict()).toBe("Connection verified. ollama/qwen3.5:9b replied.");
    expect(root.querySelector("[data-part=verify-status]")?.className).toBe("ok");
    expect(root.textContent).toContain("Check microphone access in system settings.");
    await click("Continue");
    expect(title()).toBe("How it works");
    expect(root.textContent).toContain("Connection verified. ollama/qwen3.5:9b replied.");
  });

  it("forgets a failed test once another model is saved, and says on the last page what is known of the model", async () => {
    api.platform = () => "windows";
    api.keyFound = true;
    let answer: (rows: LocalModelStatus[]) => void = () => {};
    let check = async (): Promise<LocalModelStatus[]> => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null }];
    api.checkSetup = () => check();
    await start();
    await connectTo("openai");
    await click("Connect");
    check = () => new Promise<LocalModelStatus[]>((resolve) => (answer = resolve));
    await connectToHere("anthropic");
    await click("Connect");
    await click("Not now");
    answer([]);
    expect(root.querySelector("h1")?.nextElementSibling?.textContent).toBe("anthropic/claude-haiku-5-5 saved. Connection not tested.");
    expect(root.textContent).not.toContain("failed the connection check");
  });

  it("says nothing of a connection where there is no model, and in Demo", async () => {
    api.platform = () => "windows";
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(root.textContent).not.toMatch(/Connection (not tested|verified)/);
    api.inUse = DEMO_MODEL;
    await start();
    await click("Not now");
    expect(root.textContent).toContain("Demo is on");
    expect(root.textContent).not.toMatch(/Connection (not tested|verified)/);
  });

  it("takes Continue away once a connected model is changed", async () => {
    api.platform = () => "windows";
    await start();
    await connectTo("ollama");
    await click("Connect");
    expect(button("Continue").hidden).toBe(false);
    retype("another:1b");
    expect([button("Continue").hidden, button("Connect").hidden, button("Not now").hidden]).toEqual([true, false, false]);
  });

  it("says when another model runs the tasks than the one connected", async () => {
    api.platform = () => "windows";
    api.taskModel = "gemini-live";
    await start();
    await connectTo("ollama");
    await click("Connect");
    const note = root.querySelector<HTMLElement>("[data-part=active-task-model-note]")!;
    expect(note.hidden).toBe(false);
    expect(note.textContent).toContain("tasks currently run on Streaming, not ollama/qwen3.5:9b");
  });

  it("shows no answer for a model that was changed, or a page that was left, meanwhile", async () => {
    api.platform = () => "windows";
    let answer: (rows: LocalModelStatus[]) => void = () => {};
    api.checkSetup = () => new Promise<LocalModelStatus[]>((resolve) => (answer = resolve));
    await start();
    await connectTo("ollama");
    await click("Connect");
    const box = root.querySelector<HTMLElement>("[data-part=model-verify]")!;
    expect([verdict(), box.hidden, button("Connect").disabled]).toEqual(["ollama/qwen3.5:9b saved. Testing the connection…", false, true]);
    retype("qwen3.5:14b");
    expect([box.hidden, button("Connect").disabled]).toEqual([true, false]);
    answer([{ status: "missing", text: "Stale error", fix: null }]);
    await flush();
    expect([box.hidden, root.textContent?.includes("Stale error")]).toEqual([true, false]);
    await click("Connect");
    await click("Not now");
    answer([{ name: "model_reply", status: "missing", text: "Late error", fix: null }]);
    await flush();
    expect(title()).toBe("How it works");
  });

  it("offers direct fix actions on Almost set for missing model, permissions, and Demo fallback", async () => {
    await start();
    await click("Not now");
    await click("Not now");
    await click("Not now");
    expect(title()).toBe("Almost set");
    // Finish permissions jumps straight to Accessibility.
    await click("Finish permissions");
    expect(title()).toBe("Let openSkydive use your apps");
    await click("Not now");
    await click("Not now");
    await click("Set up model");
    expect(title()).toBe(START);
    await click("Not now");
    await click("Not now");
    await click("Not now");
    // Try Demo first saves DEMO_MODEL and renders You're set.
    await click("Try Demo first");
    expect(api.inUse).toEqual(DEMO_MODEL);
    expect(title()).toBe("You're set");
  });

  it("locks sibling Almost set buttons while Try Demo first is saving and restores them on failure", async () => {
    api.platform = () => "windows";
    let failDemo: (err: Error) => void = () => {};
    api.saveModel = () => new Promise<void>((_, reject) => (failDemo = reject));
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    const setupBtn = button("Set up model");
    const demoBtn = button("Try Demo first");
    const startBtn = button("Start");
    demoBtn.click();
    expect([setupBtn.disabled, demoBtn.disabled, startBtn.disabled]).toEqual([true, true, true]);
    failDemo(new Error("Disk full"));
    await flush();
    expect([setupBtn.disabled, demoBtn.disabled, startBtn.disabled]).toEqual([false, false, false]);
    expect(root.querySelector("[role=alert]")?.textContent).toBe("Disk full");
  });

  it("renders Simplified Chinese copy across Welcome when uiLanguage is zh-CN", async () => {
    api.platform = () => "windows";
    api.uiLanguage = "zh-CN";
    api.voice = new FakeVoiceSetup();
    await start();
    expect(title()).toBe("用什么来执行任务？");
    expect(root.textContent).toContain("第 1/4 步 · 选择");
    await connectTo("openai");
    expect(title()).toBe("连接云端模型");
    expect(root.textContent).toContain("重新检查");
    await click("暂时跳过");
    expect(title()).toBe("选择交互方式");
    expect(root.querySelector(".recommended-badge")?.textContent).toBe("推荐");
    await click("暂时跳过");
    expect(title()).toBe("还差一步即可运行");
    expect(button("去配置模型")).toBeDefined();
    expect(button("先试 Demo")).toBeDefined();
  });
});

it("Windows zh-CN keeps a failed connection visible through Not now until a successful retry", async () => {
  api.platform = () => "windows";
  api.uiLanguage = "zh-CN";
  let ok = false;
  api.checkSetup = async (online) => online
    ? [{ name: "model_reply", status: ok ? "ok" : "missing", text: ok ? "OK" : "Model not found (404)", fix: null }]
    : [];
  await start();
  await connectTo("ollama");
  modelRow("模型 ID").querySelector("input")!.value = "bad-model";
  await click("连接");
  expect(root.textContent).toContain("请检查模型 ID");
  await click("暂时跳过");
  expect(root.textContent).not.toContain("准备就绪");
  expect(root.textContent).toContain("连接验证失败");
  await click("去配置模型");
  await click("暂时跳过");
  expect(root.textContent).toContain("连接验证失败");
  await click("去配置模型");
  ok = true;
  await click("连接");
  expect(root.textContent).not.toContain("请检查模型 ID");
  await click("继续");
  expect(root.textContent).toContain("连接已验证");
  expect(root.textContent).not.toContain("连接验证失败");
});

it("says that a model is saved and not tested where the check could not run", async () => {
  api.platform = () => "windows";
  api.keyFound = true;
  api.checkSetup = async () => { throw new Error("Stop voice and tasks, and leave Demo and Private mode before testing connections."); };
  await start();
  await connectTo("openrouter");
  await click("Connect");
  expect(root.querySelector("[data-part=verify-status]")?.textContent).toBe("openrouter/anthropic/claude-haiku-5.5 saved. Connection not tested.");
  expect(root.querySelector(".verify-rows")?.textContent).toContain("leave Demo and Private mode");
  await click("Not now");
  expect(root.textContent).toContain("saved. Connection not tested.");
});
