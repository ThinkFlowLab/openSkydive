import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce, type OverlayState } from "../src/core/overlayState";
import { VoiceLink, WebSpeechSource } from "../src/ui/voice";

/** How the browser's recogniser ends: what it says after how long, and whether it heard something first. */
interface Ending {
  error?: string;
  after?: number;
  hears?: string;
  /** It never said that it listens. */
  mute?: true;
}
/** The longest wait before a try, in seconds. */
const LONGEST_WAIT_S = 3;
/** More starts than any test needs: a restart loop ends here. */
const ROUNDS = 50;

let starts: number;
let refusesStart: boolean;
let current: Recognition | null;
class Recognition {
  continuous = true;
  interimResults = false;
  lang = "";
  onstart: (() => void) | null = null;
  onresult: ((event: unknown) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  start(): void {
    if (refusesStart) throw new Error("InvalidStateError");
    starts++;
    current = this;
  }
  stop(): void {
    if (current === this) current = null;
  }
}

/** The recogniser ends `times` times this way, as long as it is started again. */
function ends(times: number, { error, after = 5, hears, mute }: Ending): void {
  for (let round = 0; round < Math.min(times, ROUNDS); round++) {
    for (let second = 0; second < LONGEST_WAIT_S && current === null; second++) vi.advanceTimersByTime(1000);
    if (current === null) return;
    const recognition: Recognition = current;
    current = null;
    if (!mute) recognition.onstart?.();
    vi.advanceTimersByTime(after);
    if (hears !== undefined) recognition.onresult?.({ resultIndex: 0, results: [{ isFinal: false, 0: { transcript: hears } }] });
    if (error !== undefined) recognition.onerror?.({ error });
    recognition.onend?.();
  }
}

const open = reduce(initialState(), { type: "ui/open" });
const micOff = reduce(open, { type: "ui/toggleMic" });
let source: WebSpeechSource;
let voice: VoiceLink;
let told: string[];
let resumed: number;
let heard: string[];

beforeEach(() => {
  vi.useFakeTimers();
  [starts, refusesStart, current, told, heard, resumed] = [0, false, null, [], [], 0];
  source = new WebSpeechSource({ webkitSpeechRecognition: Recognition }, "en-US");
  voice = new VoiceLink(source, { heard: (text) => void heard.push(text), submit: () => {}, ended: (why) => void told.push(why), resumed: () => void resumed++ });
  voice.update(open);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("dictation in the web view", () => {
  it("says to check the internet connection only when the computer is offline", () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    ends(ROUNDS, { error: "network" });
    expect(told.at(-1)).toContain("Check the internet connection");
  });

  it.each([
    ["not-allowed", 1, "Let desktop apps access your microphone"],
    ["service-not-allowed", 1, "speech service"],
    ["language-not-supported", 1, "My language"],
    ["network", 3, "did not accept"],
    ["audio-capture", 3, "Let desktop apps access your microphone"],
    ["aborted", 3, "Dictation keeps stopping"],
  ])("stops after %s and says why, after %i starts", (error, tries, says) => {
    ends(ROUNDS, { error });
    expect(starts).toBe(tries);
    expect(told).toHaveLength(tries);
    expect(told.at(-1)).toBe(source.stopped);
    expect(source.stopped).toContain(says);
    expect(source.stopped).toContain("Turn the mic off and on, or reopen the bar, to try again. You can type instead.");
    expect(source.available).toBe(true);
  });

  it("stops when it fails slowly as well", () => {
    ends(ROUNDS, { error: "network", after: 20_000 });
    expect([starts, told.length]).toEqual([3, 3]);
  });

  it.each([{}, { error: "no-speech" }])("stops when it ends at once again and again: %o", (ending) => {
    ends(ROUNDS, ending);
    expect([starts, told.length]).toEqual([3, 3]);
  });

  it.each([
    ["silence", { error: "no-speech", after: 8000 }],
    ["a noise without words", { after: 500 }],
    ["words", { hears: "open", after: 100 }],
    ["words and then an error", { hears: "open", error: "network" }],
  ])("goes on listening after %s", (_, ending) => {
    ends(20, ending);
    expect([starts, told, source.stopped]).toEqual([21, [], null]);
  });

  it("counts only failures in a row", () => {
    ends(2, { error: "network" });
    ends(1, { error: "no-speech", after: 8000 });
    ends(2, { error: "network" });
    vi.advanceTimersByTime(3000);
    expect([starts, source.stopped]).toEqual([6, expect.stringContaining("trying again")]);
  });

  it("waits longer before each try, says that it tries again, and listens once it can", () => {
    ends(1, { error: "network" });
    expect(source.stopped).toBe("The speech service did not accept dictation’s connection. This can happen while the internet works. Not listening, trying again\u2026");
    expect(told).toEqual([source.stopped]);
    vi.advanceTimersByTime(999);
    expect(starts).toBe(1);
    vi.advanceTimersByTime(1);
    expect(starts).toBe(2);
    ends(1, { error: "network", mute: true });
    vi.advanceTimersByTime(2999);
    expect([starts, resumed]).toEqual([2, 0]);
    vi.advanceTimersByTime(1);
    expect([starts, source.stopped]).toEqual([3, expect.stringContaining("trying again")]);
    current?.onstart?.();
    expect([source.stopped, resumed]).toEqual([null, 1]);
    current?.onstart?.();
    expect(resumed).toBe(1);
  });

  it("holds the next sentence after it was deaf: its start may be missing", () => {
    ends(1, { error: "network" });
    vi.advanceTimersByTime(1000);
    current?.onstart?.();
    current?.onresult?.({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: "delete the second note" } }] });
    expect(voice.held).toContain("its start may be missing");
  });

