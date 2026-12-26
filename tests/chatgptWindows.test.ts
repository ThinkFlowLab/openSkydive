// @vitest-environment jsdom
// The ChatGPT sign-in where a page is drawn again, or another window changes something meanwhile.
import { beforeEach, describe, expect, it } from "vitest";
import { createSettingsView, type SettingsView } from "../src/settings/settingsView";
import { modelCheckHint } from "../src/settings/api";
import { createWelcomeView } from "../src/welcome/welcomeView";
import type { FakeChatGPT } from "./fakeChatGPT";
import { FakeSettingsApi } from "./fakeSettingsApi";
import { FakeWelcomeApi } from "./fakeWelcomeApi";

const flush = async (): Promise<void> => {
  for (let i = 0; i < 8; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};
let root: HTMLElement;
const visible = (node: Element): boolean => node.closest("[hidden]") === null;
const buttons = (): HTMLButtonElement[] => [...root.querySelectorAll("button")].filter(visible);
const press = async (name: string): Promise<void> => {
  buttons().find((each) => each.textContent === name)!.click();
  await flush();
};
const said = (): string => [...root.querySelectorAll("p, strong, h1")].filter(visible).map((each) => each.textContent).join("\n");

beforeEach(() => {
  root = document.createElement("main");
  document.body.replaceChildren(root);
});

describe("Settings", () => {
  let api: FakeSettingsApi;
  let view: SettingsView;
  let plan: FakeChatGPT;
  const provider = (): HTMLSelectElement => root.querySelector(".model-picker select")!;
  const pickPlan = async (): Promise<void> => {
    provider().value = "chatgpt";
    provider().dispatchEvent(new Event("change"));
    await flush();
  };
  const reopened = async (): Promise<void> => {
    await view.show("models");
    await flush();
  };
  beforeEach(async () => {
    api = new FakeSettingsApi();
    plan = api.chatgpt;
    view = await createSettingsView(root, api, "models", false);
    await flush();
  });

  it("keeps a sign-in that waits for the browser in sight when its page is opened again", async () => {
    plan.waits = true;
    await pickPlan();
    await press("Continue with ChatGPT");
    await reopened();
    expect([provider().value, said().includes("Finish signing in in your browser."), buttons().some((each) => each.textContent === "Cancel")]).toEqual(["chatgpt", true, true]);
    plan.finish();
    await flush();
    await reopened();
    expect([provider().value, said().includes("Choose Save to run tasks on your plan.")]).toEqual(["chatgpt", true]);
  });

  it("goes back to the model in use where no sign-in was begun, or once it was cancelled", async () => {
    await pickPlan();
    await reopened();
    expect(provider().value).toBe("openrouter");
    plan.waits = true;
    await pickPlan();
    await press("Continue with ChatGPT");
    await press("Cancel");
    await reopened();
    expect([provider().value, plan.calls]).toEqual(["openrouter", ["sign in", "cancel"]]);
  });

  it("greets a person after the first sign-in, also when the page was opened again before Save", async () => {
    await pickPlan();
    await press("Continue with ChatGPT");
    await reopened();
    await press("Save");
    expect(said()).toContain("You're using your ChatGPT plan");
    await reopened();
    expect(said()).toContain("You're using your ChatGPT plan");
    await press("Got it");
    await reopened();
    expect(said()).not.toContain("You're using your ChatGPT plan");
  });

  it("speaks of the plan and not of a key after Save, and of neither after a sign-out", async () => {
    await pickPlan();
    await press("Continue with ChatGPT");
    await press("Save");
    const hint = (): string => [...root.querySelectorAll("[data-part=saved-verify-hint]")].filter(visible).map((each) => each.textContent).join("");
    expect(hint()).toBe("Saved (connection not tested). Run a live connection test to try the model on your plan.");
    await press("Sign out");
    expect(hint()).toBe("");
  });

  it("shows the model in use again once the tasks have left the plan", async () => {
    const suggested = (): string => root.querySelector("[data-part=model-choice] code")!.textContent ?? "";
    await pickPlan();
    await press("Continue with ChatGPT");
    await press("Save");
    api.settings.model = { provider: "openai", model: "gpt-6.1-terra" };
    view.update(api.settings); // another window saved it
    await reopened();
    expect(provider().value).toBe("openai");
    await pickPlan();
    await press("Save");
    await press("Use Demo");
    expect([provider().value, suggested()]).toEqual(["openrouter", "qwen/qwen4-35b-a3b"]);
  });

  it("asks once for the plan's models when a sign-in ends that began before the page was drawn again", async () => {
    plan.waits = true;
    let asked = 0;
    const { models } = plan;
    plan.models = () => ((asked += 1), models());
    await pickPlan();
    await press("Continue with ChatGPT");
    await reopened();
    plan.finish();
    await flush();
    expect(asked).toBe(1);
  });

  it("does not send somebody who is signed out to an API key", () => {
    const fix = { text: "Choose Continue with ChatGPT in Settings.", say: { code: "core.setup.plan.fix", values: { item: "Settings" } } };
    const text = { text: "ChatGPT plan: You are not signed in to ChatGPT.", say: { code: "core.setup.plan.problem", values: { why: "You are not signed in to ChatGPT." } } };
    expect(modelCheckHint({ name: "model_key", status: "missing", text, fix, tested: true }, "en")).toBe(" — Choose Continue with ChatGPT in Settings.");
  });
});

describe("setup", () => {
  let api: FakeWelcomeApi;
  const connected = async (): Promise<void> => {
    await createWelcomeView(root, api, { every: () => () => {}, after: () => {} });
    root.querySelectorAll<HTMLButtonElement>(".start-card")[0]!.click();
    await flush();
    root.querySelector<HTMLInputElement>("input[value=chatgpt]")!.click();
    await flush();
    await press("Continue with ChatGPT");
    await press("Connect");
  };
  beforeEach(() => {
    api = new FakeWelcomeApi();
    api.granted = { accessibility: true, screen: true };
  });

  it("says that the plan is in use only as long as no other window picks another model", async () => {
    await connected();
    expect(said()).toContain("Using ChatGPT plan");
    api.inUse = { provider: "openrouter", model: "a/b" };
    api.settingsChanged();
    await flush();
    expect(said()).not.toContain("Using ChatGPT plan");
    await press("Continue");
    expect(said()).not.toContain("chatgpt/");
  });

  it("says of no other model that it answered, when another window changes the model during the test", async () => {
    let answer = (): void => {};
    const { checkSetup } = api;
    api.checkSetup = (online) => new Promise((resolve) => (answer = () => void checkSetup(online).then(resolve)));
    await connected();
    api.inUse = { provider: "openrouter", model: "never/tested" };
    api.settingsChanged();
    await flush();
    answer();
    await flush();
    expect(said()).toContain("chatgpt/gpt-6.1-terra");
    expect(said()).not.toContain("never/tested");
    await press("Continue");
    expect(said()).not.toMatch(/verified/i);
  });

  it("does not end with a model that is ready for somebody who has signed out", async () => {
    await connected();
    await press("Sign out");
    await press("Back");
    await press("Not now");
    expect(root.querySelector("h1")!.textContent).toBe("Almost set");
    expect(said()).not.toMatch(/verified/i);
  });
});
