import { beforeEach, describe, expect, it } from "vitest";
import messages from "../bridge/openskydive_bridge/messages.json";
import zhCN from "../src/i18n/zh-CN.json";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import type { AgentEvent, Say, VoiceProvider } from "../src/core/protocol";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { cloudLine, createView } from "../src/ui/view";

const own = zhCN.bridge;
const link = (say: Say | undefined, { on = true, provider = "qwen" as VoiceProvider, reason = "in English" } = {}): AgentEvent =>
  ({ type: "live_voice", voice_provider: provider, on, connected: false, spent_usd: 0, reason, ...(say ? { say: { reason: say } } : {}) });
const said = (code: string, values: Say["values"] = {}): Say => ({ code, values });
const after = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState({ uiLocale: "zh-CN" }));
const open: OverlayInput[] = [{ type: "ui/open" }];
const up: OverlayInput[] = [link(undefined, { reason: "" }), { type: "voice_listening" }];

describe("why cloud voice is off or not connected", () => {
  it.each([["voiceOff", false], ["voiceLink", true]] as const)("is told in the interface's language: %s", (group, on) => {
    for (const [key, text] of Object.entries(own[group])) {
      const values = Object.fromEntries([...text.matchAll(/\{(\w+)\}/g)].map(([, name]) => [name!, "E1"]));
      const line = cloudLine(after([...open, ...(on ? up : []), link(said(`${group}.${key}`, values), { on })]));
      expect(line, key).toContain(text.replace(/\{\w+\}/g, "E1"));
      expect(line, key).not.toContain("in English");
    }
  });

  const failed = said("voiceLink.failed", { why: said("voiceLink.unreached", { provider: "Gemini" }) });
  const failure = "语音连接失败。无法连接到 Gemini。请检查网络。";

  it("keeps the failed connection in sight, by its code, while it is tried again", () => {
    const state = after([...open, ...up, link(failed), link(undefined, { reason: "" })]);
    expect(cloudLine(state)).toContain(failure);
    expect(cloudLine(state)).toContain(zhCN.cloudVoice.checkSetup);
  });

  it("forgets it once connected, and takes no other reason for a failure", () => {
    expect(after([...open, link(failed), { ...link(undefined, { reason: "" }), connected: true } as AgentEvent]).liveVoice.failure).toBeUndefined();
    expect(after([...open, link(said("voiceLink.slow"), { reason: "Voice connection failed. Not so." })]).liveVoice.failure).toBeUndefined();
  });

  it("still knows the sentence of an old bridge, which sends no code", () => {
    expect(cloudLine(after([...open, ...up, link(undefined, { reason: "Voice connection failed. X." })]))).toContain("Voice connection failed. X.");
  });

  it("shows on GPT-Live's own line", () => {
    const line = cloudLine(after([...open, link(undefined, { provider: "gpt-live", reason: "" }), { type: "voice_listening" }, link(said("voiceLink.connecting"), { provider: "gpt-live" })]));
    expect(line).toContain(own.voiceLink.connecting);
  });

  it("falls back to English for a code this page does not know, also within another", () => {
    for (const say of [said("voiceLink.later"), said("voiceLink.failed", { why: said("voiceLink.later") }), said("voiceLink.failed")]) {
      expect(cloudLine(after([...open, link(say, { on: false })]))).toContain("in English");
    }
  });
});

describe("in the panel", () => {
  let root: HTMLElement;
  beforeEach(() => document.body.replaceChildren((root = document.createElement("main"))));

  it("says why on the badge too", () => {
    const show = createView(root, () => {}, () => NO_KEY_LABELS, true, async () => []);
    show(after([...open, ...up, link(said("voiceLink.failed", { why: said("voiceLink.checkSettings") }))]));
    expect(root.querySelector("[data-part=cloud-badge]")?.getAttribute("title")).toBe("语音连接失败。请检查语音设置。");
  });

  it("follows a change of the interface's language", () => {
    const show = createView(root, () => {}, () => NO_KEY_LABELS, true, async () => []);
    const state = after([...open, link(said("voiceOff.private"), { on: false })]);
    show(state);
    expect(root.textContent).toContain(own.voiceOff.private);
    show({ ...state, uiLocale: "en" });
    expect(root.textContent).toContain(messages.voiceOff.private);
  });
});
