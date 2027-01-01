// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { STALE_MS } from "../src/welcome/permissionsPage";
import { createWelcomeView } from "../src/welcome/welcomeView";
import { DEMO_MODEL } from "../src/core/modelRef";
import { PROVIDER_LIST } from "../src/core/providers";
import type { LocalModelStatus } from "../src/settings/api";
import { ALL, FakeWelcomeApi as FakeApi, NONE } from "./fakeWelcomeApi";
import { FakeVoiceSetup } from "./fakeVoiceSetup";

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
const PERMISSIONS = "Let openSkydive see and click";

describe("the first page", () => {
  it("asks what runs the tasks, then connects it, then asks for the permissions", async () => {
    await start();
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual([START, "Step 1 of 4 · Choose"]);
    await connectTo("openai");
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual([CONNECT, "Step 2 of 4 · Connect"]);
    expect(root.querySelector(".progress")?.getAttribute("aria-label")).toBe("Step 2 of 4");
    expect([...root.querySelectorAll(".step-mark")].map((each) => each.className)).toEqual(["step-mark done", "step-mark on", "step-mark", "step-mark"]);
    root.querySelector<HTMLInputElement>("input[type=password]")!.value = "sk-test";
    await click("Connect");
    await click("Continue");
    expect(title()).toBe(PERMISSIONS);
  });

  it("leaves the model out on Not now, and goes back to the first page", async () => {
    await start();
    await click("Not now");
    expect(title()).toBe("Let openSkydive see and click");
    await click("Back");
    expect(title()).toBe(START);
  });

  it("offers a cloud provider or a server of the person's own, and any address on both", async () => {
    await start();
    const offered = (): string[] => [...root.querySelectorAll<HTMLInputElement>("input[name=provider]:enabled")].map(({ value }) => value);
    await connectTo("openrouter");
    const cloud = offered();
    const names = (): (string | null | undefined)[] => [...root.querySelectorAll(".provider-chip")].map((each) => each.children[1]?.textContent);
    expect([title(), names().at(0), names().at(5)]).toEqual([CONNECT, "OpenRouter", "Other provider"]);
    expect(button("Check again").closest<HTMLElement>("p")?.hidden).toBe(false);
    await click("Back");
    await connectTo("ollama");
    expect([title(), names().at(0), names().at(-1)]).toEqual(["Connect your own model", "Ollama", "Other server"]);
    // Ollama takes no key, so there is none to look for.
    expect(button("Check again").closest<HTMLElement>("p")?.hidden).toBe(true);
    const own = offered();
    expect([cloud, own]).toEqual([["openrouter", "anthropic", "openai", "google", "deepseek", "custom", "chatgpt"], ["ollama", "lmstudio", "custom"]]);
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
    const read = new Set<string>();
    const status = api.keyStatus;
    api.keyStatus = async (provider) => (read.add(provider), status(provider));
    await start();
    await connectTo("openrouter");
    expect([...read]).toEqual(["openrouter"]);
  });

  it("connects a real model after Demo, and asks for the permissions then", async () => {
    api.inUse = DEMO_MODEL;
    await start();
    expect(root.textContent).toContain("Step 1 of 2");
    await connectTo("ollama");
    expect(root.textContent).toContain("Step 2 of 4");
    await click("Connect");
    await click("Continue");
    expect([api.inUse.provider, title()]).toEqual(["ollama", "Let openSkydive see and click"]);
  });

  it("asks for the ChatGPT sign-in first, and says what Connect uses of the plan after it", async () => {
    await start();
    await connectTo("chatgpt");
    const shown = (label: string): boolean => button(label).closest("[hidden]") === null;
    const note = (): string => root.querySelector("[data-part=connect-note]")!.textContent!;
    expect([shown("Connect"), note(), button("Continue with ChatGPT").className]).toEqual([false, "", "btn primary"]);
    await click("Continue with ChatGPT");
    expect([shown("Connect"), note()]).toEqual([true, expect.stringContaining("uses a little of your plan")]);
    root.querySelector<HTMLInputElement>("input[name=provider][value=openrouter]")!.click();
    expect([shown("Connect"), note()]).toEqual([true, expect.stringContaining("A provider may charge for it")]);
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
    expect(root.textContent).toContain("until it has Accessibility and Screen Recording.");
  });

  it("forgets a failed connection once Demo is picked", async () => {
    api.platform = () => "windows";
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null, tested: true }];
    await start();
    await connectTo("ollama");
    await click("Connect");
    await click("Back");
    await demoCard();
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual(["You're set", "Step 2 of 2 · Ready"]);
  });

  it("closes without the bar where the connection failed, and leads with the first thing that is missing", async () => {
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null, tested: true }];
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
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null, tested: true }];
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

  const rows = (): (string | null)[] => [...root.querySelectorAll("[data-permission]")].map((each) => each.lastElementChild!.textContent);
  const allow = async (permission: "accessibility" | "screen"): Promise<void> => {
    api.granted[permission] = true;
    await timer.advance(1000);
  };

  it("lists both, opens System Settings for the one that is off, and moves on by itself once both are on", async () => {
    await start();
    expect(rows()).toEqual(["Open System Settings", "Next"]);
    expect(root.textContent).toContain("Waiting for Accessibility");
    await allow("accessibility");
    expect(rows()).toEqual(["On", "Open System Settings"]);
    expect(root.textContent).toContain("Waiting for Screen Recording");
    await allow("screen");
    expect(rows()).toEqual(["On", "On"]);
    expect(root.textContent).toContain("Done");
    await timer.advance(600);
    expect(title()).toBe("You're set");
  });

  it("asks for Accessibility again where only Screen Recording is on", async () => {
    api.granted.screen = true;
    await start();
    expect(rows()).toEqual(["Open System Settings", "On"]);
  });

  it("says why the guide could not open, or the permissions could not be read, until they can be", async () => {
    await start();
    api.openGuide = async () => Promise.reject(new Error("The helper is missing"));
    await click("Open System Settings");
    const alert = (): string => [...root.querySelectorAll(".welcome > .alert")].map((each) => each.textContent).join("");
    expect(alert()).toBe("The helper is missing");
    await timer.advance(3000);
    expect(alert()).toBe("The helper is missing");
    api.openGuide = async () => {};
    await click("Open System Settings");
    expect(alert()).toBe("");
    api.failCheck = true;
    await timer.advance(1000);
    expect(alert()).toContain("scripts/start.sh");
    api.failCheck = false;
    await timer.advance(1000);
    expect(alert()).toBe("");
  });

  it("offers a reset when the permission still does not arrive", async () => {
    await start();
    expect(root.textContent).not.toContain("Reset and ask again");
    await timer.advance(STALE_MS);
    expect(root.textContent).toContain("another copy of Jiuwen CUA");
    button("Reset and ask again");
  });

  it("offers a reset for Screen Recording only after its own wait", async () => {
    await start();
    await timer.advance(5000);
    await allow("accessibility");
    // The wait for Screen Recording begins only now.
    await timer.advance(STALE_MS - 1000);
    expect(root.textContent).not.toContain("Reset and ask again");
    await timer.advance(1000);
    await click("Reset and ask again");
    expect(api.resets).toEqual(["screen"]);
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
    expect(rows()).toEqual(["On", "Open System Settings"]);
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
    await allow("accessibility");
    expect(rows()).toEqual(["On", "Open System Settings"]);
    expect(root.textContent).not.toContain("Reset and ask again");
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
    expect(title()).toBe(PERMISSIONS);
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
    await click("Open the panel");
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

  it("follows what Settings changes while the last page is open, and before it is only asks once for the language", async () => {
    api.granted = ALL;
    api.keyFound = true;
    api.voice = new FakeVoiceSetup();
    api.platform = () => "windows";
    let reads = 0;
    const choice = api.choice;
    api.choice = async () => ((reads += 1), choice());
    await start();
    const atStart = reads;
    api.settingsChanged();
    await flush();
    expect(reads).toBe(atStart + 1);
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
    expect(title()).toBe(platform === "mac" ? "You're set" : "You're set");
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

  it.each([
    [{ keys: "Alt+Space", instead: "Ctrl+Shift+Space" }, "Press Ctrl+Shift+Space", false],
    [{ keys: "Alt+Space", instead: null }, "Alt+Space does not open the bar. Another app may be using it.", true],
  ])("names a key that opens the bar, or says that none does: %j", async (trouble, said, alerts) => {
    api.openTrouble = trouble;
    api.keyFound = true;
    await start();
    await connectTo("openrouter");
    await click("Connect");
    await click("Continue");
    expect(root.textContent).toContain(said);
    expect([...root.querySelectorAll("[role=alert]")].some(({ textContent }) => textContent !== "")).toBe(alerts);
  });

  it("shows the model pages and the instructions even when the key is found", async () => {
    api.keyFound = true;
    await start();
    expect(title()).toBe(START);
    await connectTo("openrouter");
    await click("Connect");
    await click("Continue");
    expect(title()).toBe("You're set");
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
    expect(title()).toBe("You're set");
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
    expect(root.querySelector(".how")?.textContent).toContain("To change a key, open Setup and keys… from the tray icon.");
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
    api.voice = platform === "windows" ? new FakeVoiceSetup() : null;
    await start();
    await click("Not now");
    expect(root.textContent?.includes("not available on Linux")).toBe(platform === "linux");
  });
});

describe("the voice after setup", () => {
  let voice: FakeVoiceSetup;
  const giveKey = async (provider: string): Promise<void> => {
    await start();
    await connectTo(provider);
    root.querySelector<HTMLInputElement>("input[type=password]")!.value = "sk-test";
    await click("Connect");
  };
  beforeEach(() => {
    api.granted = { ...ALL };
    voice = api.voice = new FakeVoiceSetup();
    // As in the core: with no voice picked, Gemini is the voice once its key is stored.
    let picked = false;
    voice.keepDictation = async () => void (picked = true);
    const store = api.storeKey;
    api.storeKey = async (variable, key) => {
      await store(variable, key);
      if (variable === "GEMINI_API_KEY" && !picked) voice.source = "gemini";
    };
  });

  it("stays dictation when a Gemini key is given for tasks", async () => {
    await giveKey("google");
    await click("Continue");
    expect([api.stored, voice.source]).toEqual([[["GEMINI_API_KEY", "sk-test"]], "dictation"]);
    expect(root.textContent).toContain("Your voice is set to dictation.");
  });

  it("stays dictation when Google runs the tasks with a key from the environment", async () => {
    api.inEnvironment.add("GEMINI_API_KEY");
    let kept = 0;
    voice.keepDictation = async () => void kept++;
    await start();
    await connectTo("google");
    await click("Connect");
    expect([api.inUse.provider, api.stored, kept]).toEqual(["google", [], 1]);
  });

  it("is described as what it is: dictation on this Mac, or Gemini that listens with the bar", async () => {
    api.keyFound = true;
    await start();
    const how = (): string => root.querySelector(".how")?.textContent ?? "";
    expect(how()).toContain("your speech becomes text on this Mac");
    expect(how()).not.toContain("listens whenever you open the bar");
    voice.source = "gemini";
    api.settingsChanged();
    await flush();
    expect(how()).not.toContain("on this Mac");
    expect(how()).toContain("If Gemini is your voice, it listens whenever you open the bar");
  });

  it.each([
    [true, false, "then say or type what to do."],
    [false, true, "then say or type what to do."],
    [false, false, "then type what to do."],
  ])("asks for speech only where there is a way to talk (cloud voice: %s, dictation: %s)", async (cloud, dictates, said) => {
    api.keyFound = true;
    api.voice = cloud ? voice : null;
    api.dictation = dictates;
    await start();
    expect(root.querySelector(".how li")?.textContent).toBe(`Press ⌥Space, ${said}`);
    expect([...root.querySelectorAll(".how li")].every((line) => line.textContent !== "")).toBe(true);
    expect(root.querySelector(".how")?.textContent).not.toContain("tray icon");
    expect(root.textContent?.includes("becomes text on this Mac")).toBe(dictates);
    expect(root.querySelector(".first-task")?.textContent).toContain("Open Calculator, calculate 12 × 7");
  });

  it("is not described while it cannot be read", async () => {
    api.keyFound = true;
    voice.chosen = async () => Promise.reject(new Error("no answer"));
    await start();
    expect(root.querySelector(".how")?.textContent).not.toMatch(/microphone|Gemini/);
    expect(root.textContent).toContain("Your tasks are set to run on");
  });

  it("stays the one picked before", async () => {
    voice.source = "openai";
    voice.keepDictation = async () => void (voice.source = "dictation");
    api.storeKey = async () => {};
    await giveKey("google");
    expect(voice.source).toBe("openai");
  });

  it("is not picked by another provider's key", async () => {
    let kept = 0;
    voice.keepDictation = async () => void kept++;
    await giveKey("openai");
    expect(kept).toBe(0);
  });

  it("stores no key where dictation could not be kept", async () => {
    voice.keepDictation = async () => Promise.reject(new Error("The disk is full"));
    await giveKey("google");
    expect([api.stored, title()]).toEqual([[], CONNECT]);
    expect(root.querySelector("[role=alert]")?.textContent).toContain("GEMINI_API_KEY");
  });
});

describe("getting started polish", () => {
  it("opens the bar when clicking Start, and shows quick-start safety tips on Mac", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    await start();
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("In Act mode, moving your mouse or typing pauses it");
    expect(root.textContent).toContain("in Background mode, only during steps that take over input");
    expect(root.textContent).toContain("pick Safe mode in Settings");
    expect(root.textContent).toContain("Dry run or Guide");
    await click("Open the panel");
    expect(api.closed).toBe(true);
    expect(api.openedBar).toBe(true);
  });

  it("matches Mac safety tips to disabled pauseOnInput, Normal mode, and confirmAll", async () => {
    api.granted = { ...ALL };
    api.keyFound = true;
    api.pauseOnInput = false;
    api.confirmRisky = false;
    await start();
    const tips = (): string => root.querySelector(".how")?.textContent ?? "";
    expect(tips()).toContain("Esc twice to stop");
    expect(tips()).toContain("Pause on mouse or keyboard is off");
    expect(tips()).not.toContain("moving your mouse or typing pauses it");
    expect(tips()).toContain("Does what you asked without asking again");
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

  it.each(["windows", "linux"] as const)("matches %s safety summary to disabled pauseOnInput, Normal mode, and confirmAll", async (platform) => {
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
    expect(how()).toContain("Does what you asked without asking again");
    expect(how()).not.toContain("asks before steps that look risky");
    api.confirmAll = true;
    api.settingsChanged();
    await flush();
    expect(how()).toContain("Asks before every click or keystroke");
  });

  const verdict = (): string => root.querySelector("[data-part=verify-status]")?.textContent ?? "";
  const retype = (text: string): void => {
    const box = modelRow().querySelector("input")!;
    box.value = text;
    box.dispatchEvent(new Event("input", { bubbles: true }));
  };

  it("says why a connection failed, keeps what was typed, and connects on a second try", async () => {
    let rows: LocalModelStatus[] = [
      { name: "model", status: "ok", text: "Model: ollama/bad-model", fix: null, tested: true },
      { name: "model_reply", status: "missing", text: "Model bad-model not found (404)", fix: "Check model ID", tested: true },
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
    rows = [{ name: "model_reply", status: "warn", text: "Model reply: not tried until the model and its key are set", fix: null, tested: false }];
    await click("Try again");
    expect([verdict().startsWith("Connection not tested"), button("Continue").hidden]).toEqual([true, true]);
    retype("qwen3.5:9b");
    expect(root.querySelector<HTMLElement>("[data-part=model-verify]")?.hidden).toBe(true);
    rows = [
      { name: "model_reply", status: "ok", text: "Model reply: ollama/qwen3.5:9b answered", fix: null, tested: true },
      { name: "microphone", status: "warn", text: "Check microphone access in system settings.", fix: null, tested: true },
    ];
    await click("Connect");
    expect(verdict()).toBe("Connection verified. ollama/qwen3.5:9b replied.");
    expect(root.querySelector("[data-part=verify-status]")?.className).toBe("ok");
    expect(root.textContent).toContain("Check microphone access in system settings.");
    await click("Continue");
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("Connection verified. ollama/qwen3.5:9b replied.");
  });

  it("forgets a failed test once another model is saved, and says on the last page what is known of the model", async () => {
    api.platform = () => "windows";
    api.keyFound = true;
    let answer: (rows: LocalModelStatus[]) => void = () => {};
    let check = async (): Promise<LocalModelStatus[]> => [{ name: "model_reply", status: "missing", text: "HTTP 401", fix: null, tested: true }];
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

  it("offers no download when it is the agent's runtime that is not found", async () => {
    api.keyFound = true;
    api.checkSetup = async () => [{ name: "agent_runtime", status: "missing", text: "Agent runtime: not found or not working at /x/python3", fix: null, tested: true }];
    api.platform = () => "windows";
    await start();
    await connectTo("ollama");
    await click("Connect");
    expect(root.querySelector(".verify-rows")?.textContent).toContain("/x/python3");
    expect(root.querySelector(".verify-rows code")).toBeNull();
  });

  it("gives the command that downloads a model Ollama does not have", async () => {
    let provider = "ollama";
    api.keyFound = true;
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "Model reply: HTTP 404: model not found", fix: null, tested: true }];
    api.platform = () => "windows";
    await start();
    await connectTo(provider);
    await click("Connect");
    expect(root.querySelector(".verify-rows code")?.textContent).toBe("ollama pull qwen3.5:9b");
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "connection refused", fix: null, tested: true }];
    await start();
    await connectTo(provider);
    await click("Connect");
    expect(root.querySelector(".verify-rows code")).toBeNull();
    api.checkSetup = async () => [{ name: "model_reply", status: "missing", text: "Model reply: HTTP 404: model not found", fix: null, tested: true }];
    await start();
    await connectTo(provider);
    await click("Back");
    provider = "openai";
    await connectTo(provider);
    await click("Connect");
    expect(root.querySelector(".verify-rows code")).toBeNull();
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
    answer([{ status: "missing", text: "Stale error", fix: null, tested: true }]);
    await flush();
    expect([box.hidden, root.textContent?.includes("Stale error")]).toEqual([true, false]);
    await click("Connect");
    await click("Not now");
    answer([{ name: "model_reply", status: "missing", text: "Late error", fix: null, tested: true }]);
    await flush();
    expect(title()).toBe("You're set");
  });

  it("offers direct fix actions on Almost set for missing model, permissions, and Demo fallback", async () => {
    await start();
    await click("Not now");
    await click("Not now");
    expect([title(), root.querySelector(".progress")?.textContent]).toEqual(["Almost set", "Step 4 of 4 · Ready"]);
    expect(root.textContent).toContain("until it has Accessibility, Screen Recording, and a model");
    expect(root.textContent).not.toContain("A first task to try");
    await click("Finish permissions");
    expect(title()).toBe(PERMISSIONS);
    await click("Back");
    expect(title()).toBe(START);
    await click("Not now");
    await click("Not now");
    await click("Set up model");
    expect(title()).toBe(START);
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
    const startBtn = button("Open the panel");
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
    await start();
    expect(title()).toBe("用什么来执行任务？");
    expect(root.textContent).toContain("第 1/3 步 · 选择");
    await connectTo("openai");
    expect(title()).toBe("连接云端模型");
    expect(root.textContent).toContain("重新检查");
    await click("暂时跳过");
    expect(title()).toBe("还差一步即可运行");
    expect(button("去配置模型")).toBeDefined();
    expect(button("先试演示模式")).toBeDefined();
  });
});

it("Windows zh-CN keeps a failed connection visible through Not now until a successful retry", async () => {
  api.platform = () => "windows";
  api.uiLanguage = "zh-CN";
  let ok = false;
  api.checkSetup = async (online) => online
    ? [{ name: "model_reply", status: ok ? "ok" : "missing", text: ok ? "OK" : "Model not found (404)", fix: null, tested: true }]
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

describe("a key that the provider refused", () => {
  const answer = (code: string): LocalModelStatus => ({ name: "model_reply", status: "missing", text: { text: "Model reply: E1", say: { code: "core.setup.reply.failed", values: { reason: { text: "E1", say: { code, values: {} } } } } }, fix: null, tested: true });
  const key = (): HTMLInputElement => root.querySelector<HTMLInputElement>("input[type=password]")!;
  const box = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=model-verify]")!;
  const said = (): string[] => [...root.querySelectorAll(".key-error")].map((each) => each.textContent ?? "");
  let rows: LocalModelStatus[];
  let checks: number;
  beforeEach(() => void (Element.prototype.scrollIntoView = () => {})); // jsdom has no layout, so it has none
  const connect = async (...first: LocalModelStatus[]): Promise<void> => {
    [rows, checks] = [first, 0];
    Object.assign(api, { granted: { ...ALL }, checkSetup: async () => (checks++, rows), storeKey: async () => void (api.keyFound = true) });
    await start();
    await connectTo("anthropic");
    key().value = "sk-test";
    await click("Connect");
  };

  it.each(["failed.keyRefused", "failed.keyRefusedMac"])("is said at its field, which gets the keyboard, until it is changed: %s", async (code) => {
    await connect({ name: "model", status: "ok", text: "fine", fix: null, tested: true }, answer(code));
    expect([said(), key().getAttribute("aria-invalid"), document.activeElement === key(), box().hidden]).toEqual([["Anthropic refused this key. Paste a new one."], "true", true, true]);
    expect(button("Try again").disabled).toBe(false);
    key().value = "sk-other";
    key().dispatchEvent(new Event("input", { bubbles: true }));
    expect([said(), key().hasAttribute("aria-invalid"), button("Connect").disabled]).toEqual([[], false, false]);
  });

  it("names a server of the person's own as the app does", async () => {
    Object.assign(api, { granted: { ...ALL }, checkSetup: async () => [answer("failed.keyRefused")], storeKey: async () => void (api.keyFound = true) });
    await start();
    await connectTo("custom");
    modelRow().querySelector("input")!.value = "m1";
    modelRow("Address").querySelector("input")!.value = "https://a.test/v1";
    key().value = "sk-test";
    await click("Connect");
    expect(said()).toEqual(["Custom server refused this key. Paste a new one."]);
  });

  it("is said again after the next try, once", async () => {
    await connect(answer("failed.keyRefused"));
    await click("Try again");
    expect([checks, said()]).toEqual([2, ["Anthropic refused this key. Paste a new one."]]);
  });

  it("leaves the box to every other failure, also beside a refused key", async () => {
    await connect(answer("failed.keyRefused"), answer("failed.noCredits"));
    expect([said(), box().hidden]).toEqual([[], false]);
  });

  const computer = (name: string, status: LocalModelStatus["status"]): LocalModelStatus => ({ name, status, text: name, fix: null, tested: true });
  it.each([
    ["a Mac that has given no permission yet", [computer("accessibility_permission", "missing"), computer("screen_recording_permission", "missing")]],
    ["a Mac whose permissions cannot be read", [computer("permissions", "warn")]],
  ])("is said at its field on %s", async (_, about) => {
    await connect(...about, answer("failed.keyRefused"));
    expect([said(), box().hidden]).toEqual([["Anthropic refused this key. Paste a new one."], true]);
  });

  it.each(["desktop_session", "linux_packages"])("is said at its field, with what else this computer lacks in the box: %s", async (name) => {
    const shown: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element) { shown.push(this); }; // jsdom has no layout, so it has none
    await connect(computer(name, "missing"), computer("accessibility_permission", "missing"), answer("failed.keyRefused"));
    expect([said(), document.activeElement === key()]).toEqual([["Anthropic refused this key. Paste a new one."], true]);
    expect([box().hidden, [...box().querySelectorAll("p:not([hidden])")].map((each) => each.textContent)]).toEqual([false, [name]]);
    expect(shown).toEqual([box()]);
    rows = [answer("failed.noCredits")];
    await click("Try again");
    expect([said(), box().textContent?.includes("Connection check failed"), box().querySelector("[data-part=verify-status]")?.hasAttribute("hidden")]).toEqual([[], true, false]);
  });

  it("has what else this computer lacks read aloud, in a region that is on the page before the answer", async () => {
    let answers = (_: LocalModelStatus[]): void => {};
    const checkSetup = (): Promise<LocalModelStatus[]> => new Promise((resolve) => void (answers = resolve));
    Object.assign(api, { granted: { ...ALL }, checkSetup, storeKey: async () => void (api.keyFound = true) });
    await start();
    await connectTo("anthropic");
    key().value = "sk-test";
    await click("Connect");
    const region = box().querySelector(".verify-rows")!;
    expect([box().hidden, region.getAttribute("role"), region.textContent]).toEqual([false, "status", ""]);
    answers([computer("linux_packages", "missing"), answer("failed.keyRefused")]);
    await flush();
    expect([box().contains(region), region.textContent]).toEqual([true, "linux_packages"]);
  });

  it("leaves out what the test says of another model that runs the tasks, until the next test", async () => {
    api.taskModel = "gemini-live";
    const note = (): boolean => root.querySelector("[data-part=active-task-model-note]")!.hasAttribute("hidden");
    await connect(computer("linux_packages", "missing"), answer("failed.keyRefused"));
    expect([box().hidden, note()]).toEqual([false, true]);
    rows = [answer("failed.noCredits")];
    await click("Try again");
    expect(note()).toBe(false);
  });

  it.each([
    ["alone", []],
    ["beside another failure of the model", [answer("failed.noCredits")]],
  ])("leaves the box to a computer that is not ready where no key was refused: %s", async (_, about) => {
    await connect(computer("desktop_session", "missing"), ...about);
    expect([said(), box().hidden, box().textContent?.includes("desktop_session")]).toEqual([[], false, true]);
  });

  it("leaves the box to an agent that does not start, also beside a refused key", async () => {
    await connect(computer("agent_runtime", "missing"), answer("failed.keyRefused"));
    expect([said(), box().hidden]).toEqual([[], false]);
  });

  it("is said in the box where there is no field for a key", async () => {
    Object.assign(api, { granted: { ...ALL }, checkSetup: async () => [answer("failed.keyRefused")] });
    await start();
    await connectTo("lmstudio");
    modelRow().querySelector("input")!.value = "m1";
    await click("Connect");
    expect([said(), box().hidden]).toEqual([[], false]);
  });

  it("is said in the box where the key is from the environment, which wins over a pasted one", async () => {
    Object.assign(api, { granted: { ...ALL }, checkSetup: async () => [answer("failed.keyRefused")] });
    api.inEnvironment.add("ANTHROPIC_API_KEY");
    await start();
    await connectTo("anthropic");
    await click("Connect");
    expect([key().disabled, said(), box().hidden]).toEqual([true, [], false]);
  });

  it("goes once the model answers", async () => {
    await connect(answer("failed.keyRefused"));
    rows = [{ name: "model_reply", status: "ok", text: "fine", fix: null, tested: true }];
    await click("Try again");
    expect([said(), key().hasAttribute("aria-invalid"), button("Continue").hidden]).toEqual([[], false, false]);
  });
});
