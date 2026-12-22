// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import type { ModelRef } from "../src/core/modelRef";
import { PROVIDER_LIST } from "../src/core/providers";
import type { KeyStatus } from "../src/settings/api";
import { createModelPicker, type ModelPickerApi } from "../src/settings/modelPicker";

const OPENROUTER: ModelRef = { provider: "openrouter", model: "anthropic/claude-haiku-5.5" };

class FakeApi implements ModelPickerApi {
  /** Every write in the order it happened. */
  writes: string[] = [];
  found = new Set<string>();
  failStatus = false;
  failStore = false;
  failModel: string | null = null;
  keyStatus = async (provider: string): Promise<KeyStatus> => {
    if (this.failStatus) throw new Error("unavailable");
    const variable = PROVIDER_LIST.find((listed) => listed.id === provider)?.keyVariable ?? null;
    return { variable, found: variable === null || this.found.has(variable) };
  };
  storeKey = async (variable: string, key: string): Promise<void> => {
    if (this.failStore) throw new Error(`backend said ${key}`);
    this.writes.push(`key ${variable}=${key}`);
    this.found.add(variable);
  };
  saveModel = async (model: ModelRef): Promise<void> => {
    if (this.failModel !== null) throw new Error(this.failModel);
    this.writes.push(`model ${model.provider}/${model.model}`);
  };
}

let root: HTMLElement;
let api: FakeApi;
let saved: ModelRef[];

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const open = async (model: ModelRef = OPENROUTER): Promise<void> => {
  root.replaceChildren(createModelPicker(api, { model, saveLabel: "Save", actions: [], saved: (ref) => void saved.push(ref) }));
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
    const options = [...root.querySelectorAll("option")].map((option) => [option.value, option.textContent]);
    expect(options).toEqual(PROVIDER_LIST.map((provider) => [provider.id, provider.name]));
  });

  it.each(PROVIDER_LIST.map((provider) => [provider.id, provider] as const))("saves a model from %s", async (id, provider) => {
    await open();
    await pick(id);
    control("Model").value = "some-model";
    if (provider.keyVariable !== null) control("API key").value = " sk-test ";
    await save();
    expect(api.writes).toEqual([
      ...(provider.keyVariable === null ? [] : [`key ${provider.keyVariable}=sk-test`]),
      `model ${id}/some-model`,
    ]);
    expect(saved).toEqual([{ provider: id, model: "some-model" }]);
    expect(alert()).toBe("");
  });

  it("starts with the saved model and shows it again after looking at another provider", async () => {
    await open({ provider: "openai", model: "my-model" });
    expect(control("Provider").value).toBe("openai");
    expect(control("Model").value).toBe("my-model");
    await pick("openrouter");
    expect(control("Model").value).toBe("anthropic/claude-haiku-5.5");
    await pick("openai");
    expect(control("Model").value).toBe("my-model");
  });

  it("starts at the first provider and its suggested model when Demo is on", async () => {
    await open({ provider: "demo", model: "scripted" });
    expect(control("Provider").value).toBe("openrouter");
    expect(control("Model").value).toBe("anthropic/claude-haiku-5.5");
  });

  it("leaves the model empty with an example when none was tested", async () => {
    await open();
    await pick("deepseek");
    expect(control("Model").value).toBe("");
    expect(control("Model").placeholder).toBe("deepseek-flash");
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
    control("Model").value = "claude-haiku-5-5";
    await save();
    expect(api.writes).toEqual(["model anthropic/claude-haiku-5-5"]);
  });

  it("does not save without a model", async () => {
    await open();
    await pick("ollama");
    control("Model").value = "  ";
    await save();
    expect(alert()).toBe("Enter a model ID.");
    expect(api.writes).toEqual([]);
    expect(document.activeElement).toBe(control("Model"));
  });

  it("does not save without a key the provider needs", async () => {
    await open();
    await save();
    expect(alert()).toBe("Paste your OpenRouter key.");
    expect(api.writes).toEqual([]);
    expect(saved).toEqual([]);
    expect(document.activeElement).toBe(control("API key"));
  });

  it("saves a custom server without a key and says what it needs", async () => {
    await open();
    await pick("custom");
    expect(root.textContent).toContain("OPENSKYDIVE_API_BASE");
    control("Model").value = "my-model";
    await save();
    expect(api.writes).toEqual(["model custom/my-model"]);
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
    control("Model").value = "some-model";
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
    expect(saved).toEqual([OPENROUTER]);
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
    answerFirst({ variable: "OPENAI_API_KEY", found: true });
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
});
