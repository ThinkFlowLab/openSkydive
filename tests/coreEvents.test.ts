import { describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayState } from "../src/core/overlayState";
import { parseEvent } from "../src/core/protocol";
import { messageWords, saidWords } from "../src/ui/ownWords";
import messages from "../bridge/openskydive_bridge/messages.json";
import english from "../src/i18n/en.json";
import { textIn } from "../src/i18n";

const heard = (state: OverlayState, line: object): OverlayState => reduce(state, parseEvent(JSON.stringify({ dir: "event", ...line }))!);
const working = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "go", at: 0 }] as const;
const task = (): OverlayState => working.reduce<OverlayState>(reduce, initialState({ uiLocale: "zh-CN" }));

describe("what the core says of a task", () => {
  const failed = (reason: string, say: object): OverlayState => heard(task(), { type: "failed", task: "t1", reason, detail: "", say: { reason: say } });

  it("is shown in the interface's language, with the system's error as it came", () => {
    const state = failed("Couldn't start the agent: os error 2", { code: "core.task.notStarted", values: { error: "os error 2" } });
    expect([messageWords(state), state.message]).toEqual(["无法启动助手：os error 2", "Couldn't start the agent: os error 2"]);
  });

  it.each([
    ["a code this page does not know", { code: "core.task.later", values: {} }],
    ["a value that is missing", { code: "core.task.notStarted", values: {} }],
    ["values that are no values", { code: "core.task.seesLess", values: { error: [] } }],
    ["no code", undefined],
  ])("is the English sentence for %s", (_, say) => expect(messageWords(failed("It broke.", say as object))).toBe("It broke."));

  it("is shown when the bridge passes it on within its own sentence, with one full stop", () => {
    const why = { code: "core.dictation.noMicrophone", values: {} };
    const state = failed("Voice connection failed. No microphone was found.", { code: "voiceOff.deviceFailed", values: { why } });
    expect(messageWords(state)).toBe("云端语音已停止：未找到麦克风。请检查音频设备，然后重新开启云端语音。");
  });
});

it("says that the bar cannot be clicked in the interface's language, with the reason within it", () => {
  const message = { text: "Esc may still be held (x)", say: { code: "core.task.stuckEsc", values: { error: "x" } } };
  const line = { type: "hands", task: "t1", agreement: "a1", state: "free", notice: "Stuck." };
  const state = heard(task(), { ...line, say: { notice: { code: "core.task.stuck", values: { message } } } });
  expect(saidWords(state, "handsNotice")).toBe("无法恢复 openSkydive 的点击：Esc 键可能仍被占用（x）。如果一直如此，请重新启动。");
  expect(saidWords(heard(task(), line), "handsNotice")).toBe("Stuck.");
});

describe("the note that voice was lost", () => {
  const off = { type: "live_voice", on: false, connected: false, spent_usd: 0 };
  const lost = (say?: object): OverlayState => heard(initialState({ uiLocale: "zh-CN" }), { ...off, reason: "Gone.", ...(say && { say: { reason: say } }) });

  it("stays when the next bridge says that voice is off, by its code", () => {
    const next = heard(lost({ code: "bar.said.voiceLost", values: {} }), { ...off, reason: "" });
    expect(saidWords(next, "voiceNote")).toBe(textIn("zh-CN").bar.said.voiceLost);
  });

  it("goes for any other reason", () => {
    for (const say of [undefined, { code: "voiceOff.private", values: {} }]) expect(saidWords(heard(lost(say), { ...off, reason: "" }), "voiceNote")).toBe("");
  });
});

it("has no group of the bridge's sentences by the name of one of the pages", () => {
  expect(Object.keys(messages).filter((group) => group in english)).toEqual([]);
});
