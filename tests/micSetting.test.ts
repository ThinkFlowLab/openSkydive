import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { chosenIn, preferencesIn, takesDictation } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { Controller } from "../src/ui/controller";

const STORED = { micOn: true, defaultView: "pill", privateMode: false, privateApp: null } as const;

let sent: AgentCommand[];
let deliver: (event: AgentEvent) => void;
let kept: unknown[];
let bar: Controller;

const startWith = (micOn: boolean): void => {
  sent = [];
  kept = [];
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: (listener) => { deliver = listener; return () => {}; } },
    render: () => {}, clock: () => 0, newTaskId: () => "t1", openPane: () => {}, voiceOnOpen: async () => "gemini",
    keepVoice: { on: async (source) => void kept.push(source), pictures: async () => {} },
    preferences: preferencesIn({ ...STORED, micOn }),
  });
};
const settings = (changed: { micOn?: boolean; defaultView?: "panel" }): void =>
  bar.handle({ type: "setPreferences", chosen: chosenIn({ ...STORED, ...changed }) });
const opens = async (): Promise<void> => {
  bar.handle({ type: "open" });
  await vi.advanceTimersByTimeAsync(0);
};
const close = (): void => bar.handle({ type: "close" });
const cloud = (on: boolean): void => deliver({ type: "live_voice", on, connected: on, spent_usd: 0, reason: "" });
const listens = (): [boolean, number] => [takesDictation(bar.current), sent.filter((line) => line.type === "set_live_voice" && line.on).length];

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  bar.dispose();
  vi.useRealTimers();
});

it("turned off, the next opening listens with nothing: no dictation and no Cloud voice", async () => {
  startWith(true);
  settings({ micOn: false });
  await opens();
  expect(listens()).toEqual([false, 0]);
});

it("turned on, the next opening listens", async () => {
  startWith(false);
  settings({ micOn: true });
  await opens();
  expect(listens()[1]).toBe(1);
});

const switchedOff = (): unknown[] => sent.flatMap((line) => (line.type === "set_live_voice" && !line.on ? [line.why] : []));

it.each<[string, () => void]>([
  ["is on", () => cloud(true)],
  ["is still starting", () => {}],
])("turned off while Cloud voice %s, that voice goes off at once, as with its own switch, and its choice is kept", async (_, reached) => {
  startWith(true);
  await opens();
  reached();
  settings({ micOn: false });
  expect(switchedOff()).toEqual(["switch"]);
  cloud(false);
  expect([bar.current.liveVoice.on, bar.current.liveVoice.opening, takesDictation(bar.current), kept]).toEqual([false, undefined, false, []]);
});

it("turned off, it stops a voice the person turned on by hand too", async () => {
  startWith(true);
  bar.handle({ type: "open" });
  bar.handle({ type: "toggleLiveVoice", provider: "openai" });
  cloud(true);
  settings({ micOn: false });
  expect(switchedOff()).toEqual(["switch"]);
});

it("turned off while a task runs under Cloud voice, the task goes on", async () => {
  startWith(true);
  await opens();
  cloud(true);
  bar.handle({ type: "submit", text: "export the sheet" });
  settings({ micOn: false });
  cloud(false);
  expect([bar.current.phase, switchedOff(), sent.some((line) => line.type === "stop" || line.type === "pause")]).toEqual(["thinking", ["switch"], false]);
});

it("off and on again, the next opening starts the kept voice", async () => {
  startWith(true);
  await opens();
  cloud(true);
  settings({ micOn: false });
  cloud(false);
  settings({ micOn: true });
  expect(listens()).toEqual([false, 1]);
  close();
  await opens();
  expect(listens()[1]).toBe(2);
});

it("a Cloud voice turned on by hand with the switch off stays on through other changes", async () => {
  startWith(false);
  bar.handle({ type: "open" });
  bar.handle({ type: "toggleLiveVoice", provider: "openai" });
  cloud(true);
  settings({ micOn: false, defaultView: "panel" });
  expect([bar.current.liveVoice.on, switchedOff()]).toEqual([true, []]);
});

it("turned off while Cloud voice has the microphone, the next opening starts neither", async () => {
  startWith(true);
  await opens();
  cloud(true);
  settings({ micOn: false });
  cloud(false);
  close();
  await opens();
  expect(listens()).toEqual([false, 1]);
});

it("turned off behind a finished task, opening its panel does not listen", async () => {
  startWith(true);
  bar.handle({ type: "submit", text: "x" });
  bar.handle({ type: "open" });
  bar.handle({ type: "submit", text: "export the sheet" });
  deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
  settings({ micOn: false });
  await opens();
  expect(listens()).toEqual([false, 0]);
});

