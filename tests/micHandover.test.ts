import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type OverlayState } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { Controller, QUIET_MS, QUIET_WAIT_MS, VOICE_CONNECT_MAX_MS, VOICE_CONNECT_MS } from "../src/ui/controller";
import { cloudLine } from "../src/ui/view";
import { VoiceLink, type SpeechSource } from "../src/ui/voice";

/** Dictation as the bar drives it: `says` reaches the bar only while it listens. */
class FakeDictation implements SpeechSource {
  readonly available = true;
  tellsSound = true;
  starts = 0;
  hears: (on: boolean | null) => void = () => {};
  ends: (reason: string) => void = () => {};
  private onText: ((text: string, final: boolean) => void) | null = null;
  get listening(): boolean {
    return this.onText !== null;
  }
  start(onText: (text: string, final: boolean) => void, ended = this.ends, onSound: (on: boolean | null) => void = this.hears): void {
    this.starts++;
    [this.onText, this.ends, this.hears] = [onText, ended, onSound];
  }
  stop(): void {
    this.onText = null;
    this.hears = () => {};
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
/** Dictation hears nothing for as long as Cloud voice waits for. */
const quiet = (): void => {
  dictation.hears(false);
  vi.advanceTimersByTime(QUIET_MS);
};
const opens = async (): Promise<void> => {
  bar.handle({ type: "open" });
  await settle();
  quiet();
};
/** Cloud voice took the microphone from dictation and hears. */
const cloudListens = async (): Promise<void> => {
  await opens();
  cloud(true, true);
  deliver({ type: "voice_listening" });
};

const build = (): void => {
  sent = [];
  dictation = new FakeDictation();
  voice = new VoiceLink(dictation, { heard: (text) => bar.hear(text), submit: (text) => bar.handle({ type: "submit", text }), sound: () => bar.awaitQuiet() });
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: (listener) => { deliver = listener; return () => {}; } },
    render: (state: OverlayState) => voice.update(state),
    clock: () => 0, newTaskId: () => "t1", openPane: () => {}, voiceOnOpen: async () => "gemini",
    dictationHears: () => voice.hearing,
  });
};
beforeEach(() => {
  vi.useFakeTimers();
  build();
});
afterEach(() => {
  bar.dispose();
  vi.useRealTimers();
});

