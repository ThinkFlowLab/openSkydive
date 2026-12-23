import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type OverlayState } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { Controller, VOICE_CONNECT_MS } from "../src/ui/controller";
import { VoiceLink, type SpeechSource } from "../src/ui/voice";

/** Dictation as the bar drives it: `says` reaches the bar only while it listens. */
class FakeDictation implements SpeechSource {
  readonly available = true;
  starts = 0;
  private onText: ((text: string, final: boolean) => void) | null = null;
  get listening(): boolean {
    return this.onText !== null;
  }
  start(onText: (text: string, final: boolean) => void): void {
    this.starts++;
    this.onText = onText;
  }
  stop(): void {
    this.onText = null;
  }
  says(text: string, final: boolean): void {
    this.onText?.(text, final);
  }
}

const TAIL = "delete the second note";
const WHOLE = `do not ${TAIL}`;

let sent: AgentCommand[];
let deliver: (event: AgentEvent) => void;
let dictation: FakeDictation;
let voice: VoiceLink;
let bar: Controller;

const settle = async (): Promise<void> => void (await vi.advanceTimersByTimeAsync(0));
const cloud = (on: boolean, connected: boolean, reason = ""): void => deliver({ type: "live_voice", on, connected, spent_usd: 0, reason });
const ran = (): string[] => sent.flatMap((line) => (line.type === "start" || line.type === "follow_up" ? [line.text] : []));
const switches = (): unknown[] => sent.flatMap((line) => (line.type === "set_live_voice" ? [line.on ? "on" : line.why] : []));
const opens = async (): Promise<void> => {
  bar.handle({ type: "open" });
  await settle();
};
/** Cloud voice took the microphone from dictation and hears. */
const cloudListens = async (): Promise<void> => {
  await opens();
  cloud(true, true);
  deliver({ type: "voice_listening" });
};

beforeEach(() => {
  vi.useFakeTimers();
  sent = [];
  dictation = new FakeDictation();
  voice = new VoiceLink(dictation, { heard: (text) => bar.hear(text), submit: (text) => bar.handle({ type: "submit", text }) });
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: (listener) => { deliver = listener; return () => {}; } },
    render: (state: OverlayState) => voice.update(state),
    clock: () => 0, newTaskId: () => "t1", openPane: () => {}, voiceOnOpen: async () => "gemini",
  });
});
afterEach(() => {
  bar.dispose();
  vi.useRealTimers();
});

describe("a sentence dictation has begun while Cloud voice starts", () => {
  it("is finished by dictation, and Cloud voice does not start for this opening", async () => {
    await opens();
    dictation.says("do not", false);
    expect(switches()).toEqual(["on", "dictating"]);
    cloud(false, false);
    expect([dictation.starts, dictation.listening, bar.current.liveVoice.note]).toEqual([1, true, expect.stringContaining("dictation")]);
    dictation.says(WHOLE, false);
    dictation.says(WHOLE, true);
    expect([ran(), switches()]).toEqual([[WHOLE], ["on", "dictating"]]);
  });

  it("is not run when the bridge had already turned voice on: what dictation hears next waits for a look", async () => {
    await opens();
    dictation.says("do not", false);
    cloud(true, false);
    cloud(false, false);
    dictation.says(TAIL, true);
    expect([ran(), bar.current.draft]).toEqual([[], TAIL]);
  });

  it("leaves Cloud voice for the next opening", async () => {
    await opens();
    dictation.says("do not", false);
    cloud(false, false);
    bar.handle({ type: "close" });
    await opens();
    expect([switches(), bar.current.liveVoice.note]).toEqual([["on", "dictating", "on"], ""]);
  });

  it("gives way as well when the person used the switch", async () => {
    await opens();
    cloud(false, false, "No key");
    bar.handle({ type: "toggleLiveVoice", provider: "qwen" });
    dictation.says("do not", false);
    expect(switches()).toEqual(["on", "on", "dictating"]);
  });

  it("is not begun by silence", async () => {
    await opens();
    dictation.says(" ", false);
    expect(switches()).toEqual(["on"]);
  });
});

