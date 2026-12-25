import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentCommand } from "../src/core/protocol";
import { Controller } from "../src/ui/controller";
import { VoiceLink, WebSpeechSource } from "../src/ui/voice";

/** The web view's recognizer: `pauses` ends its run without a final result, as a short silence can. */
let engine: Engine;
class Engine {
  onstart: (() => void) | null = null;
  onresult: ((event: unknown) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  constructor() {
    engine = this;
  }
  start(): void {}
  stop(): void {}
  hears(text: string, isFinal = false): void {
    this.onresult?.({ resultIndex: 0, results: [{ isFinal, 0: { transcript: text } }] });
  }
  pauses(ms = 1000): void {
    vi.advanceTimersByTime(ms);
    this.onend?.();
    this.onstart?.();
  }
}

let sent: AgentCommand[];
let voice: VoiceLink;
let bar: Controller;
const ran = (): string[] => sent.flatMap((line) => (line.type === "start" ? [line.text] : []));
const box = (): string => bar.current.draft;

beforeEach(() => {
  vi.useFakeTimers();
  sent = [];
  voice = new VoiceLink(new WebSpeechSource({ SpeechRecognition: Engine }, "en-US", true), {
    heard: (text) => bar.hear(text), sound: () => bar.awaitQuiet(), submit: (text) => bar.handle({ type: "submit", text }),
  });
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: () => () => {} },
    render: (state) => voice.update(state), dictationHears: () => voice.hearing,
    clock: () => 0, newTaskId: () => "t1", openPane: () => {},
  });
  bar.handle({ type: "open" });
  engine.onstart?.();
});
afterEach(() => {
  bar.dispose();
  vi.useRealTimers();
});

it("keeps the words said before a pause, and runs the whole request", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  expect(box()).toBe("Open Calculator and multiply");
  engine.hears("twelve");
  expect(box()).toBe("Open Calculator and multiply twelve");
  engine.hears("twelve times seven");
  expect(box()).toBe("Open Calculator and multiply twelve times seven");
  engine.hears("twelve times seven", true);
  expect(ran()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it("keeps every piece over several pauses", () => {
  engine.hears("Open Calculator");
  engine.pauses();
  engine.hears("and multiply");
  engine.pauses();
  engine.hears("twelve times seven", true);
  expect(ran()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it("adds what is said next to a word that was too short to run", () => {
  engine.hears("Open", true);
  engine.pauses();
  expect([box(), ran()]).toEqual(["Open", []]);
  engine.hears("the first note");
  expect(box()).toBe("Open the first note");
  engine.hears("the first note", true);
  expect(ran()).toEqual(["Open the first note"]);
});

it("joins Chinese without a space", () => {
  engine.hears("打开计算器");
  engine.pauses();
  engine.hears("算十二乘以七", true);
  expect(ran()).toEqual(["打开计算器算十二乘以七"]);
});

it("does not run the first piece when the recognizer ends a pause with an empty result", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  engine.hears("", true);
  expect([box(), ran()]).toEqual(["Open Calculator and multiply", []]);
  engine.pauses();
  engine.hears("twelve times seven", true);
  expect(ran()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it.each([
  [10_000, "talk in the room open the first note"],
  [10_001, "open the first note"],
])("joins words up to ten seconds old: after %i ms", (ms, runs) => {
  engine.hears("talk in the room");
  engine.pauses(ms);
  engine.hears("open the first note", true);
  expect(ran()).toEqual([runs]);
});

it("keeps the first piece however long the rest takes to say", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  engine.hears("twelve");
  vi.advanceTimersByTime(20_000);
  engine.hears("twelve times seven", true);
  expect(ran()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it("does not bring back words the person erased in the pause", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  bar.handle({ type: "typed", text: "" });
  engine.hears("open the first note");
  expect(box()).toBe("open the first note");
});

it("does not add the next request to one that was submitted", () => {
  const submitted: string[] = [];
  const link = new VoiceLink(new WebSpeechSource({ SpeechRecognition: Engine }, "en-US", true), {
    heard: () => {}, submit: (text) => void submitted.push(text),
  });
  link.update(bar.current);
  engine.hears("open the first note");
  engine.hears("open the first note", true);
  engine.pauses();
  engine.hears("open the second note", true);
  expect(submitted).toEqual(["open the first note", "open the second note"]);
});

it("asks for the whole sentence again, without the old words, after dictation stopped listening", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  for (let fails = 0; fails < 2; fails++) {
    engine.onerror?.({ error: "audio-capture" });
    engine.onend?.();
    vi.advanceTimersByTime(3000);
  }
  engine.onstart?.();
  engine.hears("open the first note", true);
  expect([box(), ran()]).toEqual(["open the first note", []]);
  expect(voice.held).toContain("its start may be missing");
});

it("puts a space between a Chinese and an English piece", () => {
  engine.hears("打开");
  engine.pauses();
  engine.hears("Notepad please", true);
  expect(ran()).toEqual(["打开 Notepad please"]);
});

it("goes on listening after a pause for a caller that does not ask to be told", () => {
  const texts: string[] = [];
  new WebSpeechSource({ SpeechRecognition: Engine }, "en-US").start((text) => void texts.push(text));
  engine.hears("open the");
  engine.pauses();
  engine.hears("first note");
  expect(texts).toEqual(["open the", "first note"]);
});