describe("Cloud voice that starts while dictation has the microphone", () => {
  const waits = (): [unknown[], boolean] => [switches(), bar.current.liveVoice.opening !== undefined];
  beforeEach(async () => {
    bar.handle({ type: "open" });
    await settle();
  });

  it("is asked for once dictation has heard quiet for longer than a pause, counted from when its microphone is open", () => {
    vi.advanceTimersByTime(QUIET_MS * 2);
    expect(waits()).toEqual([[], true]);
    dictation.hears(false);
    vi.advanceTimersByTime(QUIET_MS - 1);
    expect(waits()).toEqual([[], true]);
    vi.advanceTimersByTime(1);
    expect(sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "gemini", voice_answers: true });
  });

  it("says what it waits for, until it is asked for", () => {
    expect(cloudLine(bar.current)).toContain("once it is quiet");
    quiet();
    expect(cloudLine(bar.current)).toBe("Starting cloud voice with Gemini.");
  });

  it("waits again after a sound, with or without words", () => {
    dictation.hears(false);
    vi.advanceTimersByTime(QUIET_MS - 1);
    dictation.hears(true);
    vi.advanceTimersByTime(QUIET_MS);
    dictation.hears(false);
    vi.advanceTimersByTime(QUIET_MS - 1);
    expect(switches()).toEqual([]);
    dictation.says("do", false); // words it had no sound for
    vi.advanceTimersByTime(QUIET_MS);
    expect(switches()).toEqual([]);
    dictation.says("Do", true); // too short to run: it stays in the box
    vi.advanceTimersByTime(QUIET_MS);
    expect(switches()).toEqual(["on"]);
  });

  it("does not wait for ever for the end of a sentence that the recognizer never tells", () => {
    dictation.hears(false);
    dictation.says("open the", false);
    vi.advanceTimersByTime(QUIET_WAIT_MS - 1);
    expect(switches()).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(sent).toEqual([expect.objectContaining({ on: true, voice_unheard: true })]);
  });

  it.each<[string, () => void]>([
    ["a sound", () => dictation.hears(true)],
    ["a word", () => dictation.says("do", false)],
  ])("is called back by %s before it is on, and asked for again in quiet", (_, speaks) => {
    quiet();
    speaks();
    cloud(false, false);
    expect([waits(), dictation.listening, dictation.starts]).toEqual([[["on", "dictating"], true], true, 1]);
    dictation.says("Do", true);
    quiet();
    expect(switches()).toEqual(["on", "dictating", "on"]);
  });

  it("comes on with the task that the dictated sentence starts, before it", () => {
    dictation.hears(false);
    dictation.hears(true);
    dictation.says(WHOLE, false);
    dictation.hears(false);
    vi.advanceTimersByTime(1500);
    dictation.says(WHOLE, true);
    expect(sent.map((line) => line.type)).toEqual(["set_live_voice", "start"]);
    expect([ran(), sent[0]]).toEqual([[WHOLE], expect.objectContaining({ on: true, voice_unheard: true })]);
  });

  it("does not come on with another agent's task", () => {
    dictation.hears(false);
    bar.handle({ type: "submit", text: "Export", remote: "r1" });
    vi.advanceTimersByTime(QUIET_WAIT_MS * 2);
    expect(waits()).toEqual([[], false]);
  });

  it("is not switched on with a task when no voice was on its way, and dictation takes nothing after the stop", () => {
    bar.handle({ type: "toggleLiveVoice" });
    dictation.says("something else", true);
    bar.handle({ type: "submit", text: WHOLE });
    expect([ran(), switches()]).toEqual([[WHOLE], []]);
  });

  it("stops waiting in a room that is never quiet, and then takes no sentence that is under way", () => {
    for (let n = 0; n < 12; n++) {
      dictation.hears(n % 2 === 0);
      vi.advanceTimersByTime(QUIET_WAIT_MS / 10);
    }
    expect(sent).toEqual([expect.objectContaining({ on: true, voice_unheard: true })]);
    dictation.hears(true);
    expect(switches()).toEqual(["on"]);
  });

  it("stops waiting after one such time in all, however often it was called back", () => {
    for (let n = 0; n < 3; n++) {
      quiet();
      vi.advanceTimersByTime(1400);
      dictation.hears(true);
      vi.advanceTimersByTime(200);
    }
    expect(sent.at(-1)).toMatchObject({ on: true, voice_unheard: true });
  });

  it("does not wait for a dictation that stopped on its own", () => {
    dictation.ends("No microphone was found.");
    expect(sent).toEqual([expect.objectContaining({ on: true, voice_unheard: true })]);
  });

  it.each<[string, () => void]>([
    ["closes the bar", () => bar.handle({ type: "close" })],
    ["clicks Cancel", () => bar.handle({ type: "toggleLiveVoice" })],
    ["turns the mic off", () => bar.handle({ type: "toggleMic" })],
  ])("is never asked for when the person %s first, and the bridge hears nothing of it", (_, act) => {
    dictation.hears(false);
    act();
    vi.advanceTimersByTime(QUIET_WAIT_MS * 2);
    expect(waits()).toEqual([[], false]);
  });

  it("waits for quiet again at the next opening, after an opening that was never quiet", async () => {
    dictation.hears(true);
    vi.advanceTimersByTime(QUIET_WAIT_MS);
    bar.handle({ type: "close" });
    cloud(false, false);
    bar.handle({ type: "open" });
    await settle();
    dictation.hears(false);
    expect(switches()).toEqual(["on", "overlay_closed"]);
  });

  it("may load its models for longer than the limit for connecting, and is limited once it is on", () => {
    quiet();
    deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "", loading: true });
    vi.advanceTimersByTime(VOICE_CONNECT_MS * 3);
    expect(waits()).toEqual([["on"], true]);
    cloud(true, false);
    vi.advanceTimersByTime(VOICE_CONNECT_MAX_MS);
    expect(switches()).toEqual(["on", "not_connected"]);
  });

  it("does not hear a refused late answer as its own", () => {
    quiet();
    dictation.says("do not", false);
    cloud(true, false);
    expect(switches()).toEqual(["on", "dictating", "overlay_closed"]);
    cloud(false, false);
    dictation.says(TAIL, true);
    expect([ran(), bar.current.draft]).toEqual([[], TAIL]);
  });
});

