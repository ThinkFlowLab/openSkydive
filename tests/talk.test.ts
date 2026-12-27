// Which voice the panel's microphone starts, and when it is greyed out.
import { beforeEach, describe, expect, it } from "vitest";
import { DICTATION, initialState, reduce, takesDictation, type OverlayInput, type OverlayState, type Talk } from "../src/core/overlayState";
import { micIntent } from "../src/core/shortcutRouter";
import { readTalk, TalkReader } from "../src/ui/talk";
import type { VoiceKey } from "../src/ui/voiceChecklist";
import { FakeVoiceSetup, settle } from "./fakeVoiceSetup";

const READY: Talk = { source: "qwen", ready: true, startsWithBar: false };
const MAIL: OverlayInput = { type: "ui/setPreferences", chosen: { sharing: { kind: "app", app: "Mail" } } };
const bar = (talk: Talk, ...then: OverlayInput[]): OverlayState =>
  ([{ type: "ui/open" }, { type: "ui/talk", talk }, ...then] as OverlayInput[]).reduce(reduce, initialState());
const on: OverlayInput = { type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" };

describe("the microphone", () => {
  it("starts dictation until a cloud voice is picked", () => {
    expect(takesDictation(bar(DICTATION))).toBe(true);
    expect(micIntent(bar(DICTATION))).toEqual({ type: "toggleMic" });
  });

  it("starts the picked voice with its pictures, and dictation stays quiet", () => {
    const state = { ...bar(READY), voicePictures: { qwen: { task: true, idle: false } } };
    expect(takesDictation(state)).toBe(false);
    expect(micIntent(state)).toEqual({ type: "toggleLiveVoice", provider: "qwen", screen: true, screenIdle: false });
  });

  it("sends no pictures and asks nothing until the person says so", () => {
    expect(micIntent(bar(READY))).toEqual({ type: "toggleLiveVoice", provider: "qwen", screen: false, screenIdle: false });
    expect(initialState().asksGptLive).toBe(false);
  });

  it("starts no dictation by itself in an open, quiet bar, whatever changes in Settings", () => {
    const quiet = bar(READY);
    for (const talk of [{ ...READY, startsWithBar: true }, DICTATION]) {
      const changed = reduce(quiet, { type: "ui/talk", talk });
      expect(takesDictation(changed)).toBe(false);
      expect(takesDictation(reduce(changed, { type: "ui/open" }))).toBe(true);
    }
    const listening = bar(DICTATION);
    expect(takesDictation(reduce(listening, { type: "ui/talk", talk: DICTATION }))).toBe(true);
  });

  it("stops a voice that is on or on its way, also while a task runs", () => {
    expect(micIntent(bar(READY, on))).toEqual({ type: "toggleLiveVoice" });
    expect(micIntent(bar(READY, { type: "ui/openingVoice", provider: "qwen" }))).toEqual({ type: "toggleLiveVoice" });
    expect(micIntent(bar(READY, on, { type: "ui/submit", task: "t1", text: "Open Notes", at: 0 }))).toEqual({ type: "toggleLiveVoice" });
  });

  it("starts nothing while a task runs, or while the picked voice is not set up", () => {
    expect(micIntent(bar(READY, { type: "ui/submit", task: "t1", text: "Open Notes", at: 0 }))).toBeNull();
    const unset = bar({ ...READY, ready: false });
    expect([micIntent(unset), takesDictation(unset)]).toEqual([null, false]);
  });

  it("starts no cloud voice in the seconds after a stopped task, when the bar is about to close", () => {
    const stopped = bar(READY, { type: "ui/submit", task: "t1", text: "Open Notes", at: 0 }, { type: "ui/stop" });
    expect([stopped.phase, micIntent(stopped)]).toEqual(["stopped", null]);
  });

  it("stops the dictation that bridges the start of a voice, or replaces one that did not connect", () => {
    const state = bar({ ...READY, startsWithBar: true });
    expect(takesDictation(state)).toBe(true);
    expect(micIntent(state)).toEqual({ type: "toggleMic" });
    expect(micIntent(reduce(state, { type: "ui/toggleMic" }))).toMatchObject({ type: "toggleLiveVoice", provider: "qwen" });
  });

  it("is dictation's in Private mode, which has no cloud voice", () => {
    const state = bar(READY, MAIL);
    expect(takesDictation(state)).toBe(false); // a quiet bar stays quiet until a click
    expect(micIntent(state)).toEqual({ type: "open" });
    expect(takesDictation(reduce(state, { type: "ui/open" }))).toBe(true);
  });
});

describe("the GPT-Live preview", () => {
  const live = bar({ source: "gpt-live", ready: true, startsWithBar: false });

  it("asks each time before it starts, and starts nothing by the click that asks", () => {
    expect(micIntent(live)).toEqual({ type: "askGptLive", asking: true });
    const asking = reduce(live, { type: "ui/askGptLive", asking: true });
    expect(asking.asksGptLive).toBe(true);
    expect(micIntent(asking)).toEqual({ type: "askGptLive", asking: false });
  });

  it("forgets the question once it starts, the bar closes, a task starts or another voice is picked", () => {
    const asking = reduce(live, { type: "ui/askGptLive", asking: true });
    const ends: OverlayInput[] = [
      { type: "ui/openingVoice", provider: "gpt-live" }, { type: "ui/close" }, { type: "ui/submit", task: "t1", text: "Open Notes", at: 0 },
      { type: "ui/talk", talk: READY }, MAIL,
    ];
    for (const end of ends) expect(reduce(asking, end).asksGptLive, end.type).toBe(false);
  });
});

describe("what is set up", () => {
  const key = (state: VoiceKey["state"], demo = false): VoiceKey => ({ state, variables: [], demo });
  const read = async (source: FakeVoiceSetup["source"], found: VoiceKey, bytes: number, now: { voiceSource?: FakeVoiceSetup["source"] | null; voiceOn?: boolean | null } = {}): Promise<Talk> => {
    const setup = new FakeVoiceSetup();
    setup.source = source;
    setup.keys[source] = found;
    setup.missing = { missingBytes: bytes, problem: null };
    return readTalk(setup, { voiceSource: source, voiceOn: null, ...now }, true);
  };

  it("needs the key and the speech models, but no models for GPT-Live", async () => {
    expect(await read("qwen", key("ready"), 0)).toEqual(READY);
    expect(await read("qwen", key("missing"), 0)).toMatchObject({ source: "qwen", ready: false });
    expect(await read("qwen", key("ready"), 5)).toMatchObject({ source: "qwen", ready: false });
    expect(await read("gpt-live", key("ready"), 5)).toMatchObject({ source: "gpt-live", ready: true });
  });

  it("only looks, so that macOS asks nobody again about a key that was refused", async () => {
    const setup = new FakeVoiceSetup();
    setup.source = "gemini";
    await readTalk(setup, { voiceSource: "gemini", voiceOn: null }, true);
    expect([setup.asked, setup.wanted]).toEqual([["gemini"], []]);
  });

  it("starts Gemini with the bar unless it was turned off, and another voice once it was left on", async () => {
    expect((await read("gemini", key("ready"), 0)).startsWithBar).toBe(true);
    expect((await read("gemini", key("ready"), 0, { voiceOn: false })).startsWithBar).toBe(false);
    expect((await read("qwen", key("ready"), 0, { voiceOn: true })).startsWithBar).toBe(true);
    expect((await read("gemini", key("ready"), 5)).startsWithBar).toBe(false);
  });

  it("leaves dictation to a person who picked no voice, and to Demo", async () => {
    expect(await read("gemini", key("ready"), 5, { voiceSource: null })).toEqual(DICTATION);
    expect(await read("gemini", key("ready", true), 0)).toEqual(DICTATION);
  });

  it("lets the bridge answer when the setup could not be checked", async () => {
    const setup = new FakeVoiceSetup();
    setup.source = "gemini";
    setup.broken = true;
    expect(await readTalk(setup, { voiceSource: "gemini", voiceOn: false }, true)).toMatchObject({ source: "gemini", ready: true });
    expect(await readTalk(setup, { voiceSource: null, voiceOn: null }, true)).toEqual(DICTATION);
    // They turned Gemini off: a failed check brings no dictation back.
    expect(await readTalk(setup, { voiceSource: null, voiceOn: false }, true)).toMatchObject({ source: "gemini", startsWithBar: false });
  });

  it("starts no voice with the bar where none can", async () => {
    const setup = new FakeVoiceSetup();
    setup.source = "openrouter";
    setup.missing = { missingBytes: 0, problem: null };
    expect((await readTalk(setup, { voiceSource: "openrouter", voiceOn: true }, false)).startsWithBar).toBe(false);
  });
});

describe("the reader", () => {
  const PICKED = { voiceSource: "openrouter", voiceOn: null } as const;
  let setup: FakeVoiceSetup;
  let told: Talk[];
  let looks: number;
  const reader = async (): Promise<TalkReader> => {
    const made = new TalkReader(setup, PICKED, true, (talk) => told.push(talk));
    await settle();
    return made;
  };
  beforeEach(() => {
    setup = new FakeVoiceSetup();
    setup.source = "openrouter";
    [told, looks] = [[], 0];
    const models = setup.models;
    setup.models = () => (looks++, models());
  });

  it("tells at the start, after a saved setting and once a download ended, not while it goes on", async () => {
    const reads = await reader();
    expect(told.map(({ ready }) => ready)).toEqual([false]);
    setup.progress(1, 2);
    await settle();
    expect(told).toHaveLength(1);
    setup.finish();
    await settle();
    expect(told.map(({ ready }) => ready)).toEqual([false, true]);
    reads.settings({ voiceSource: "openrouter", voiceOn: true });
    await settle();
    expect(told.at(-1)).toEqual({ source: "openrouter", ready: true, startsWithBar: true });
  });

  it("looks for the speech models no more once they were there", async () => {
    setup.missing = { missingBytes: 0, problem: null };
    const reads = await reader();
    reads.settings(PICKED);
    await settle();
    expect([told.length, looks]).toEqual([2, 1]);
  });

  it("looks again each time the bar opens without all it needs, and never while it stays open or has all", async () => {
    const reads = await reader();
    const [idle, unset] = [initialState(), bar({ ...READY, ready: false })];
    for (const state of [idle, unset, unset, idle, unset]) reads.drawn(state);
    await settle();
    expect(looks).toBe(3);
    for (const state of [idle, bar(READY)]) reads.drawn(state);
    await settle();
    expect(looks).toBe(3);
  });

  it("leaves dictation to a bar whose voice cannot be read", async () => {
    setup.chosen = () => Promise.reject(new Error("no answer"));
    await reader();
    expect(told).toEqual([DICTATION]);
  });

  it("drops an answer that a newer one overtook", async () => {
    const answers: ((source: "openrouter" | "dictation") => void)[] = [];
    setup.chosen = () => new Promise((done) => answers.push(done));
    const reads = await reader();
    reads.settings(PICKED);
    answers[1]?.("dictation");
    await settle();
    answers[0]?.("openrouter");
    await settle();
    expect(told).toEqual([DICTATION]);
  });
});
