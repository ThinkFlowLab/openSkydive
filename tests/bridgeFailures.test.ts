import { beforeEach, describe, expect, it } from "vitest";
import messages from "../bridge/openskydive_bridge/messages.json";
import zhCN from "../src/i18n/zh-CN.json";
import { bridgeWords } from "../src/core/bridgeWords";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import type { AgentEvent } from "../src/core/protocol";
import { windowEffects } from "../src/core/windowEffects";
import type { Intent } from "../src/core/intent";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { createView } from "../src/ui/view";

/** The failures that a change in Settings → Models can mend; no other opens a page of Settings. */
const MODELS = [
  "busy", "contextFull", "gatewayUnsure", "gaveUp", "keyRefused", "keyRefusedMac", "localNoModel", "localNotRunning", "localOnly",
  "localRefused", "localRefusedSaid", "localStopped", "localStoppedSaid", "modelRefused", "noAddress", "noCredits", "noCreditsAt",
  "noGeminiKey", "notAvailable", "notAvailableSaid", "notOffered", "notOfferedSaid", "privateMode", "reasoningRefused", "setKey",
  "thinkingRefused", "tooLarge", "unknownProvider",
];
const VALUES = Object.fromEntries("address said cap variable value classic standard known provider secure plain place status step names why model what title name".split(" ").map((name) => [name, "E1"]));
const failed = (code: string, reason = "in English"): AgentEvent =>
  ({ type: "failed", task: "t1", reason, detail: "nothing changed", say: { reason: { code, values: VALUES }, detail: { code: "after.nothingChanged", values: {} } } });
const task: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "export", at: 0 }];

let root: HTMLElement;
let intents: Intent[];
let show: (state: OverlayState) => void;
const after = (inputs: OverlayInput[], uiLocale: "en" | "zh-CN" = "zh-CN"): OverlayState => ({ ...inputs.reduce(reduce, initialState({ uiLocale })), view: "panel" });
const part = (name: string): string => root.querySelector(`[data-part=${name}]`)?.textContent ?? "";
const opened = (): Intent[] => {
  root.querySelectorAll<HTMLElement>("[data-part=ask-foot] button").forEach((each) => each.click());
  return intents.filter(({ type }) => type === "openPane" || type === "openWelcome");
};

beforeEach(() => {
  root = document.createElement("main");
  document.body.replaceChildren(root);
  intents = [];
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, async () => []);
});

describe("a failure the bridge gives a code", () => {
  it.each(Object.keys(messages.failed))("%s is told in the interface's language and opens the page that can mend it", (key) => {
    show(after([...task, failed(`failed.${key}`)]));
    const own = zhCN.bridge.failed[key as keyof typeof zhCN.bridge.failed];
    expect(part("answer")).toBe(own.replace(/\{\w+\}/g, "E1"));
    expect(part("detail")).toBe("没有任何改动");
    expect(opened()).toEqual(MODELS.includes(key) ? [{ type: "openPane", pane: "models" }] : []);
  });

  it.each([
    ["chatgpt.signInAgain", true], ["chatgpt.notAccepted", true], ["chatgpt.limit", true], ["chatgpt.notEligible", true], ["chatgpt.notAllowed", true],
    ["chatgpt.planOff", true], ["chatgpt.unsupported", true], ["core.chatgpt.signedOut", true], ["core.chatgpt.planOff", true], ["core.chatgpt.damaged", true],
    ["core.chatgpt.keychainRefused", true], ["core.chatgpt.keychain", true], ["chatgpt.unreached", false], ["chatgpt.unavailable", false], ["chatgpt.brokeOff", false],
  ])("%s of a ChatGPT plan opens the page with the sign-in: %s, and says nothing about a key", (code, opens) => {
    show(after([...task, failed(code)]));
    expect(root.textContent).not.toContain(zhCN.onboarding.recoveryModelsHint);
    expect(opened()).toEqual(opens ? [{ type: "openPane", pane: "models" }] : []);
  });

  it("is judged by its code, whatever words stand in it", () => {
    show(after([...task, failed("failed.savePlace", "The microphone and the accessibility settings of the model")]));
    expect(opened()).toEqual([]);
  });

  it.each([["none", undefined], ["a later one", "failed.laterKind"], ["one of an object", "failed.constructor"], ["a group", "failed"]])(
    "falls back to the English sentence and its words for %s", (_, code) => {
      const event = failed(code ?? "", "The model key is wrong");
      show(after([...task, code === undefined ? { ...event, say: undefined } as unknown as AgentEvent : event]));
      expect(part("answer")).toBe("The model key is wrong");
      expect(opened()).toEqual([{ type: "openPane", pane: "models" }]);
    });

  it("stays translated when a new task was begun and the earlier one is picked up again", () => {
    show(after([...task, failed("failed.busy"), { type: "ui/newTask" }, { type: "ui/open", followUp: true }]));
    expect(root.querySelector(".turn-summary")?.textContent).toBe(zhCN.bridge.failed.busy);
  });

  it("stays translated as an earlier turn, and follows a change of the language", () => {
    const state = after([...task, failed("failed.busy"), { type: "ui/submit", task: "t1", text: "again", at: 1 }]);
    show(state);
    expect(root.querySelector(".turn-summary")?.textContent).toBe(zhCN.bridge.failed.busy);
    show({ ...state, uiLocale: "en" });
    expect(root.querySelector(".turn-summary")?.textContent).toBe(messages.failed.busy);
  });

  it("goes into the history as the person read it", () => {
    const running = after(task);
    const record = windowEffects(running, reduce(running, failed("failed.busy"))).find(({ type }) => type === "record");
    expect(record).toMatchObject({ entry: { summary: zhCN.bridge.failed.busy } });
  });

  it("is told when the helper ends", () => {
    const say = { reason: { code: "failed.helperEnded", values: {} } };
    show({ ...after([...task, { type: "helper_ended", reason: "in English", say }]), view: "pill" });
    expect(root.textContent).toContain(zhCN.bridge.failed.helperEnded);
  });
});

describe("a sentence within a sentence", () => {
  const outer = (said: string | { code: string; values: Record<string, string> }) => ({ code: "failed.modelRefused", values: { said } });

  it("is in the same language", () => expect(bridgeWords(outer({ code: "failed.busy", values: {} }), "zh-CN")).toBe(`模型拒绝了请求：${zhCN.bridge.failed.busy}`));
  it("may be anyone's words", () => expect(bridgeWords(outer("{said} خطأ $1"), "zh-CN")).toBe("模型拒绝了请求：{said} خطأ $1"));
  it("that is not known leaves the whole in English", () => expect(bridgeWords(outer({ code: "failed.later", values: {} }), "zh-CN")).toBeNull());
});
