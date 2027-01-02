import { beforeEach, expect, it } from "vitest";
import { chosenIn, takesDictation, type Preferences } from "../src/core/overlayState";
import { WholeBar } from "./wholeBar";

let bar: WholeBar;
beforeEach(() => {
  localStorage.clear();
  bar = new WholeBar();
});
const shown = (...selectors: string[]): string[] => selectors.filter((each) => bar.part(each) !== null);
const chips = (): string[] => [...bar.root.querySelectorAll<HTMLElement>("[data-chip]")].filter((each) => each.closest("[hidden]") === null).map((each) => each.dataset["chip"]!);

it("has one main button: the microphone over an empty box, Run over words, and both while the microphone is on", () => {
  const main = (): string[] => shown(".mic", ".run");
  bar.do({ type: "open" }, { type: "toggleMic" });
  expect(main()).toEqual([".mic"]);
  bar.do({ type: "typed", text: "a" });
  expect(main()).toEqual([".run"]);
  bar.do({ type: "typed", text: " " });
  expect(main()).toEqual([".mic"]);
  bar = new WholeBar();
  bar.do({ type: "open" });
  bar.cloudVoice();
  bar.do({ type: "typed", text: "a" });
  expect(main()).toEqual([".mic", ".run"]);
});

it("keeps Run, greyed out, where no microphone can be used", () => {
  bar = new WholeBar({}, {}, { available: false });
  bar.do({ type: "open" });
  expect([shown(".mic", ".run"), bar.part<HTMLButtonElement>(".run")?.disabled]).toEqual([[".run"], true]);
});

it("offers Change to a task that runs once there is something to change", () => {
  bar.run();
  bar.do({ type: "open" });
  expect(shown(".mic", ".run")).toEqual([]);
  bar.do({ type: "typed", text: "a" });
  expect([shown(".mic", ".run"), bar.part(".run")?.dataset["chip"]]).toEqual([[".run"], "Change · Enter"]);
});

it("names every icon and mode with its key, which only Stop has printed beside it", () => {
  bar.do({ type: "open" }, { type: "typed", text: "a" });
  expect(chips()).toEqual(["Confirmation level: No extra confirmations. Click to change.", "Run · Enter", "Act · ⌘1", "Background · ⌘2", "Dry run · ⌘3", "Guide · ⌘4", "History · ⌘Y", "Settings · ⌘,", "Collapse · ⌥Space"]);
  bar.do({ type: "typed", text: "" });
  bar.apply({ type: "ui/micStopped" });
  expect(chips()[1]).toBe("Talk · ⌘D");
  bar.run();
  expect(chips()).toEqual(["Not listening", "Confirmation level: No extra confirmations. Click to change.", "Stop · Esc Esc", "Expand · ⌥Space"]);
  bar.pause();
  expect(chips()).toEqual(["Confirmation level: No extra confirmations. Click to change.", "Resume", "Stop · Esc Esc", "Expand · ⌥Space"]);
  bar.do({ type: "stop" });
  expect(chips()).toEqual(["Confirmation level: No extra confirmations. Click to change.", "Resume", "Dismiss", "Expand · ⌥Space"]);
  expect(bar.root.querySelector("kbd")).toBeNull();
});

it("says what its microphone does now", () => {
  bar.do({ type: "open" });
  bar.cloudVoice();
  expect(bar.part(".mic")?.dataset["chip"]).toBe("Stop listening · ⌘D");
});

it("shows each mode by an icon and its name", () => {
  bar.do({ type: "open" });
  expect([...bar.root.querySelectorAll(".segment")].map((each) => [each.querySelector("svg") !== null, each.textContent])).toEqual(["Act", "Background", "Dry run", "Guide"].map((name) => [true, name]));
});

it("offers no Pause while a task works, in any mode, and ⌘P still pauses", () => {
  for (const mode of ["act", "background", "dry"] as const) {
    bar = new WholeBar({ mode });
    bar.run();
    expect(shown("[data-pauses]")).toEqual([]);
    bar.do({ type: "open" });
    expect(shown("[data-pauses]")).toEqual([]);
    bar.do({ type: "pause" });
    expect(bar.sent.at(-1)).toMatchObject({ type: "pause" });
  }
});

it("gives one example in the box before the first task, and no list of them", () => {
  const first = (more: Preferences = {}): WholeBar => {
    localStorage.clear();
    return (bar = new WholeBar(more, {}, undefined, true));
  };
  first().do({ type: "open" });
  expect([bar.box.placeholder, shown("[data-part=starters]")]).toEqual(["Listening… try “list my windows”", []]);
  bar.apply({ type: "ui/micStopped" });
  expect(bar.box.placeholder).toBe("Type what to do, or click the mic to talk");
  first().do({ type: "open" });
  bar.cloudVoice();
  expect(bar.box.placeholder).toBe("Wait for the microphone or type");
  bar.says({ type: "voice_activity", state: "listening", text: "", resumes: false });
  expect(bar.box.placeholder).toBe("Speak or type, like “list my windows”");
  first({ demo: true }).do({ type: "open" });
  expect(bar.part("[data-part=starters]")?.textContent).toContain("Play the 4-step demo");
  bar = new WholeBar();
  bar.do({ type: "open" });
  expect(bar.box.placeholder).toBe("Listening… say or type what to do");
});

it.each([[true, false, true], [false, false, false], [true, true, false]])("listens after a task again with Keep listening %s, the mic turned off %s: %s", (keepListening, off, listens) => {
  bar = new WholeBar({ keepListening });
  bar.do({ type: "open" }, ...(off ? [{ type: "toggleMic" } as const] : []));
  bar.run();
  bar.done();
  expect(takesDictation(bar.state)).toBe(listens);
});

