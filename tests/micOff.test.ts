import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { initialState, type OverlayState, type Preferences } from "../src/core/overlayState";
import type { AgentEvent } from "../src/core/protocol";
import { Controller, QUIET_MS, QUIET_WAIT_MS, VOICE_CONNECT_MS } from "../src/ui/controller";
import { loadMicOff, saveMicOff } from "../src/ui/micOff";
import { VoiceLink, type SpeechSource } from "../src/ui/voice";

/** The core's rule for Cloud voice's microphone (src-tauri/src/voice/duplex.rs): `voice_ready` opens it when it was asked for. */
let asked: boolean;
let cloudMic: boolean;
let dictationMic: boolean;
let deliver: (event: AgentEvent) => void;
let hears: (on: boolean | null) => void;
let bar: Controller;
let kept: Map<string, string>;
let offs: number;
/** The bridge was told to turn voice on since the page was loaded: only then can it answer, also late. */
let told: boolean;

const cloud = (on: boolean, connected = on, reason = ""): void => {
  if (!on) cloudMic = false;
  else if (asked || cloudMic) dictationMic = false; // the core ends dictation for a voice that is still wanted
  deliver({ type: "live_voice", on, connected, spent_usd: 0, reason });
};
/** The models are loaded: the bridge says so, and the core opens the microphone. */
const ready = (): void => {
  if (asked) cloudMic = true;
  asked = false;
  if (cloudMic) deliver({ type: "voice_listening" });
};
const micOpen = (): boolean => cloudMic || dictationMic;
const clickMic = (): void => bar.handle({ type: "toggleMic" });
const opens = async (): Promise<void> => {
  bar.handle({ type: "open" });
  await vi.advanceTimersByTimeAsync(0);
};

const build = (preferences: Preferences = {}): void => {
  asked = cloudMic = dictationMic = told = false;
  offs = 0;
  const source: SpeechSource = {
    available: true, tellsSound: true, stop: () => { dictationMic = false; },
    start: (_text, _ended, onSound = () => {}) => { [dictationMic, hears] = [true, onSound]; },
  };
  const voice = new VoiceLink(source, { heard: (text) => bar.hear(text), submit: (text) => bar.handle({ type: "submit", text }), sound: () => bar.awaitQuiet() });
  const storage = { getItem: (key: string) => kept.get(key) ?? null, setItem: (key: string, value: string) => void kept.set(key, value) };
  bar = new Controller({
    transport: {
      send: (line) => {
        if (line.type !== "set_live_voice") return;
        asked = line.on;
        told ||= line.on;
        if (line.on) return;
        cloudMic = false;
        offs++;
      },
      onEvent: (listener) => { deliver = listener; return () => {}; },
    },
    render: (state: OverlayState) => { voice.update(state); saveMicOff(storage, state); },
    clock: () => 0, newTaskId: () => "t1", openPane: () => {}, voiceOnOpen: async () => "gemini", dictationHears: () => voice.hearing,
    preferences: { ...preferences, ...loadMicOff(storage) },
  });
};
const quiet = async (): Promise<void> => {
  hears(false);
  await vi.advanceTimersByTimeAsync(QUIET_MS);
};
/** Whatever was under way comes to its end, and time goes by: no microphone may open, and the bar shows none. */
const staysOff = async (): Promise<void> => {
  for (const happens of [ready, () => cloud(true, false), () => cloud(true), ready, () => cloud(false), () => cloud(false, false, "limit")]) {
    if (told) happens();
    expect([micOpen(), bar.current.micOn, bar.current.liveVoice.on, bar.current.liveVoice.opening]).toEqual([false, false, false, undefined]);
    await vi.advanceTimersByTimeAsync(QUIET_WAIT_MS + VOICE_CONNECT_MS);
    expect(micOpen()).toBe(false);
  }
};

beforeEach(() => {
  vi.useFakeTimers();
  kept = new Map();
  build();
});
afterEach(() => {
  bar.dispose();
  vi.useRealTimers();
});

it.each<[string, () => Promise<void> | void]>([
  ["dictation listens and Cloud voice waits for quiet", () => hears(false)],
  ["there is sound and the wait has an end", () => hears(true)],
  ["Cloud voice was asked for", quiet],
  ["the speech models load", async () => { await quiet(); deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "", loading: true }); }],
  ["the bridge restarts and says off first", async () => { await quiet(); cloud(false); }],
  ["dictation called voice back", async () => { await quiet(); hears(true); }],
  ["Cloud voice ended and gave the microphone back", async () => { await quiet(); cloud(true); ready(); cloud(false, false, "limit"); }],
])("turned off while %s, no microphone opens", async (_, reached) => {
  await opens();
  await reached();
  clickMic();
  await staysOff();
});

it("turned off, it stays off through closing, opening, a task and a page loaded again", async () => {
  await opens();
  await quiet();
  clickMic();
  bar.handle({ type: "close" });
  await opens();
  await staysOff();
  bar.handle({ type: "submit", text: "export the sheet" });
  deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
  await opens();
  await staysOff();
  bar.dispose();
  build();
  await opens();
  await staysOff();
});

it("turned on again it listens at once, also when the voice that was called off still answers", async () => {
  await opens();
  await quiet();
  clickMic();
  clickMic();
  expect([dictationMic, bar.current.micOn]).toEqual([true, true]);
  for (const happens of [() => cloud(true, false), ready, () => cloud(true), () => cloud(false)]) {
    happens();
    expect([dictationMic, cloudMic, bar.current.micOn, bar.current.liveVoice.on]).toEqual([true, false, true, false]);
  }
});

it("turned on again it is on for the page loaded next, and the next opening brings Cloud voice", async () => {
  await opens();
  clickMic();
  clickMic();
  bar.dispose();
  build();
  await opens();
  await quiet();
  expect(asked).toBe(true);
});

it("turned on again after the page was loaded, it stays on for the next opening too", async () => {
  await opens();
  clickMic();
  bar.dispose();
  build();
  await opens();
  clickMic();
  bar.handle({ type: "close" });
  await opens();
  expect([dictationMic, bar.current.micOn]).toEqual([true, true]);
});

it("turned off with no voice on its way, one that comes on all the same is refused", async () => {
  await opens();
  clickMic();
  cloud(true, false);
  expect([offs, bar.current.liveVoice.on]).toEqual([1, false]);
  cloud(false);
  expect(offs).toBe(1);
});

it("Cloud voice's own switch still turns it on", async () => {
  await opens();
  await quiet();
  clickMic();
  bar.handle({ type: "toggleLiveVoice", provider: "gemini" });
  cloud(true, false);
  ready();
  expect([cloudMic, bar.current.liveVoice.on, bar.current.liveVoice.listening]).toEqual([true, true, true]);
});

it("the switch in Settings, not a kept click, decides for a page loaded again", () => {
  saveMicOff({ setItem: (key, value) => void kept.set(key, value) }, { ...initialState({ micOn: false }) });
  expect(loadMicOff({ getItem: (key) => kept.get(key) ?? null })).toEqual({});
});
