// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import type { ModelRef } from "../src/core/modelRef";
import { PROVIDER_LIST } from "../src/core/providers";
import type { KeyStatus } from "../src/settings/api";
import { FakeChatGPT } from "./fakeChatGPT";
import { changed, createModelPicker, isReady, type ModelChange, type ModelChoice, type ModelPickerApi } from "../src/settings/modelPicker";

const OPENROUTER: ModelRef = { provider: "openrouter", model: "anthropic/claude-haiku-5.5" };

class FakeApi implements ModelPickerApi {
  /** Every write in the order it happened. */
  writes: string[] = [];
  chatgpt = new FakeChatGPT();
  found = new Set<string>();
  addressFound = false;
  failStatus = false;
  failStore = false;
  failModel: string | null = null;
  openRepository = async (): Promise<void> => {};
  keyStatus: ModelPickerApi["keyStatus"] = async (provider) => {
    if (this.failStatus) throw new Error("unavailable");
    const variable = PROVIDER_LIST.find((listed) => listed.id === provider)?.keyVariable ?? null;
    const saved = variable !== null && this.found.has(variable);
    return { variable, found: variable === null || saved, source: saved ? "keychain" : null, addressFound: this.addressFound };
  };
  storeKey: ModelPickerApi["storeKey"] = async (variable, key) => {
    if (this.failStore) throw new Error(`backend said ${key}`);
    this.writes.push(`key ${variable}=${key}`);
    this.found.add(variable);
  };
  server: ModelChange["server"];
  saveModel = async ({ model, customAddress, server }: ModelChange): Promise<void> => {
    if (this.failModel !== null) throw new Error(this.failModel);
    this.server = server;
    this.writes.push(`model ${model.provider}/${model.model}${customAddress === undefined ? "" : ` at ${customAddress}`}`);
  };
  openKeyPage?: (provider: string) => Promise<void>;
}

let root: HTMLElement;
let api: FakeApi;
let saved: ModelChoice[];

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const open = async (model: ModelRef = OPENROUTER, customAddress: string | null = null): Promise<void> => {
  root.replaceChildren(createModelPicker(api, { locale: "en", inUse: { model, customAddress, serverAddresses: {} }, tasks: () => ({ model, taskModel: "configured", privateMode: false }), saveLabel: "Save", actions: [], saved: (choice) => void saved.push(choice) }));
  await flush();
};
const row = (label: string): HTMLElement | null =>
  [...root.querySelectorAll("label")].find((node) => node.querySelector(".label")?.textContent === label && !node.hidden) ?? null;
const control = (label: string): HTMLInputElement => {
  const found = row(label)?.querySelector<HTMLInputElement>("input, select");
  if (found === null || found === undefined) throw new Error(`no control ${label}`);
  return found;
};
const pick = async (provider: string): Promise<void> => {
  control("Provider").value = provider;
  control("Provider").dispatchEvent(new Event("change"));
  await flush();
};
const choice = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=model-choice]")!;
const radio = (value: string): HTMLInputElement => choice().querySelector<HTMLInputElement>(`input[value=${value}]`)!;
/** Which of the two is picked, and whether the box for a typed ID shows. */
const choiceShown = (): [string | undefined, boolean] => [
  choice().querySelector<HTMLInputElement>("input:checked")?.value,
  !control("Model ID").closest(".field-row")!.classList.contains("folded"),
];
const save = async (): Promise<void> => {
  root.querySelector<HTMLButtonElement>("button[type=submit]")!.click();
  await flush();
};
const alert = (): string => root.querySelector("[role=alert]")?.textContent ?? "";

beforeEach(() => {
  document.body.innerHTML = '<main id="root"></main>';
  root = document.getElementById("root") as HTMLElement;
  api = new FakeApi();
  saved = [];
});