  it.each<[string, OverlayState]>([
    ["turns the mic off", micOff],
    ["types", reduce(open, { type: "ui/typed", text: "open" })],
    ["closes the bar", initialState()],
    ["turns Cloud voice on", { ...open, liveVoice: { ...open.liveVoice, on: true } }],
  ])("does not try again once the person %s", (_, state) => {
    ends(1, { error: "network" });
    voice.update(state);
    expect(source.stopped).toBeNull();
    vi.advanceTimersByTime(60_000);
    expect([starts, source.stopped]).toEqual([1, null]);
  });

  it("tries at once, and only once, when the person turns the mic off and on during a wait", () => {
    ends(1, { error: "network" });
    voice.update(micOff);
    voice.update(open);
    expect([starts, source.stopped]).toEqual([2, null]);
    vi.advanceTimersByTime(60_000);
    expect(starts).toBe(2);
  });

  it("says why it was refused also when no end follows, and leaves a late refusal alone", () => {
    const recognition = current;
    recognition?.onerror?.({ error: "not-allowed" });
    expect([source.stopped, told.length]).toEqual([expect.stringContaining("may not use the microphone"), 1]);
    voice.update(micOff);
    voice.update(open);
    recognition?.onerror?.({ error: "not-allowed" });
    recognition?.onend?.();
    expect([starts, source.stopped, told.length]).toEqual([2, null, 1]);
  });

  it("starts again only when the person asks, and then works", () => {
    ends(ROUNDS, { error: "not-allowed" });
    voice.update(open);
    expect(starts).toBe(1);
    voice.update(micOff);
    voice.update(open);
    expect([starts, source.stopped]).toEqual([2, null]);
    ends(1, { hears: "open notes" });
    expect([heard, told.length]).toEqual([["open notes"], 1]);
  });

  it("says so when it cannot be started", () => {
    voice.update(micOff);
    refusesStart = true;
    voice.update(open);
    expect(told).toEqual([source.stopped]);
    expect(source.stopped).toContain("Dictation did not start");
  });

  it("keeps the reason also for a caller that does not ask to be told", () => {
    source.start(() => {});
    ends(ROUNDS, { error: "not-allowed" });
    expect([source.stopped, told]).toEqual([expect.stringContaining("may not use the microphone"), []]);
  });

  it.each<[string, () => void]>([
    ["the bar", () => new VoiceLink(source, { heard: () => {}, submit: () => {} }).update(open)],
    ["a caller of its own", () => source.start(() => {})],
  ])("listens again also when %s does not ask to be told", (_, starting) => {
    starting();
    ends(1, { error: "network" });
    vi.advanceTimersByTime(1000);
    current?.onstart?.();
    expect(source.stopped).toBeNull();
  });

  it("says nothing about an error that comes after the person stopped it", () => {
    const recognition = current;
    voice.update(micOff);
    recognition?.onerror?.({ error: "aborted" });
    recognition?.onend?.();
    expect([starts, told, source.stopped]).toEqual([1, [], null]);
  });
});
