import { describe, expect, it, vi } from "vitest";
import messages from "../bridge/openskydive_bridge/messages.json";
import type { Said } from "../src/core/said";
import { modelCheckHint, type LocalModelStatus } from "../src/settings/api";
import { CLOUD_SOURCES, VoiceChecklist } from "../src/ui/voiceChecklist";
import { asCore } from "./asCore";
import { FakeVoiceSetup } from "./fakeVoiceSetup";
import { FakeWelcomeApi } from "./fakeWelcomeApi";
import { createWelcomeView } from "../src/welcome/welcomeView";

const ofBridge = (code: string, text = "Etwas anderes.", values = {}): Said => ({ text, say: { code, values } });
const row = (reason: Said, name = "model_reply"): LocalModelStatus =>
  ({ name, status: "missing", text: asCore("core.setup.reply.failed", { reason }), fix: reason, tested: true });

describe("what to do about a failed check", () => {
  it.each([
    ["failed.noCredits", "Check your balance and usage limits."], ["failed.noCreditsAt", "Check your balance and usage limits."],
    ["voiceLink.geminiLimited", "Check your balance and usage limits."], ["failed.keyRefusedMac", "Check the provider and API key."],
    ["failed.keyRefused", "Check the provider and API key."], ["failed.notAvailable", "Check the model ID, endpoint and model access."],
    ["failed.notOfferedSaid", "Check the model ID, endpoint and model access."], ["voiceLink.unreachedRegionProxy", "Check the network and endpoint, then retry."],
    ["setup.unreached", "Check the network and endpoint, then retry."],
  ])("goes by the code %s, whatever the words are", (code, hint) => {
    expect(modelCheckHint(row(ofBridge(code)), "en")).toBe(` — ${hint}`);
  });

  it("is nothing for a code that needs nothing more, and for the words of one without its code", () => {
    expect(modelCheckHint(row(ofBridge("failed.busy", messages.failed.busy)), "en")).toBe("");
    expect(modelCheckHint(row(messages.failed.notAvailable), "en")).toBe("");
  });

  it("is about the key for a key that is not found", () => {
    const key = { ...row("x", "model_key"), text: asCore("core.setup.key.missing", { variable: "V" }), fix: null };
    expect(modelCheckHint(key, "en")).toBe(" — Check the provider and API key.");
  });

  it("goes by the provider's own words where no sentence has a code", () => expect(modelCheckHint(row("HTTP 401: no"), "en")).toBe(" — Check the provider and API key."));

  it("finds the code of a reason within another sentence of the bridge", () => {
    const within = ofBridge("voiceLink.failed", "x", { why: { code: "voiceLink.qwenNoCredit", values: {} } });
    expect(modelCheckHint({ ...row("x", "realtime"), text: asCore("core.setup.realtime", { id: "qwen-omni", message: within }), fix: null }, "en")).toBe(" — Check your balance and usage limits.");
  });
});

it("offers to download a model that Ollama does not have by the code", async () => {
  const root = document.createElement("main");
  document.body.replaceChildren(root);
  const api = new FakeWelcomeApi();
  api.platform = () => "windows";
  api.keyFound = true;
  api.checkSetup = async () => [row(ofBridge("failed.notAvailable"))];
  await createWelcomeView(root, api);
  const press = async (selector: string): Promise<void> => { root.querySelector<HTMLElement>(selector)!.click(); for (let i = 0; i < 4; i++) await new Promise((done) => setTimeout(done, 0)); };
  await press(".start-card:nth-of-type(2)");
  await press("input[name=provider][value=ollama]");
  const model = root.querySelector<HTMLInputElement>("[data-part=model-choice] + label input")!;
  model.value = "m1";
  await press("form button[type=submit]");
  await vi.waitFor(() => expect(root.querySelector(".verify-rows code")?.textContent).toContain("ollama pull"));
});

it("says in the interface's language what the speech models lack", async () => {
  const setup = new FakeVoiceSetup();
  setup.missing = { missingBytes: 0, problem: ofBridge("setup.noVoiceModel", "V is set.", { variable: "V" }) };
  const list = new VoiceChecklist(setup, () => {}, () => {}, "zh-CN");
  list.show(CLOUD_SOURCES.gemini);
  await vi.waitFor(() => expect(list.node.textContent).toContain("已设置 V，但该路径下没有语音模型。"));
});