it("takes Keep listening from Settings, and leaves it alone where they do not name it", () => {
  const stored = { micOn: true, privateMode: false, privateApp: null };
  expect(chosenIn({ ...stored, keepListening: true }).keepListening).toBe(true);
  expect("keepListening" in chosenIn(stored)).toBe(false);
});

it("says once what a guide is, and the mode of any other task beside its state", () => {
  const mode = (): string | undefined => bar.part("[data-part=run-mode]")?.textContent ?? undefined;
  bar = new WholeBar({ mode: "guide" });
  bar.do({ type: "open" }, { type: "submit", text: "How?" });
  bar.says({ type: "guide", task: "t1", n: 1, total: 2, title: "Click", shape: "none", x: 0, y: 0, w: 0, h: 0, label: "" });
  bar.do({ type: "open" });
  expect([mode(), bar.part("[data-part=status]")?.textContent, bar.part("[data-part=question]")?.textContent]).toEqual([undefined, "Guide", "Click · 1 of 2"]);
  bar = new WholeBar({ mode: "background" });
  bar.run();
  bar.do({ type: "open" });
  expect(mode()).toBe("Background");
  bar.done();
  expect(mode()).toBeUndefined();
});

it.each([[true, "Off", ""], [false, "Off", "Off"], [false, null, ""]])("tells on the box why it has no microphone: available %s, reason %s", (available, reason, title) => {
  bar = new WholeBar({}, {}, { available, reason });
  bar.do({ type: "open" });
  expect(bar.box.title).toBe(title);
});

it("stops what Keep listening began when that is turned off, and nothing else", () => {
  const set = (keepListening: boolean): void => bar.do({ type: "setPreferences", chosen: { sharing: { kind: "all" }, keepListening } });
  bar = new WholeBar({ keepListening: true });
  bar.run();
  bar.done();
  set(true);
  expect(takesDictation(bar.state)).toBe(true);
  set(false);
  expect(takesDictation(bar.state)).toBe(false);
  bar.do({ type: "listen" });
  set(false);
  expect(takesDictation(bar.state)).toBe(true);
  bar = new WholeBar({ keepListening: true });
  bar.run();
  bar.do({ type: "open" });
  bar.done();
  expect([bar.state.view, takesDictation(bar.state)]).toEqual(["panel", true]);
  set(false);
  expect(takesDictation(bar.state)).toBe(false);
  bar = new WholeBar({ keepListening: true });
  bar.do({ type: "open" });
  set(false);
  expect(takesDictation(bar.state)).toBe(true);
});

it("marks Retry in any language, for its circle on the small bar", () => {
  bar = new WholeBar({ uiLocale: "zh-CN" });
  bar.run();
  bar.fail();
  expect([...bar.root.querySelectorAll('[data-intent="retry"]')].map((each) => each.getAttribute("aria-label"))).toEqual(["重试"]);
});

it("keeps an unsubmitted transcript for review without sending or replacing typed words", () => {
  bar.do({ type: "open" });
  bar.cloudVoice();
  const missed = { type: "voice_intent", intent: "start_task", text: "", heard: "打开备忘录", done: false, note: "Not sent", say: { note: { code: "voiceSaid.notSubmitted", values: {} } } };
  bar.says(missed);
  expect(bar.box.value).toBe(missed.heard);
  bar.do({ type: "typed", text: "other words" });
  bar.says(missed);
  expect(bar.box.value).toBe("other words");
  expect(bar.sent.some(({ type }) => type === "start")).toBe(false);
});

it.each([true, false])("can restart Qwen from the finished pill with Keep listening %s", (keepListening) => {
  bar = new WholeBar({ keepListening });
  bar.controller.setTalk({ source: "qwen", ready: true, startsWithBar: false });
  bar.run();
  bar.cloudVoice();
  bar.done();
  bar.says({ type: "live_voice", voice_provider: "qwen", on: false, connected: false, spent_usd: 0, reason: "Disconnected" });
  const mic = bar.root.querySelector<HTMLButtonElement>(".pill .mic");
  expect(mic?.getAttribute("aria-pressed")).toBe("false");
  mic!.click();
  expect(bar.state.view).toBe("pill");
  expect(bar.sent.at(-1)).toMatchObject({ type: "set_live_voice", voice_provider: "qwen", on: true });
});

it("releases a stopped dictation session before retrying from the pill", () => {
  bar = new WholeBar({ keepListening: true }, {}, { available: true, stopped: "Interrupted" });
  bar.run();
  bar.done();
  const mic = bar.root.querySelector<HTMLButtonElement>(".pill .mic");
  expect(mic?.getAttribute("aria-pressed")).toBe("false");
  mic!.click();
  expect([bar.state.view, takesDictation(bar.state)]).toEqual(["pill", true]);
});

it("takes the next command on the finished pill without reconnecting a live ear", () => {
  bar = new WholeBar({ keepListening: true });
  bar.controller.setTalk({ source: "qwen", ready: true, startsWithBar: false });
  bar.run();
  bar.cloudVoice();
  bar.done();
  expect(bar.state.view).toBe("pill");
  bar.says({ type: "voice_request", text: "Open Notes", heard: "Open Notes", submit: true });
  expect(bar.sent.at(-1)).toMatchObject({ type: "follow_up", text: "Open Notes" });
  expect(bar.sent.some(({ type }) => type === "set_live_voice")).toBe(false);
});
