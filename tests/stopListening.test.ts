// "Stop listening" means nothing listens, until the person wants a voice again.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DICTATION, takesDictation, type Preferences, type Talk } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { micIntent } from "../src/core/shortcutRouter";
import { Controller } from "../src/ui/controller";

const GEMINI: Talk = { source: "gemini", ready: true, startsWithBar: true };
const OFF: Talk = { ...GEMINI, startsWithBar: false };

let sent: AgentCommand[];
let deliver: (event: AgentEvent) => void;
let bar: Controller;
const starts = (): number => sent.filter((line) => line.type === "set_live_voice" && line.on).length;
const says = (on: boolean): void => deliver({ type: "live_voice", voice_provider: "gemini", on, connected: on, spent_usd: 0, reason: "" });
const pressMic = (): void => bar.handle(micIntent(bar.current)!);
const reopen = (): void => {
  bar.handle({ type: "close" });
  bar.handle({ type: "open" });
};
const quiet = (): Promise<void> => new Promise((done) => setTimeout(done, 20));

const load = (preferences: Preferences): Controller =>
  new Controller({
    preferences,
    transport: { send: (command) => sent.push(command), onEvent: (listener) => { deliver = listener; return () => {}; } },
    render: () => {}, clock: () => 0, newTaskId: () => "t1", openPane: () => {},
    voiceOnOpen: async () => (bar.current.talk.startsWithBar ? "gemini" : null),
  });

beforeEach(async () => {
  sent = [];
  bar = load({});
  bar.setTalk(GEMINI);
  bar.handle({ type: "open" });
  await vi.waitFor(() => expect(bar.current.liveVoice.opening).toBe("gemini"));
});
afterEach(() => bar.dispose());

it("ends dictation too when the voice is stopped while it starts, before the choice is saved", () => {
  expect(takesDictation(bar.current)).toBe(true);
  pressMic();
  expect([bar.current.liveVoice.opening, takesDictation(bar.current)]).toEqual([undefined, false]);
  bar.setTalk(GEMINI); // an answer from before the click
  expect(takesDictation(bar.current)).toBe(false);
});

it("starts with the bar again once that is ticked in Settings after a stop", async () => {
  says(true);
  pressMic();
  says(false);
  bar.setTalk(OFF);
  reopen();
  await quiet();
  expect([starts(), takesDictation(bar.current)]).toEqual([1, false]);
  bar.setTalk(GEMINI);
  bar.wantVoice();
  expect(takesDictation(bar.current)).toBe(false); // an open bar starts nothing by itself
  reopen();
  await vi.waitFor(() => expect(starts()).toBe(2));
});

it("starts with the bar again after the microphone turned it on by hand", async () => {
  pressMic();
  bar.setTalk(OFF);
  pressMic();
  expect(bar.current.liveVoice.opening).toBe("gemini");
  bar.setTalk(GEMINI);
  says(true);
  bar.handle({ type: "close" });
  says(false);
  const before = starts();
  bar.handle({ type: "open" });
  await vi.waitFor(() => expect(starts()).toBe(before + 1));
});

it("starts with the bar once that is ticked, also after the bar's page was loaded again since the stop", async () => {
  bar.dispose();
  sent = [];
  bar = load({ micOn: false, micAtOpen: true }); // as `loadMicOff` gives it
  bar.setTalk(OFF);
  bar.setTalk(GEMINI);
  bar.wantVoice();
  bar.handle({ type: "open" });
  await vi.waitFor(() => expect(starts()).toBe(1));
});

it("lets dictation listen at the next opening once Dictation is picked instead", () => {
  pressMic();
  bar.setTalk(DICTATION);
  bar.wantVoice();
  reopen();
  expect(takesDictation(bar.current)).toBe(true);
});

it.each([
  ["a real model is chosen after Demo", DICTATION, GEMINI],
  ["Demo is chosen after the voice", GEMINI, DICTATION],
  ["the speech models arrive", { ...GEMINI, ready: false, startsWithBar: false }, GEMINI],
])("stays stopped when %s, since nobody asked for a voice", async (_name, before, after) => {
  bar.setTalk(before);
  if (bar.current.liveVoice.opening) pressMic();
  bar.setTalk(after);
  const already = starts();
  reopen();
  await quiet();
  expect([starts() - already, takesDictation(bar.current)]).toEqual([0, false]);
});

it("stays stopped when the answer to an earlier start comes after the stop", async () => {
  pressMic();
  bar.setTalk(OFF);
  pressMic();
  pressMic();
  bar.setTalk(GEMINI); // read before the second stop was saved, which then failed
  const already = starts();
  reopen();
  await quiet();
  expect([starts() - already, takesDictation(bar.current)]).toEqual([0, false]);
});

it("listens to nothing before the settings were read, and then starts the voice an open bar waits for", async () => {
  bar.dispose();
  sent = [];
  bar = load({ talkRead: false });
  bar.handle({ type: "open" });
  await quiet();
  expect([takesDictation(bar.current), micIntent(bar.current), starts()]).toEqual([false, null, 0]);
  bar.setTalk(GEMINI);
  expect(takesDictation(bar.current)).toBe(true);
  await vi.waitFor(() => expect(starts()).toBe(1));
});