it("a dictation that ends in the middle of a sentence hears nothing", async () => {
  await opens();
  dictation.says("open the", false);
  dictation.ends("The recognizer broke off.");
  expect(voice.hearing).toBe("nothing");
});

it("a sound means nothing where no Cloud voice is on its way", async () => {
  await opens();
  cloud(false, false, "No key");
  bar.handle({ type: "toggleLiveVoice" });
  bar.handle({ type: "toggleLiveVoice" });
  const before = sent.length;
  dictation.hears(true);
  expect([dictation.listening, sent.length]).toEqual([false, before]);
});

it("a dictation that cannot tell what it hears is not waited for, and vouches for nothing", async () => {
  dictation.tellsSound = false;
  await opens();
  expect(sent).toEqual([expect.objectContaining({ on: true, voice_unheard: true })]);
});

describe("words the person erases", () => {
  beforeEach(async () => {
    bar.handle({ type: "open" });
    await settle();
    dictation.hears(false);
  });

  it("start the wait for quiet over with dictation, and what follows them does not run", () => {
    dictation.says("do not", false);
    vi.advanceTimersByTime(QUIET_MS - 1);
    bar.handle({ type: "typed", text: "" });
    expect([dictation.starts, voice.hearing]).toEqual([2, "opening"]);
    vi.advanceTimersByTime(QUIET_MS);
    expect(switches()).toEqual([]);
    dictation.says(TAIL, true);
    expect([ran(), voice.held]).toEqual([[], expect.stringContaining("erased")]);
  });

  it("leave the next sentence in the box once, also when Cloud voice ended before them", async () => {
    quiet();
    cloud(true, true);
    cloud(false, false, "limit");
    dictation.says("do not", false);
    bar.handle({ type: "typed", text: "" });
    dictation.says(TAIL, true);
    dictation.says(WHOLE, true);
    expect(ran()).toEqual([WHOLE]);
  });
});

describe("a long request begun soon after the bar opened", () => {
  /** Word after word for `speech` ms, then `pause` ms of quiet, for each pair; the recognizer ends it after 1.5 s without words. */
  const speaks = async (...parts: [number, number][]): Promise<void> => {
    let words = 0;
    for (const [speech, pause] of parts) {
      dictation.hears(true);
      for (let t = 0; t < speech; t += 400) {
        dictation.says(`word ${++words}`, false);
        await vi.advanceTimersByTimeAsync(400);
        if (switches().at(-1) === "on") cloud(true, true); // the bridge has answered by now
      }
      dictation.hears(false);
      await vi.advanceTimersByTimeAsync(pause);
    }
    dictation.says(WHOLE, true);
  };

  it.each<[string, [number, number][]]>([
    ["11 s", [[11_000, 1500]]],
    ["25 s", [[25_000, 1500]]],
    ["pauses, 20 s in all", [[4000, 1400], [6000, 700], [5000, 1200], [2000, 1500]]],
  ])("is dictation's to the end, and Cloud voice comes on with its task: %s", async (_, parts) => {
    bar.handle({ type: "open" });
    await settle();
    dictation.hears(false);
    await vi.advanceTimersByTimeAsync(600);
    await speaks(...parts);
    expect(sent.map((line) => line.type)).toEqual(["set_live_voice", "start"]);
    expect([ran(), dictation.starts]).toEqual([[WHOLE], 1]);
  });

  it("calls back a voice that was asked for as the limit ran out before its first word", async () => {
    bar.handle({ type: "open" });
    await settle();
    dictation.hears(true);
    await vi.advanceTimersByTimeAsync(QUIET_WAIT_MS);
    expect(switches()).toEqual(["on"]);
    await speaks([11_000, 1500]);
    expect([switches(), ran()]).toEqual([["on", "dictating", "on"], [WHOLE]]);
  });

  it("lets Cloud voice take over at once when it ends in the box, after the limit", async () => {
    bar.handle({ type: "open" });
    await settle();
    dictation.hears(true);
    for (const words of ["Calc", "Calcul", "Calculator"]) {
      dictation.says(words, false);
      await vi.advanceTimersByTimeAsync(QUIET_WAIT_MS - 1);
    }
    expect(switches()).toEqual([]);
    dictation.says("Calculator", true);
    expect(switches()).toEqual(["on"]);
  });
});

