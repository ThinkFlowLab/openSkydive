import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce } from "../src/core/overlayState";
import { VoiceLink, WebSpeechSource } from "../src/ui/voice";

/** How the browser's recogniser ends: what it says after how long, and whether it heard something first. */
interface Ending {
  error?: string;
  after?: number;
  hears?: string;
}
/** More starts than any test needs: a restart loop ends here. */
const ROUNDS = 50;

let starts: number;
let refusesStart: boolean;
let current: Recognition | null;
class Recognition {
  continuous = true;
  interimResults = false;
  lang = "";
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
function ends(times: number, { error, after = 5, hears }: Ending): void {
  for (let round = 0; round < Math.min(times, ROUNDS) && current !== null; round++) {
    const recognition: Recognition = current;
    current = null;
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
let heard: string[];

beforeEach(() => {
  vi.useFakeTimers();
  [starts, refusesStart, current, told, heard] = [0, false, null, [], []];
  source = new WebSpeechSource({ webkitSpeechRecognition: Recognition }, "en-US");
  voice = new VoiceLink(source, { heard: (text) => void heard.push(text), submit: () => {}, ended: (why) => void told.push(why) });
  voice.update(open);
});
afterEach(() => void vi.useRealTimers());

describe("dictation in the web view", () => {
  it.each([
    ["not-allowed", 1, "Let desktop apps access your microphone"],
    ["service-not-allowed", 1, "speech service"],
    ["language-not-supported", 1, "My language"],
    ["network", 3, "internet connection"],
    ["audio-capture", 3, "microphone"],
    ["aborted", 3, "Dictation keeps stopping"],
  ])("stops after %s and says why, after %i starts", (error, tries, says) => {
    ends(ROUNDS, { error });
    expect(starts).toBe(tries);
    expect(told).toEqual([source.stopped]);
    expect(source.stopped).toContain(says);
    expect(source.stopped).toContain("Turn the mic off and on, or reopen the bar, to try again. You can type instead.");
    expect(source.available).toBe(true);
  });

  it("stops when it fails slowly as well", () => {
    ends(ROUNDS, { error: "network", after: 20_000 });
    expect([starts, told.length]).toEqual([3, 1]);
  });

  it.each([{}, { error: "no-speech" }])("stops when it ends at once again and again: %o", (ending) => {
    ends(ROUNDS, ending);
    expect([starts, told.length]).toEqual([3, 1]);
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
    expect([starts, told]).toEqual([6, []]);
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

  it("says nothing about an error that comes after the person stopped it", () => {
    const recognition = current;
    voice.update(micOff);
    recognition?.onerror?.({ error: "aborted" });
    recognition?.onend?.();
    expect([starts, told, source.stopped]).toEqual([1, [], null]);
  });
});