it("turned off, dictation in the open bar stops", async () => {
  startWith(true);
  bar.handle({ type: "open" });
  settings({ micOn: false });
  expect(takesDictation(bar.current)).toBe(false);
});

it("turned on, an open bar does not begin to listen by itself", () => {
  startWith(false);
  bar.handle({ type: "open" });
  settings({ micOn: true });
  expect([bar.current.micOn, takesDictation(bar.current)]).toEqual([true, false]);
});

it("turned on to match, dictation the person started by the mic goes on", () => {
  startWith(false);
  bar.handle({ type: "open" });
  bar.handle({ type: "toggleMic" });
  settings({ micOn: true });
  expect(takesDictation(bar.current)).toBe(true);
});

it("another change keeps a mic the person turned off in the panel", async () => {
  startWith(true);
  bar.handle({ type: "open" });
  bar.handle({ type: "toggleMic" });
  settings({ defaultView: "panel" });
  close();
  await opens();
  expect([bar.current.defaultView, bar.current.micOn]).toEqual(["panel", false]);
});

it("each change counts, also one that goes back", async () => {
  startWith(true);
  settings({ micOn: false });
  settings({ micOn: true });
  settings({ micOn: false });
  settings({ micOn: false, defaultView: "panel" });
  await opens();
  expect(listens()).toEqual([false, 0]);
});

it("another change leaves a Cloud voice that listens as it is", async () => {
  startWith(true);
  await opens();
  cloud(true);
  deliver({ type: "voice_listening" });
  settings({ defaultView: "panel" });
  expect(bar.current.liveVoice.listening).toBe(true);
});

it("Private mode chosen with it asks the voice off once", async () => {
  startWith(true);
  await opens();
  cloud(true);
  bar.handle({ type: "setPreferences", chosen: chosenIn({ ...STORED, micOn: false, privateMode: true }) });
  expect(switchedOff()).toEqual(["private"]);
});

it("off and on again before the bridge answers the voice's start, its late answers start no dictation", async () => {
  startWith(true);
  await opens();
  settings({ micOn: false });
  settings({ micOn: true });
  cloud(true);
  cloud(false);
  expect(listens()).toEqual([false, 1]);
});

it("off and then a click on the mic, the late answers leave the dictation the person asked for", async () => {
  startWith(true);
  await opens();
  settings({ micOn: false });
  bar.handle({ type: "toggleMic" });
  cloud(true);
  cloud(false);
  expect(listens()).toEqual([true, 1]);
});

const closes: [string, () => void][] = [
  ["the bar closes", close],
  ["the person's sentence ran, and its panel opens", () => {
    bar.handle({ type: "submit", text: "export the sheet" });
    deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
  }],
  ["the bar closes with a Cloud voice turned on by hand", () => {
    bar.handle({ type: "toggleLiveVoice", provider: "openai" });
    cloud(true);
    close();
    cloud(false);
    sent = [];
  }],
];
it.each(closes)("with the switch off, a click on the mic counts for that opening only: %s", async (_, ends) => {
  startWith(false);
  await opens();
  bar.handle({ type: "toggleMic" });
  expect(listens()).toEqual([true, 0]);
  ends();
  await opens();
  expect(listens()).toEqual([false, 0]);
  bar.handle({ type: "toggleMic" });
  expect(listens()).toEqual([true, 0]);
});

it("with the switch off, the shortcut starts no Cloud voice over dictation begun by a click", async () => {
  startWith(false);
  bar.handle({ type: "setPreferences", chosen: chosenIn({ ...STORED, micOn: false, defaultView: "panel" }) });
  await opens();
  bar.handle({ type: "submit", text: "export the sheet" });
  deliver({ type: "done", task: "t1", summary: "Exported", steps: 1 });
  bar.handle({ type: "toggleMic" });
  bar.toggle();
  await vi.advanceTimersByTimeAsync(0);
  expect(listens()).toEqual([true, 0]);
});

it("another change leaves dictation to take over when the bar's voice ends by itself", async () => {
  startWith(true);
  await opens();
  cloud(true);
  settings({ defaultView: "panel" });
  cloud(false);
  expect(listens()).toEqual([true, 1]);
});

it("with the switch off, an action that changes nothing leaves the state as it is", async () => {
  startWith(false);
  const before = bar.current;
  close();
  expect(bar.current).toBe(before);
});