describe("model picker", () => {
  it("offers every listed provider by name", async () => {
    await open();
    const options = [...root.querySelectorAll("option:enabled")].map((option) => [(option as HTMLOptionElement).value, option.textContent]);
    expect(options).toEqual(PROVIDER_LIST.map((provider) => [provider.id, provider.name]));
  });

  it.each(PROVIDER_LIST.map((provider) => [provider.id, provider] as const))("saves a model from %s", async (id, provider) => {
    api.chatgpt.now = api.chatgpt.signedIn;
    await open();
    await pick(id);
    control("Model ID").value = "some-model";
    if (provider.keyVariable !== null) control("API key").value = " sk-test ";
    const customAddress = provider.address === null ? "https://my-server/v1" : null;
    if (customAddress !== null) control("Address").value = ` ${customAddress} `;
    await save();
    expect(api.writes).toEqual([
      ...(provider.keyVariable === null ? [] : [`key ${provider.keyVariable}=sk-test`]),
      `model ${id}/some-model${customAddress === null ? "" : ` at ${customAddress}`}`,
    ]);
    expect(saved).toMatchObject([{ model: { provider: id, model: "some-model" }, customAddress }]);
    expect(alert()).toBe("");
  });

  it("starts with the saved model and shows it again after looking at another provider", async () => {
    await open({ provider: "openai", model: "my-model" });
    expect(control("Provider").value).toBe("openai");
    expect(control("Model ID").value).toBe("my-model");
    await pick("openrouter");
    expect(control("Model ID").value).toBe("qwen/qwen4-35b-a3b");
    await pick("openai");
    expect(control("Model ID").value).toBe("my-model");
  });

  it("starts at the first provider and its suggested model when Demo is on", async () => {
    await open({ provider: "demo", model: "scripted" });
    expect(control("Provider").value).toBe("openrouter");
    expect(control("Model ID").value).toBe("qwen/qwen4-35b-a3b");
  });

  it.each([
    ["openrouter", "qwen/qwen4-35b-a3b"],
    ["anthropic", "claude-haiku-5-5"],
    ["openai", "gpt-6.1-terra"],
    ["google", "gemini-4-hydrogen"],
    ["deepseek", "deepseek-flash"],
    ["ollama", "qwen3.5:9b"],
  ])("fills in one suggested model for %s", async (provider, suggested) => {
    await open({ provider: "demo", model: "scripted" });
    await pick(provider);
    expect(control("Model ID").value).toBe(suggested);
    expect(choice().textContent).toContain(suggested);
    expect(choiceShown()).toEqual(["suggested", false]);
  });

  it.each(["lmstudio", "custom"])("leaves the model empty for %s, whose server names its models", async (provider) => {
    await open();
    await pick(provider);
    expect(control("Model ID").value).toBe("");
    expect(choice().hidden).toBe(true);
    expect(choiceShown()[1]).toBe(true);
  });

  it("names where to get a key, and asks for none when the provider needs none", async () => {
    await open();
    expect(root.textContent).toContain("openrouter.ai/keys");
    await pick("ollama");
    expect(row("API key")).toBeNull();
    expect(root.textContent).toContain("No key needed");
  });

  it("says when a key is already set, and saves without a new one", async () => {
    api.found.add("ANTHROPIC_API_KEY");
    await open();
    await pick("anthropic");
    expect(root.textContent).toContain("ANTHROPIC_API_KEY is set.");
    control("Model ID").value = "claude-haiku-5-5";
    await save();
    expect(api.writes).toEqual(["model anthropic/claude-haiku-5-5"]);
  });

  it("does not save without a model", async () => {
    await open();
    await pick("ollama");
    control("Model ID").value = "  ";
    await save();
    expect(alert()).toBe("Enter a model ID.");
    expect(api.writes).toEqual([]);
    expect(document.activeElement).toBe(control("Model ID"));
  });

  it("does not save without a key the provider needs", async () => {
    await open();
    await save();
    expect(alert()).toBe("Paste your OpenRouter key.");
    expect(api.writes).toEqual([]);
    expect(saved).toEqual([]);
    expect(document.activeElement).toBe(control("API key"));
  });

  it("saves a custom server without a key", async () => {
    await open();
    expect(row("Address")).toBeNull();
    await pick("custom");
    control("Address").value = "http://localhost:8000/v1";
    control("Model ID").value = "my-model";
    await save();
    expect(api.writes).toEqual(["model custom/my-model at http://localhost:8000/v1"]);
  });

  it("shows the saved address again, and keeps it while another provider is in use", async () => {
    api.found.add("OPENROUTER_API_KEY");
    await open(OPENROUTER, "https://my-server/v1");
    await save();
    expect(api.writes).toEqual(["model openrouter/anthropic/claude-haiku-5.5"]);
    expect(saved).toMatchObject([{ model: OPENROUTER, customAddress: "https://my-server/v1" }]);
    await pick("custom");
    expect(control("Address").value).toBe("https://my-server/v1");
  });

  it.each(["ollama", "lmstudio"])("saves another address for %s, and the listed one again as no entry", async (provider) => {
    const listed = PROVIDER_LIST.find(({ id }) => id === provider)!.address!;
    await open();
    await pick(provider);
    expect(control("Address").placeholder).toBe(listed);
    expect(control("Address").value).toBe(listed);
    control("Model ID").value = "m";
    control("Address").value = " https://gpu.example.com/v1 ";
    await save();
    expect(api.server).toEqual({ provider, address: "https://gpu.example.com/v1" });
    await pick("custom");
    expect(control("Address").value).toBe("");
    await pick(provider);
    expect(control("Address").value).toBe("https://gpu.example.com/v1");
    for (const again of ["", listed]) {
      control("Address").value = again;
      await save();
      expect([alert(), api.server]).toEqual(["", { provider, address: null }]);
      expect(saved.at(-1)?.serverAddresses).toEqual({});
    }
    control("Address").value = "https://user:secret@gpu.example.com/v1";
    await save();
    expect(alert()).toContain("with no key in it");
  });

  it("keeps the other server's address, and sends none for a provider that has its own", async () => {
    api.found.add("OPENROUTER_API_KEY");
    const inUse = { model: OPENROUTER, customAddress: null, serverAddresses: { lmstudio: "http://studio/v1" } };
    root.replaceChildren(createModelPicker(api, { locale: "en", inUse, tasks: () => ({ model: inUse.model, taskModel: "configured", privateMode: false }), saveLabel: "Save", actions: [], saved: () => {} }));
    await flush();
    expect(row("Address")).toBeNull();
    await save();
    expect(api.server).toBeUndefined();
    await pick("ollama");
    control("Address").value = "http://gpu:11434/v1";
    await save();
    expect(api.server).toEqual({ provider: "ollama", address: "http://gpu:11434/v1" });
    // Another window moved LM Studio meanwhile: its address stays as stored.
    const now = { ...inUse, serverAddresses: { lmstudio: "http://moved/v1", ollama: "http://old/v1" } };
    const model = { provider: "ollama", model: "m" };
    expect(changed(now, { model, server: api.server! })).toEqual({
      ...now, model, serverAddresses: { lmstudio: "http://moved/v1", ollama: "http://gpu:11434/v1" },
    });
  });

  it("asks for and stores a custom server's key by its address", async () => {
    const asked: [string, string | undefined][] = [];
    const status = api.keyStatus;
    api.keyStatus = async (provider, server) => (asked.push([provider, server]), { ...(await status(provider)), found: server === "https://server-a/v1", source: server === "https://server-a/v1" ? "keychain" : null });
    const stored: (string | undefined)[] = [];
    api.storeKey = async (_variable, _key, server) => void stored.push(server);
    await open({ provider: "custom", model: "m" }, "https://server-a/v1");
    expect(root.textContent).toContain("A key for this server is set.");
    control("Address").value = " https://server-b/v1 ";
    control("Address").dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
    // The key for server-a is not the one for server-b.
    expect(root.textContent).toContain("Stored in the system keychain for this server.");
    expect(root.textContent).not.toContain("wins");
    expect(asked).toEqual([["custom", "https://server-a/v1"], ["custom", "https://server-b/v1"]]);
    control("API key").value = "sk-b";
    await save();
    expect(stored).toEqual(["https://server-b/v1"]);
    await pick("openai");
    control("API key").value = "sk-openai";
    await save();
    expect([asked.at(-1), stored.at(-1)]).toEqual([["openai", undefined], undefined]);
  });

  it("does not save a custom server without an address", async () => {
    await open({ provider: "custom", model: "my-model" });
    await save();
    expect(alert()).toBe("Enter the server address.");
    expect(document.activeElement).toBe(control("Address"));
    expect(api.writes).toEqual([]);
  });

  it("uses the address from the shell when none is entered, and says so", async () => {
    api.addressFound = true;
    await open({ provider: "custom", model: "my-model" });
    expect(control("Address").placeholder).toBe("OPENSKYDIVE_API_BASE is set");
    await save();
    expect(saved).toMatchObject([{ model: { provider: "custom", model: "my-model" }, customAddress: null }]);
  });

  it.each([
    "my server",
    "my-server:8000",
    "localhost:8000/v1",
    "http:my-server/v1",
    "https://",
    "https://my-server/v1?",
    "https://my-server/v1#",
    "ftp://my-server",
    "https://user@my-server/v1",
    "https://:secret@my-server/v1",
    "https://my-server/v1?key=secret",
    "https://my-server/v1#secret",
  ])("refuses %s as an address, so no key ends up in the settings file", async (address) => {
    await open({ provider: "custom", model: "my-model" });
    control("Address").value = address;
    control("API key").value = "sk-test";
    await save();
    expect(alert()).toBe("Enter an address that starts with http:// or https://, with no key in it.");
    expect(api.writes).toEqual([]);
  });

  it("forgets a pasted key when the provider changes, so it never goes to another one", async () => {
    await open();
    control("API key").value = "sk-openrouter";
    await pick("openai");
    expect(control("API key").value).toBe("");
  });

  it("keeps the model in use when the key could not be saved, without showing the key", async () => {
    api.failStore = true;
    await open();
    await pick("openai");
    control("Model ID").value = "some-model";
    control("API key").value = "sk-secret";
    await save();
    expect(alert()).toBe("Could not confirm that OPENAI_API_KEY was saved. Check your system keychain and try again.");
    expect(root.textContent).not.toContain("sk-secret");
    expect(api.writes).toEqual([]);
    expect(saved).toEqual([]);
  });

  it("says why the model could not be saved and can be tried again", async () => {
    api.found.add("OPENROUTER_API_KEY");
    api.failModel = "The disk is full";
    await open();
    await save();
    expect(alert()).toBe("The disk is full");
    expect(saved).toEqual([]);
    api.failModel = null;
    await save();
    expect(alert()).toBe("");
    expect(saved).toMatchObject([{ model: OPENROUTER, customAddress: null }]);
    expect(document.activeElement?.textContent).toBe("Save");
  });

  it("says when the key could not be checked, and does not save", async () => {
    api.failStatus = true;
    await open();
    expect(root.textContent).toContain("Could not check the API key.");
    await save();
    expect(alert()).toBe("Could not check the API key. Try again.");
    expect(api.writes).toEqual([]);
  });

  it("shows the last picked provider's key when an earlier check answers late", async () => {
    let answerFirst: (status: KeyStatus) => void = () => {};
    const check = api.keyStatus;
    api.keyStatus = (provider) =>
      provider === "openai" ? new Promise((resolve) => (answerFirst = resolve)) : check(provider);
    await open();
    await pick("openai");
    await pick("anthropic");
    answerFirst({ variable: "OPENAI_API_KEY", found: true, source: "keychain", addressFound: false });
    await flush();
    expect(root.textContent).not.toContain("OPENAI_API_KEY");
    expect(root.textContent).toContain("console.anthropic.com");
  });

  it("is locked while it saves, so one click saves once", async () => {
    api.found.add("OPENROUTER_API_KEY");
    let finish: () => void = () => {};
    let calls = 0;
    api.saveModel = () => (calls++, new Promise<void>((resolve) => (finish = resolve)));
    await open();
    await save();
    expect(root.querySelector("fieldset")!.disabled).toBe(true);
    await save();
    expect(calls).toBe(1);
    finish();
    await flush();
    expect(root.querySelector("fieldset")!.disabled).toBe(false);
  });

  it("opens the provider's API key page when clicked, and reports errors", async () => {
    const opened: string[] = [];
    let fail = false;
    api.openKeyPage = async (provider) => {
      if (fail) throw new Error("Could not open browser");
      opened.push(provider);
    };
    await open();
    const link = root.querySelector<HTMLButtonElement>("[data-part=key-page-link]");
    expect(link?.textContent).toBe("openrouter.ai/keys");
    link!.click();
    await flush();
    expect(opened).toEqual(["openrouter"]);
    expect(alert()).toBe("");
    fail = true;
    link!.click();
    await flush();
    expect(alert()).toBe("Could not open browser");
  });

  it("opens a box for any other model, and saves what is typed there", async () => {
    api.found.add("OPENROUTER_API_KEY");
    await open({ provider: "demo", model: "scripted" });
    radio("another").click();
    expect(choiceShown()).toEqual(["another", true]);
    expect([control("Model ID").value, document.activeElement]).toEqual(["", control("Model ID")]);
    await save();
    expect(alert()).toBe("Enter a model ID.");
    control("Model ID").value = "anthropic/claude-sonnet-5.6";
    await save();
    expect(api.writes).toEqual(["model openrouter/anthropic/claude-sonnet-5.6"]);
    expect(choiceShown()).toEqual(["another", true]);
  });

  it("saves the suggested model again after another one was typed, and keeps the typed one for a second look", async () => {
    api.found.add("OPENROUTER_API_KEY");
    await open();
    expect(choiceShown()).toEqual(["another", true]);
    control("Model ID").value = "typed/model";
    radio("suggested").click();
    expect(choiceShown()).toEqual(["suggested", false]);
    radio("another").click();
    expect(control("Model ID").value).toBe("typed/model");
    radio("suggested").click();
    await save();
    expect(api.writes).toEqual(["model openrouter/qwen/qwen4-35b-a3b"]);
  });

  it("keeps the box open while the typed ID passes through the suggested one", async () => {
    await open();
    await pick("ollama");
    radio("another").click();
    control("Model ID").value = "qwen3.5:9b";
    control("Model ID").dispatchEvent(new Event("input", { bubbles: true }));
    expect(choiceShown()).toEqual(["another", true]);
  });
});

describe("isReady", () => {
  const custom: ModelRef = { provider: "custom", model: "my-model" };
  const status = (found: boolean, addressFound: boolean): KeyStatus => ({ variable: "KEY", found, source: found ? "keychain" : null, addressFound });

  it("asks for the key of a listed service, whatever address is saved", () => {
    expect(isReady({ model: OPENROUTER, customAddress: "https://my-server/v1" }, status(false, true))).toBe(false);
    expect(isReady({ model: OPENROUTER, customAddress: null }, status(true, false))).toBe(true);
  });

  it("asks for the address of a custom server, from Settings or the shell, and not for its key", () => {
    expect(isReady({ model: custom, customAddress: null }, status(true, false))).toBe(false);
    expect(isReady({ model: custom, customAddress: "https://my-server/v1" }, status(false, false))).toBe(true);
    expect(isReady({ model: custom, customAddress: null }, status(false, true))).toBe(true);
  });
});
