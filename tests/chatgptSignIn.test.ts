// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { CoreError } from "../src/core/said";
import type { KeyStatus } from "../src/settings/api";
import type { PlanModel } from "../src/settings/chatgptSignIn";
import type { TaskChoice } from "../src/settings/inUse";
import { createModelPicker, TASKS_CHANGED, type ModelChange } from "../src/settings/modelPicker";
import { ProviderList, providersFor } from "../src/welcome/providerList";
import { FakeChatGPT } from "./fakeChatGPT";

const flush = async (): Promise<void> => {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};
let root: HTMLElement;
let plan: FakeChatGPT;
let saved: string[];
/** What a save waits for. */
let slow: Promise<void>;
/** What the settings say, as every window has them. */
let tasks: TaskChoice;

const pick = async (id: string): Promise<void> => {
  const provider = root.querySelector("select")!;
  provider.value = id;
  provider.dispatchEvent(new Event("change"));
  await flush();
};
/** The model fields with this one in use. */
const open = async (provider = "chatgpt", model = "gpt-6.1-terra"): Promise<void> => {
  const api = {
    chatgpt: plan,
    openRepository: async (): Promise<void> => {},
    keyStatus: async (id: string): Promise<KeyStatus> => ({ variable: null, found: id !== "chatgpt" || plan.now.plan === true, source: null, addressFound: false }),
    storeKey: async (): Promise<void> => { throw new Error("a plan has no key"); },
    saveModel: async ({ model, server }: ModelChange): Promise<void> => {
      saved.push(`${model.provider}/${model.model}${server === undefined ? "" : " with an address"}`);
      await slow;
      tasks = { ...tasks, model };
    },
  };
  tasks = { model: { provider, model }, taskModel: "configured", privateMode: false };
  root.replaceChildren(createModelPicker(api, { locale: "en", inUse: { model: tasks.model, customAddress: null, serverAddresses: {} }, tasks: () => tasks, saveLabel: "Save", actions: [], saved: () => {} }));
  await flush();
};
const visible = (node: Element): boolean => node.closest("[hidden]") === null;
const buttons = (): string[] => [...root.querySelectorAll("[data-part=chatgpt] button")].filter(visible).map((each) => each.textContent ?? "");
const press = async (name: string): Promise<void> => {
  [...root.querySelectorAll("button")].filter(visible).find((each) => each.textContent === name)!.click();
  await flush();
};
const panel = (): string => root.querySelector("[data-part=chatgpt]")!.textContent ?? "";
const label = (name: string): boolean => [...root.querySelectorAll(".label")].some((each) => each.textContent === name && visible(each));
/** The suggested model, and whether it is picked. */
const suggestion = (): [string | null | undefined, boolean] =>
  [root.querySelector("[data-part=model-choice] code")?.textContent, root.querySelector<HTMLInputElement>("input[value=suggested]")!.checked];
const typed = (): string | undefined => root.querySelector<HTMLInputElement>("input[list]")?.value;
const offered = (): string[] => [...root.querySelectorAll("datalist option")].map((each) => each.getAttribute("value") ?? "");

beforeEach(() => {
  document.body.innerHTML = '<main id="root"></main>';
  root = document.getElementById("root") as HTMLElement;
  plan = new FakeChatGPT();
  saved = [];
  slow = Promise.resolve();
});

