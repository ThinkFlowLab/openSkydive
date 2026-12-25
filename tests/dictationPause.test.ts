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
  onsoundstart: (() => void) | null = null;
  onsoundend: (() => void) | null = null;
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
let unread: string | null;
/** What ran once nothing more was said for as long as ends a sentence. */
const ranInQuiet = (): string[] => {
  vi.advanceTimersByTime(1500);
  return ran();
};
const ran = (): string[] => sent.flatMap((line) => (line.type === "start" ? [line.text] : []));
const box = (): string => bar.current.draft;

beforeEach(() => {
  vi.useFakeTimers();
  sent = [];
  unread = null;
  voice = new VoiceLink(new WebSpeechSource({ SpeechRecognition: Engine }, "en-US", true), {
    heard: (text) => bar.hear(text), sound: () => bar.awaitQuiet(), submit: (text) => bar.handle({ type: "submit", text }),
  });
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: () => () => {} },
    render: (state) => voice.update(state), dictationHears: () => voice.hearing,
    clock: () => 0, newTaskId: () => "t1", openPane: () => {},
    unreadSettings: () => Promise.resolve(unread),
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
  expect(ranInQuiet()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it("keeps every piece over several pauses", () => {
  engine.hears("Open Calculator");
  engine.pauses();
  engine.hears("and multiply");
  engine.pauses();
  engine.hears("twelve times seven", true);
  expect(ranInQuiet()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it("adds what is said next to a word that was too short to run", () => {
  engine.hears("Open", true);
  engine.pauses();
  expect([box(), ran()]).toEqual(["Open", []]);
  engine.hears("the first note");
  expect(box()).toBe("Open the first note");
  engine.hears("the first note", true);
  expect(ranInQuiet()).toEqual(["Open the first note"]);
});

it("joins Chinese without a space", () => {
  engine.hears("打开计算器");
  engine.pauses();
  engine.hears("算十二乘以七", true);
  expect(ranInQuiet()).toEqual(["打开计算器算十二乘以七"]);
});

it("does not run the first piece when the recognizer ends a pause with an empty result", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  engine.hears("", true);
  expect([box(), ran()]).toEqual(["Open Calculator and multiply", []]);
  engine.pauses();
  engine.hears("twelve times seven", true);
  expect(ranInQuiet()).toEqual(["Open Calculator and multiply twelve times seven"]);
});

it.each([
  [4000, "Open Calculator and multiply twelve times seven", true],
  [4001, "Open Calculator and multiply twelve times seven", false],
  [10_000, "Open Calculator and multiply twelve times seven", false],
  [10_001, "twelve times seven", true],
])("joins words that never got a final result; older ones wait for Run, and then go: after %i ms", (ms, text, runs) => {
  engine.hears("Open Calculator and multiply");
  engine.pauses(ms);
  engine.hears("twelve times seven", true);
  expect(box()).toBe(text);
  expect(ranInQuiet()).toEqual(runs ? [text] : []);
  if (!runs) expect(voice.held).toContain("press Run");
});

it("adds to a word that asked for more for ten seconds", () => {
  engine.hears("Open", true);
  engine.pauses(10_000);
  engine.hears("the first note", true);
  expect(ranInQuiet()).toEqual(["Open the first note"]);
});

it("keeps the first piece however long the rest takes to say", () => {
  engine.hears("Open Calculator and multiply");
  engine.pauses();
  engine.hears("twelve");
  vi.advanceTimersByTime(20_000);
  engine.hears("twelve times seven", true);
  expect(ranInQuiet()).toEqual(["Open Calculator and multiply twelve times seven"]);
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
  engine.pauses(1500);
  engine.hears("open the second note", true);
  vi.advanceTimersByTime(1500);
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
  expect([box(), ranInQuiet()]).toEqual(["open the first note", []]);
  expect(voice.held).toContain("its start may be missing");
});

it("puts a space between a Chinese and an English piece", () => {
  engine.hears("打开");
  engine.pauses();
  engine.hears("Notepad please", true);
  expect(ranInQuiet()).toEqual(["打开 Notepad please"]);
});

it("goes on listening after a pause for a caller that does not ask to be told", () => {
  const texts: string[] = [];
  new WebSpeechSource({ SpeechRecognition: Engine }, "en-US").start((text) => void texts.push(text));
  engine.hears("open the");
  engine.pauses();
  engine.hears("first note");
  expect(texts).toEqual(["open the", "first note"]);
});

it("keeps the space between Korean pieces", () => {
  engine.hears("계산기를 열고");
  engine.pauses();
  engine.hears("십이 곱하기 칠", true);
  expect(ranInQuiet()).toEqual(["계산기를 열고 십이 곱하기 칠"]);
});

it.each([
  ["open the first note", "open the first note", "open the first note"],
  ["Open the first", "open the first note.", "open the first note."],
  ["Open Calculator,", "open calculator and multiply", "open calculator and multiply"],
  ["打开计算器", "打开计算器算十二乘以七", "打开计算器算十二乘以七"],
  ["Open go", "open google maps", "Open go open google maps"],
])("takes a request said again once: %s, then %s", (first, again, runs) => {
  engine.hears(first);
  engine.pauses();
  engine.hears(again, true);
  expect(ranInQuiet()).toEqual([runs]);
});

it("does not show words twice while they are said again", () => {
  engine.hears("open the first note");
  engine.pauses();
  engine.hears("open the");
  expect(box()).toBe("open the first note");
});

it.each([
  ["Open Calculator and multiply.", "Twelve times seven.", "Open Calculator and multiply Twelve times seven."],
  ["打开计算器。", "算十二乘以七。", "打开计算器算十二乘以七。"],
  ["No.", "Delete it.", "No. Delete it."],
  ["Is it late?", "Then close Mail.", "Is it late? Then close Mail."],
])("leaves no full stop inside a request, except after one word: %s", (first, rest, runs) => {
  engine.hears(first);
  engine.pauses();
  engine.hears(rest, true);
  expect(ranInQuiet()).toEqual([runs]);
});

it("does not bring back words after the app cleared the box", async () => {
  engine.hears("Open Calculator and");
  engine.pauses();
  unread = "settings.json";
  await bar.tellUnreadSettings();
  expect(box()).toBe("");
  engine.hears("open the first note", true);
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

/** As Chrome 159 does at a pause: a final result, the end of the run, and a new one at once. */
const finishes = (text: string): void => {
  engine.hears(text);
  engine.hears(text, true);
  engine.onend?.();
  engine.onstart?.();
};

it("runs a request once although the recognizer calls its first half finished", () => {
  finishes("open calculator and multiply");
  vi.advanceTimersByTime(1499);
  expect([box(), ran()]).toEqual(["open calculator and multiply", []]);
  engine.hears("12 x");
  vi.advanceTimersByTime(5000);
  expect([box(), ran()]).toEqual(["open calculator and multiply 12 x", []]);
  finishes("12 x 7");
  expect(ranInQuiet()).toEqual(["open calculator and multiply 12 x 7"]);
});

it("counts the quiet from the last new word", () => {
  engine.hears("open the first note");
  vi.advanceTimersByTime(1000);
  engine.hears("open the first note", true);
  vi.advanceTimersByTime(499);
  expect(ran()).toEqual([]);
  vi.advanceTimersByTime(1);
  expect(ran()).toEqual(["open the first note"]);
});

it("goes on with a finished half before the recognizer has begun its next run", () => {
  engine.hears("open calculator and multiply", true);
  engine.hears("12 x 7", true);
  expect(ranInQuiet()).toEqual(["open calculator and multiply 12 x 7"]);
});

it("still hears words while a request waits, whatever empty results come", () => {
  finishes("open the first note");
  engine.hears("");
  engine.hears("", true);
  expect([voice.hearing, box()]).toEqual(["words", "open the first note"]);
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

it("takes back words that the recognizer takes back", () => {
  engine.hears("open");
  engine.hears("");
  expect(box()).toBe("");
});

it("says that the request runs in a moment, and that more can be added", () => {
  finishes("open the first note");
  expect(voice.held).toContain("keep talking");
  expect(ranInQuiet()).toHaveLength(1);
});

it("waits for words while there is sound, up to four seconds", () => {
  finishes("open the first note");
  engine.onsoundstart?.();
  vi.advanceTimersByTime(3999);
  expect(ran()).toEqual([]);
  vi.advanceTimersByTime(1);
  expect(ran()).toEqual(["open the first note"]);
});

it("leaves the last words of a sound time to arrive, and then runs", () => {
  finishes("open the first note");
  engine.onsoundstart?.();
  vi.advanceTimersByTime(1499);
  engine.onsoundend?.();
  expect(ran()).toEqual([]);
  engine.onsoundstart?.();
  vi.advanceTimersByTime(500);
  engine.onsoundend?.();
  vi.advanceTimersByTime(699);
  expect(ran()).toEqual([]);
  vi.advanceTimersByTime(1);
  expect(ran()).toEqual(["open the first note"]);
});

it("runs once when the person presses Run in the wait", () => {
  finishes("open the first note");
  bar.handle({ type: "submit", text: box() });
  expect(ran()).toEqual(["open the first note"]);
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

it.each<[string, () => void]>([
  ["erases the words", () => bar.handle({ type: "typed", text: "" })],
  ["types", () => bar.handle({ type: "typed", text: "open the second note" })],
  ["turns the microphone off", () => bar.handle({ type: "toggleMic" })],
  ["closes the bar", () => bar.handle({ type: "dismiss" })],
])("does not run a waiting request once the person %s", (_, acts) => {
  finishes("open the first note");
  acts();
  vi.advanceTimersByTime(10_000);
  expect(ran()).toEqual([]);
});

it("runs what is said after a waiting request was erased", () => {
  finishes("open the first note");
  bar.handle({ type: "typed", text: "" });
  finishes("open the second note");
  expect(ranInQuiet()).toEqual(["open the second note"]);
});

it("keeps a waiting request in the box, with a note, when dictation stops by itself", () => {
  finishes("open the first note");
  engine.onerror?.({ error: "audio-capture" });
  engine.onend?.();
  expect([ranInQuiet(), box()]).toEqual([[], "open the first note"]);
  expect(voice.held).toContain("press Run");
});

it("keeps the microphone from a Cloud voice until the waiting request ran", () => {
  finishes("open the first note");
  bar.handle({ type: "toggleLiveVoice", provider: "gemini" });
  expect(sent).toEqual([]);
  expect(ranInQuiet()).toEqual(["open the first note"]);
  expect(sent.map((line) => line.type)).toEqual(["set_live_voice", "start"]);
});

it("keeps the words when listening starts over in another language", () => {
  finishes("open the first note");
  voice.relisten(bar.current);
  expect([box(), ranInQuiet()]).toEqual(["open the first note", []]);
});

// Review of 2026-12-25: a sound while a finished request waits.
it("runs a finished request once the recognizer takes back what it heard after it", () => {
  finishes("open the first note");
  vi.advanceTimersByTime(500);
  engine.hears("uh");
  expect(box()).toBe("open the first note uh");
  engine.hears("");
  expect(box()).toBe("open the first note");
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

it.each<[string, () => void]>([
  ["its run ends", () => {}],
  ["an empty final result comes", () => engine.hears("", true)],
])("keeps words added to a finished request in doubt when %s: it waits for Run, and the person can go on", (_, ends) => {
  finishes("open the first note");
  engine.hears("uh");
  ends();
  engine.onend?.();
  engine.onstart?.();
  expect([ranInQuiet(), box()]).toEqual([[], "open the first note uh"]);
  expect(voice.held).toContain("last words");
  engine.hears("and the second", true);
  expect(ranInQuiet()).toEqual(["open the first note uh and the second"]);
});

it("does not run the first half between the end of a short second one and its words", () => {
  finishes("open calculator and multiply by");
  vi.advanceTimersByTime(1000);
  engine.onsoundstart?.();
  vi.advanceTimersByTime(700);
  engine.onsoundend?.();
  vi.advanceTimersByTime(500);
  engine.hears("seven", true);
  expect(ranInQuiet()).toEqual(["open calculator and multiply by seven"]);
});

it("keeps a request with a note when the recognizer fails while something is heard", () => {
  finishes("open the first note");
  engine.onsoundstart?.();
  vi.advanceTimersByTime(2000);
  engine.onerror?.({ error: "aborted" });
  expect(ran()).toEqual([]);
});

it("lets the note go with the words that the app clears", async () => {
  finishes("open the first note");
  unread = "settings.json";
  await bar.tellUnreadSettings();
  expect([box(), voice.held, ranInQuiet()]).toEqual(["", null, []]);
});

it("does not hold the next request for a pause in words that the app cleared", async () => {
  engine.hears("Open Calculator and");
  engine.pauses(5000);
  engine.hears("twelve");
  unread = "settings.json";
  await bar.tellUnreadSettings();
  engine.hears("open the first note", true);
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

it("keeps the note of a word that asked for more through an empty result", () => {
  engine.hears("Open", true);
  engine.hears("");
  expect([box(), voice.held]).toEqual(["Open", expect.stringContaining("say or type more")]);
});

it.each([false, true])("runs a waiting request after one empty result (final: %s)", (final) => {
  finishes("open the first note");
  engine.hears("", final);
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

it("does not run words without a final result because a sound ends", () => {
  engine.hears("open the first note");
  engine.onsoundstart?.();
  vi.advanceTimersByTime(5000);
  engine.onsoundend?.();
  vi.advanceTimersByTime(5000);
  expect([ran(), box()]).toEqual([[], "open the first note"]);
});

it("runs four seconds after the last word at the latest", () => {
  finishes("open the first note");
  engine.onsoundstart?.();
  vi.advanceTimersByTime(3999);
  engine.onsoundend?.();
  expect(ran()).toEqual([]);
  vi.advanceTimersByTime(1);
  expect(ran()).toEqual(["open the first note"]);
});

it("does not count an empty result as a new word", () => {
  engine.hears("Open Calculator and");
  engine.pauses(9000);
  engine.hears("");
  engine.hears("open the first note", true);
  expect(ranInQuiet()).toEqual([]);
  expect(voice.held).toContain("You paused");
});

it("lets words grow too old through empty results", () => {
  engine.hears("Open Calculator and");
  for (let pause = 0; pause < 2; pause++) {
    engine.pauses(9000);
    engine.hears("");
  }
  engine.hears("open the first note", true);
  expect(ranInQuiet()).toEqual(["open the first note"]);
});

it("counts the age of kept words from the last one that stayed", () => {
  engine.hears("Open Calculator and");
  engine.pauses(3000);
  engine.hears("uh");
  vi.advanceTimersByTime(3000);
  engine.hears("");
  engine.pauses(1500);
  engine.hears("multiply", true);
  expect([box(), ranInQuiet()]).toEqual(["Open Calculator and multiply", []]);
});

it("says that a request was not run when dictation stops with words added in doubt", () => {
  finishes("open the first note");
  engine.hears("uh");
  engine.onerror?.({ error: "network" });
  engine.onend?.();
  expect([ranInQuiet(), box()]).toEqual([[], "open the first note uh"]);
  expect(voice.held).toContain("press Run");
});