describe("the first sentence dictation hears after Cloud voice ended", () => {
  const endings: [string, () => void][] = [
    ["its spending cap", () => cloud(false, false, "Cloud voice turned off: it reached $5.00 in the last hour")],
    ["its bridge was lost", () => cloud(false, false, "Voice stopped with the agent. Turn Cloud voice on again.")],
  ];
  it.each(endings)("stays in the box after %s, with a note, and the next one runs", async (_, ends) => {
    await cloudListens();
    ends();
    expect(dictation.listening).toBe(true);
    dictation.says(TAIL, true);
    expect([ran(), bar.current.draft]).toEqual([[], TAIL]);
    expect(voice.held).toContain(`“${TAIL}”`);
    expect(voice.held).toContain("start");
    dictation.says(WHOLE, true);
    expect(ran()).toEqual([WHOLE]);
  });

  it("stays in the box after the 10 s limit", async () => {
    await opens();
    cloud(true, false);
    deliver({ type: "voice_listening" });
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    dictation.says(TAIL, true);
    expect([switches(), ran(), bar.current.draft]).toEqual([["on", "not_connected"], [], TAIL]);
  });

  it("runs from the box when the person presses Run", async () => {
    await cloudListens();
    cloud(false, false, "limit");
    dictation.says(TAIL, true);
    bar.handle({ type: "submit", text: bar.current.draft });
    expect([ran(), bar.current.midSentence]).toEqual([[TAIL], false]);
  });

  it("leaves the mic the person's: turned off after it, it stays off at the next opening", async () => {
    await cloudListens();
    cloud(false, false, "limit");
    expect([bar.current.micOn, bar.current.micTaken]).toEqual([true, false]);
    bar.handle({ type: "toggleMic" });
    bar.handle({ type: "close" });
    await opens();
    expect([bar.current.micOn, dictation.listening]).toEqual([false, false]);
  });

  it.each<[string, () => void]>([
    ["opens the bar again", () => { bar.handle({ type: "close" }); bar.handle({ type: "open" }); }],
    ["turns the mic off and on", () => { bar.handle({ type: "toggleMic" }); bar.handle({ type: "toggleMic" }); }],
  ])("runs once the person %s", async (_, act) => {
    await cloudListens();
    cloud(false, false, "limit");
    act();
    dictation.says(WHOLE, true);
    expect(ran()).toEqual([WHOLE]);
  });

  it("runs as ever when Cloud voice was refused before it had the microphone", async () => {
    await opens();
    cloud(false, false, "Cloud voice reached its limit");
    dictation.says(WHOLE, true);
    expect([dictation.starts, ran()]).toEqual([1, [WHOLE]]);
  });
});

describe("Cloud voice that ends behind a finished task", () => {
  it.each([false, true])("starts no dictation (panel expanded while it ran: %s)", async (expanded) => {
    await cloudListens();
    bar.handle({ type: "submit", text: "export the sheet" });
    if (expanded) bar.handle({ type: "open" });
    deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
    cloud(false, false, "Cloud voice turned off: it reached $5.00 in the last hour");
    expect([bar.current.phase, dictation.starts]).toEqual(["done", 1]);
    dictation.says("open calculator now", true);
    expect(ran()).toEqual(["export the sheet"]);
  });

  it("lets the person start it: a click on the mic, or opening the bar", async () => {
    await cloudListens();
    bar.handle({ type: "submit", text: "export the sheet" });
    deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
    cloud(false, false, "limit");
    bar.handle({ type: "open" });
    expect(dictation.listening).toBe(true);
    dictation.says("now email it", true);
    expect(ran()).toEqual(["export the sheet", "now email it"]);
  });
});

describe("a bar whose page is loaded again while a task runs", () => {
  const live = (events: unknown[]) => ({ command: { task: "t1", text: "export the sheet", mode: "act" as const }, fromAgent: false, elapsedMs: 0, events });
  const VOICE = [{ dir: "event", type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" }, { dir: "event", type: "voice_listening" }];

  it("shows that Cloud voice still has the microphone, and dictation stays off", () => {
    bar.pickUp(live(VOICE));
    expect([bar.current.liveVoice.on, bar.current.liveVoice.listening, dictation.starts]).toEqual([true, true, 0]);
  });

  it("starts no dictation when that voice ends, nor when the task does", () => {
    bar.pickUp(live(VOICE));
    cloud(false, false, "limit");
    deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
    expect(dictation.starts).toBe(0);
  });

  it("starts no dictation without a voice either, until the person opens the bar", () => {
    bar.pickUp(live([]));
    deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
    expect(dictation.starts).toBe(0);
    bar.handle({ type: "open" });
    expect(dictation.starts).toBe(1);
  });
});