describe("ChatGPT plan in the model fields", () => {
  it("has a sign-in button, and neither a key nor an address", async () => {
    await open();
    expect(buttons()).toEqual(["Continue with ChatGPT"]);
    expect([label("API key"), label("Address"), label("Provider")]).toEqual([false, false, true]);
  });

  it("leads with the sign-in: the model and Save come after it", async () => {
    const steps = (): [string[], boolean] =>
      [[...root.querySelectorAll(".btn.primary")].filter(visible).map((each) => each.textContent ?? ""), visible(root.querySelector("[data-part=model-choice]")!)];
    plan.waits = true;
    await open("openrouter", "a/b");
    expect(steps()).toEqual([["Save"], true]);
    await pick("chatgpt");
    expect(steps()).toEqual([["Continue with ChatGPT"], false]);
    await press("Continue with ChatGPT");
    expect(steps()).toEqual([[], false]);
    plan.finish();
    await flush();
    expect(steps()).toEqual([["Save"], true]);
    plan.becomes({ plan: false });
    await flush();
    expect(steps()).toEqual([["Continue with ChatGPT"], false]);
    await pick("openrouter");
    expect(steps()).toEqual([["Save"], true]);
  });

  it("saves nothing on Enter before the sign-in", async () => {
    await open("openrouter", "a/b");
    await pick("chatgpt");
    const enter = async (): Promise<void> => {
      root.querySelector("form")!.requestSubmit();
      await flush();
    };
    await enter();
    expect(saved).toEqual([]);
    await press("Continue with ChatGPT");
    await enter();
    expect(saved).toEqual(["chatgpt/gpt-6.1-terra"]);
  });

  it("explains the plan above the button, and says one error at a time", async () => {
    plan.unreadable = new CoreError("The keychain is locked");
    await open();
    const all = root.querySelector("form")!.textContent ?? "";
    expect(all.indexOf("no API key")).toBeGreaterThan(-1);
    expect(all.indexOf("no API key")).toBeLessThan(all.indexOf("Try again"));
    expect([...root.querySelectorAll("[role=alert]")].filter(visible).map((each) => each.textContent).filter((each) => each !== "")).toEqual(["The keychain is locked"]);
  });

  it("shows no sign-in for the other providers", async () => {
    await open("openai", "gpt-6.1-terra");
    expect(visible(root.querySelector("[data-part=chatgpt]")!)).toBe(false);
    expect(plan.calls).toEqual([]);
  });

  it("says that the plan is in use only once its model is saved", async () => {
    await open("openrouter", "a/b");
    await pick("chatgpt");
    await press("Continue with ChatGPT");
    expect(panel()).toContain("Signed in. Choose Save to run tasks on your plan.");
    expect(panel()).toContain("ada@example.com");
    expect([panel().includes("Using ChatGPT plan"), panel().includes("You're using")]).toEqual([false, false]);
    await press("Save");
    expect(saved).toEqual(["chatgpt/gpt-6.1-terra"]);
    expect([panel().includes("Using ChatGPT plan"), panel().includes("You're using your ChatGPT plan")]).toEqual([true, true]);
    await press("Got it");
    expect(panel()).not.toContain("You're using your ChatGPT plan");
    expect(buttons()).toEqual(["Manage usage", "Sign out"]);
    await press("Manage usage");
    expect(plan.calls.at(-1)).toBe("usage");
  });

  it("offers the plan's models, and suggests its first one where the usual one is missing", async () => {
    plan.now = plan.signedIn;
    await open("openrouter", "a/b");
    await pick("chatgpt");
    expect(offered()).toEqual(["gpt-9-large", "gpt-6.1-terra"]);
    expect(suggestion()).toEqual(["gpt-6.1-terra", true]);
    plan.offered = [{ id: "gpt-9-large", name: "GPT-9 Large" }];
    await pick("openai");
    await pick("chatgpt");
    expect([suggestion(), typed()]).toEqual([["gpt-9-large", true], "gpt-9-large"]);
  });

  it("leaves a saved model, and what the person typed, as they are when the models come late", async () => {
    plan.now = plan.signedIn;
    plan.offered = [{ id: "gpt-9-large", name: "GPT-9 Large" }];
    await open();
    expect([suggestion(), typed()]).toEqual([["gpt-9-large", false], "gpt-6.1-terra"]);
    let arrive = (_: PlanModel[]): void => {};
    plan.models = () => new Promise((resolve) => (arrive = resolve));
    await open("openrouter", "a/b");
    await pick("chatgpt");
    root.querySelector<HTMLInputElement>("input[value=another]")!.click();
    arrive([{ id: "gpt-9-large", name: "GPT-9 Large" }]);
    await flush();
    expect([suggestion(), root.querySelector("input[list]")!.closest(".folded")]).toEqual([["gpt-9-large", false], null]);
  });

  it("ends a sign-in that still waits when another provider is picked", async () => {
    plan.waits = true;
    await open();
    await press("Continue with ChatGPT");
    await pick("openai");
    await pick("openrouter");
    expect(plan.calls).toEqual(["sign in", "cancel"]);
    expect(panel()).toBe("");
  });

  it("still waits, and can be cancelled, after the person looked at another page", async () => {
    plan.waits = true;
    await open();
    await press("Continue with ChatGPT");
    await open();
    expect([panel().includes("Finish signing in in your browser."), buttons()]).toEqual([true, ["Cancel"]]);
    plan.finish();
    await flush();
    expect([panel().includes("Using ChatGPT plan"), offered().length]).toEqual([true, 2]);
  });

  it("keeps the model on the page that is being saved, also when the plan's list comes meanwhile", async () => {
    let listed = (_: PlanModel[]): void => {};
    let kept = (): void => {};
    plan.now = plan.signedIn;
    plan.models = () => new Promise((resolve) => (listed = resolve));
    await open("openrouter", "a/b");
    await pick("chatgpt");
    slow = new Promise((resolve) => (kept = resolve));
    await press("Save");
    listed([{ id: "gpt-9-large", name: "GPT-9 Large" }]);
    await flush();
    kept();
    await flush();
    expect([saved, suggestion()]).toEqual([["chatgpt/gpt-6.1-terra"], ["gpt-6.1-terra", true]]);
  });

  it("changes nothing in another provider's fields when a sign-in ends late or elsewhere", async () => {
    plan.waits = true;
    plan.offered = [{ id: "gpt-9-large", name: "GPT-9 Large" }];
    await open("openrouter", "a/b");
    await pick("chatgpt");
    await press("Continue with ChatGPT");
    await pick("openrouter");
    const before = [typed(), suggestion(), offered()];
    plan.finish();
    await flush();
    expect([typed(), suggestion(), offered()]).toEqual(before);
    await press("Save");
    expect(saved).toEqual(["openrouter/a/b"]);
  });

  it("does not offer models that come after another provider was picked", async () => {
    plan.now = plan.signedIn;
    let arrive = (_: PlanModel[]): void => {};
    plan.models = () => new Promise((resolve) => (arrive = resolve));
    await open("openrouter", "a/b");
    await pick("chatgpt");
    await pick("openrouter");
    arrive([{ id: "gpt-9-large", name: "GPT-9 Large" }]);
    await flush();
    expect([typed(), offered()]).toEqual(["a/b", []]);
  });

  it("says that the plan is in use only while it runs the tasks", async () => {
    plan.now = plan.signedIn;
    await open();
    const becomes = (now: Partial<TaskChoice>): boolean => {
      tasks = { ...tasks, ...now };
      root.querySelector("form")!.dispatchEvent(new Event(TASKS_CHANGED));
      return panel().includes("Using ChatGPT plan");
    };
    expect(becomes({})).toBe(true);
    expect(becomes({ taskModel: "gemini-live" })).toBe(false);
    await press("Save");
    expect(panel()).toMatch(/^Signed in\. .+ runs your tasks now\. To run them on your plan, choose Save, then Use in Settings → Models\./);
    expect(becomes({ taskModel: "configured" })).toBe(true);
    expect(becomes({ model: { provider: "openrouter", model: "a/b" } })).toBe(false);
  });

  it("tells the form when the sign-in changes, so that an earlier test of it is not believed", async () => {
    plan.now = plan.signedIn;
    await open();
    let changes = 0;
    root.querySelector("form")!.addEventListener("change", () => (changes += 1));
    await press("Sign out");
    expect(changes).toBe(1);
  });

});

describe("ChatGPT plan in setup", () => {
  it("is a cloud provider whose content goes to OpenAI, and has no key to look for", () => {
    expect(providersFor("cloud").map(({ id }) => id)).toContain("chatgpt");
    expect(providersFor("own").map(({ id }) => id)).not.toContain("chatgpt");
    const list = new ProviderList({ openRepository: async () => {}, keyStatus: async () => ({ variable: null, found: true, source: null, addressFound: false }), recheckKeys: async () => {} }, "cloud", "en", false);
    list.set("chatgpt");
    expect(list.node.querySelector("[data-part=goes-to]")?.textContent).toBe("Tasks and screen content go to OpenAI.");
    expect([...list.node.querySelectorAll("button")].filter(visible).map((each) => each.textContent)).toEqual(["openSkydive on GitHub"]);
  });
});