describe("a sentence with a pause after its start, begun at any moment of the opening", () => {
  // The bridge answers 0.2 s after it is asked; from "on" the microphone is Cloud voice's.
  const ANSWERS_MS = 200;
  it.each([300, 700, 1000, 1500])("is dictation's whole or not at all, with a pause of %i ms", async (pause) => {
    const split: number[] = [];
    for (let begins = 0; begins <= 4000; begins += 50) {
      bar.dispose();
      build();
      bar.handle({ type: "open" });
      await settle();
      dictation.hears(false);
      const said = [begins, begins + 350, begins + 350 + pause, begins + 1550 + pause]; // on, off, on, off
      let asked: number | null = null;
      const listened: boolean[] = [];
      for (let t = 0; t <= 8000; t += 50) {
        const at = said.indexOf(t);
        if (at >= 0) dictation.hears(at % 2 === 0);
        if (at === 0 || at === 2) listened.push(dictation.listening);
        if (switches().at(-1) === "on") asked ??= t;
        else asked = null;
        if (asked !== null && t - asked === ANSWERS_MS) cloud(true, true);
        await vi.advanceTimersByTimeAsync(50);
      }
      if (listened[0] && !listened[1]) split.push(begins);
    }
    expect(split).toEqual([]);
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

  it("stays in the box after the limit for connecting", async () => {
    await opens();
    cloud(true, false);
    deliver({ type: "voice_listening" });
    vi.advanceTimersByTime(VOICE_CONNECT_MAX_MS);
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

describe("the Settings switch for the microphone", () => {
  const setting = (micOn: boolean): void => bar.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" }, micOn } });
  const nothing = (): void => {
    vi.advanceTimersByTime(QUIET_WAIT_MS * 2);
    expect([switches().filter((what) => what === "on"), dictation.listening]).toEqual([[], false]);
  };

  it("turned off while Cloud voice waits for quiet, ends the wait and dictation", async () => {
    bar.handle({ type: "open" });
    await settle();
    dictation.hears(false);
    setting(false);
    nothing();
  });

  it("off, lets no opening and no task begin to listen", async () => {
    setting(false);
    await opens();
    nothing();
    bar.handle({ type: "submit", text: "export the sheet" });
    deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
    await opens();
    nothing();
  });

  it("off, a click on the mic listens for that opening, and brings no Cloud voice", async () => {
    setting(false);
    await opens();
    bar.handle({ type: "toggleMic" });
    quiet();
    expect([dictation.listening, switches()]).toEqual([true, []]);
    dictation.says(WHOLE, true);
    expect([ran(), switches()]).toEqual([[WHOLE], []]);
  });

  it("off, a voice that the person switched on and that ends gives dictation nothing", async () => {
    setting(false);
    await opens();
    bar.handle({ type: "toggleLiveVoice", provider: "qwen" });
    cloud(true, true);
    cloud(false, false, "limit");
    expect(dictation.starts).toBe(0);
  });
});
