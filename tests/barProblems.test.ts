import { beforeEach, describe, expect, it } from "vitest";
import { routeShortcut } from "../src/core/shortcutRouter";
import { WholeBar } from "./wholeBar";

let bar: WholeBar;
beforeEach(() => {
  localStorage.clear();
  bar = new WholeBar();
});
const voiceEnds = (): number => bar.sent.filter((line) => line.type === "set_live_voice" && !line.on).length;

describe("Cloud voice", () => {
  it.each(["retry", "runForReal"] as const)("stays on through %s, and the bar's window does not blink", (again) => {
    bar = new WholeBar({ mode: again === "retry" ? "act" : "dry" });
    bar.do({ type: "open" });
    bar.cloudVoice();
    bar.run();
    if (again === "retry") bar.fail();
    else bar.done();
    const before = bar.windows.length;
    bar.do({ type: again });
    expect([bar.state.phase, voiceEnds(), bar.state.liveVoice.listening, bar.state.micOn]).toEqual(["thinking", 0, true, false]);
    expect(bar.windows.slice(before)).not.toContain("hide");
  });

  it("stays on when the request that waits takes the paused task's place, which History keeps as stopped", () => {
    bar.do({ type: "open" });
    bar.cloudVoice();
    bar.run();
    bar.says({ type: "voice_queue", text: "Open Notes", count: 1 });
    bar.pause();
    const before = bar.windows.length;
    bar.do({ type: "replacePaused", task: "t1", text: "Open Notes" });
    expect(bar.sent.slice(-3)).toMatchObject([{ type: "voice_queue_cancel" }, { type: "stop", task: "t1" }, { type: "start", task: "t2", text: "Open Notes" }]);
    bar.says({ type: "stopped", task: "t1" });
    expect([bar.state.task, bar.state.phase, voiceEnds(), bar.state.liveVoice.listening, bar.state.voiceNext]).toEqual(["t2", "thinking", 0, true, null]);
    expect(bar.windows.slice(before).filter((effect) => effect === "record")).toHaveLength(1);
  });

  it("goes off with Stop", () => {
    bar.do({ type: "open" });
    bar.cloudVoice();
    bar.run();
    bar.do({ type: "stop" });
    expect(voiceEnds()).toBe(1);
  });

  it("shows what it hears while the box has typed words, and leaves those as they are", () => {
    bar.do({ type: "open" });
    bar.cloudVoice();
    bar.do({ type: "typed", text: "write to Anna" });
    bar.hears("open the calendar");
    expect(bar.part("[data-part=saying]")?.textContent).toBe("You are saying: “open the calendar”");
    bar.says({ type: "voice_request", text: "open the calendar", heard: "open the calendar", submit: false });
    expect([bar.box.value, bar.state.typed]).toEqual(["write to Anna", true]);
  });

  it("shows every word it hears in the empty box, and none under it", () => {
    bar.do({ type: "open" });
    bar.cloudVoice();
    bar.hears("open the calendar");
    expect([bar.part("[data-part=heard]")?.textContent, bar.part("[data-part=saying]")]).toEqual(["open the calendar", null]);
  });

  it("does not say to wait for a microphone that is on when it could not connect", () => {
    bar.do({ type: "open" });
    bar.says({ type: "live_voice", voice_provider: "qwen", on: true, connected: false, spent_usd: 0, reason: "Voice connection failed. Refused." });
    bar.says({ type: "voice_listening" });
    expect(bar.box.placeholder).toBe("Type, or speak to try the voice again");
  });
});

it.each([".segment", ".mic", ".sound"])("keeps the keyboard in the box through a press on %s", (part) => {
  bar.do({ type: "open" });
  if (part === ".sound") bar.cloudVoice();
  const press = (node: HTMLElement): boolean => node.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
  expect([press(bar.part(part)!), press(bar.box)]).toEqual([false, true]);
});

it("offers no box and no Pause once a guide is explained", () => {
  document.documentElement.dataset["platform"] = "linux"; // where Pause has a button
  bar = new WholeBar({ mode: "guide" });
  bar.do({ type: "open" }, { type: "submit", text: "How?" });
  bar.says({ type: "guide", task: "t1", n: 1, total: 1, title: "Click", shape: "circle", x: 1, y: 1, w: 9, h: 9, label: "here" });
  bar.do({ type: "open" });
  const offered = (): boolean[] => [bar.part(".ask-row") !== null, bar.part("[data-pauses]") !== null];
  expect(offered()).toEqual([true, true]);
  bar.done();
  expect(offered()).toEqual([false, false]);
  delete document.documentElement.dataset["platform"];
});

it.each([
  ["paused", () => bar.pause()],
  ["asked", () => bar.says({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" })],
] as const)("does not count the time a task is %s", (_, waits) => {
  bar.run();
  bar.tick(5_000);
  waits();
  bar.tick(605_000);
  expect(bar.state.elapsedMs).toBe(5_000);
  bar.says({ type: "step", task: "t1", n: 2, title: "Clicking", dry: false });
  if (bar.state.phase === "paused") bar.says({ type: "resumed", task: "t1" });
  bar.tick(608_000);
  expect(bar.state.elapsedMs).toBe(8_000);
  bar.done();
  bar.tick(700_000);
  expect(bar.state.elapsedMs).toBe(8_000);
});

it("counts from nought", () => {
  bar.run();
  bar.tick(0);
  expect(bar.state.elapsedMs).toBe(0);
});

it("runs nothing by the Retry key from the warning about the settings", () => {
  bar.apply({ type: "ui/settingsUnread", detail: "Line 3" });
  expect(routeShortcut("rerun", bar.state)).toBeNull();
});

it("goes back to Dry run after Run it for real, whose own retry still runs for real", () => {
  bar = new WholeBar({ mode: "dry" });
  bar.run();
  bar.done();
  bar.do({ type: "runForReal" });
  bar.fail();
  bar.do({ type: "retry" });
  const starts = (): unknown[] => bar.sent.filter(({ type }) => type === "start").map((line) => "mode" in line && line.mode);
  expect(starts()).toEqual(["dry", "act", "act"]);
  bar.done();
  bar.do({ type: "dismiss" });
  bar.run("Next");
  expect(starts().at(-1)).toBe("dry");
});

it.each([[true], [false]])("listens again at the next opening after Edit and run again, if it was listening: %s", (listened) => {
  bar.do({ type: "open" }, ...(listened ? [] : [{ type: "toggleMic" } as const]), { type: "reuse", text: "Sort" });
  expect(bar.state.micOn).toBe(false);
  bar.do({ type: "submit", text: "Sort" });
  bar.done();
  bar.do({ type: "dismiss" }, { type: "open" });
  expect(bar.state.micOn).toBe(listened);
});

it("runs again by the Retry key only what failed", () => {
  bar.run();
  bar.done();
  expect(routeShortcut("rerun", bar.state)).toBeNull();
  bar.do({ type: "dismiss" });
  bar.run();
  bar.fail();
  expect(routeShortcut("rerun", bar.state)).toEqual({ type: "retry" });
});

it("closes History with Esc before it closes the bar", () => {
  bar.do({ type: "open" }, { type: "toggleDrawer", drawer: "history" });
  const esc = (): void => void bar.box.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  esc();
  expect([bar.state.phase, bar.state.drawer]).toEqual(["prompt", null]);
  esc();
  expect(bar.state.phase).toBe("idle");
});

it("greys Change out while the agent has not answered for the change before", () => {
  bar.run();
  bar.do({ type: "open" }, { type: "submit", text: "as a png" }, { type: "typed", text: "and small" });
  const change = bar.part<HTMLButtonElement>("[data-part=run]")!;
  expect(change.disabled).toBe(true);
  bar.says({ type: "steer", task: "t1", state: "taken" });
  expect(change.disabled).toBe(false);
});

it("asks for no follow-up to a task that Private mode held back, and says once where to pick the app", () => {
  bar = new WholeBar({ sharing: { kind: "unpicked" } });
  bar.do({ type: "open" }, { type: "submit", text: "Export" }, { type: "open" });
  expect([bar.box.placeholder, bar.part("[data-part=recovery-hint]")]).toEqual(["Listening… say or type what to do", null]);
});

it("says once that the microphone is off", () => {
  bar.do({ type: "open" }, { type: "toggleMic" });
  expect([bar.box.placeholder, bar.part("[data-part=voice-note]")]).toEqual(["Type what to do, or click the mic to talk", null]);
});
