// What the bar keeps in one place and says in words through a whole task. Where Stop is drawn needs a page with a layout:
// qa/overlay-webkit checks that on every screen.
import { beforeEach, expect, it } from "vitest";
import type { HistoryItem } from "../src/settings/api";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { HistoryDrawer } from "../src/ui/historyDrawer";
import { createView } from "../src/ui/view";
import { WholeBar } from "./wholeBar";

let bar: WholeBar;
beforeEach(() => {
  localStorage.clear();
  bar = new WholeBar();
});
const text = (selector: string): string | null => bar.part(selector)?.textContent ?? null;
/** The key that stands beside Stop; null without either. */
const besideStop = (): string | null => (bar.part("[data-intent=stop]") === null ? null : text(".keys"));
const ask = (): void => bar.says({ type: "confirm", task: bar.state.task, id: "c1", question: "Send this reply?", allow: "Send" });
const steps = (): (string | undefined)[] => [...bar.root.querySelectorAll<HTMLElement>(".steps li")].map((each) => each.dataset["state"]);

it("says beside Stop which key stops the task, small and open, for as long as it runs", () => {
  bar.run();
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.do({ type: "open" });
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.pause();
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.do({ type: "stop" });
  expect(bar.root.textContent).not.toContain("Esc Esc");
});

it("does not name the key while another app has it", () => {
  bar = new WholeBar({ keyTrouble: { open: null, stop: true } });
  bar.run();
  expect(bar.root.textContent).not.toContain("Esc Esc to stop");
  expect(text("[data-part=tag]")).toBe("Esc Esc is off");
});

it("keeps Stop and its key in the page while other buttons come and go", () => {
  bar.run();
  const stop = bar.part("[data-intent=stop]");
  ask();
  expect([bar.part("[data-intent=stop]") === stop, bar.root.querySelectorAll(".keys").length, besideStop()]).toEqual([true, 1, "Esc Esc to stop"]);
  bar.done();
  expect(bar.root.querySelectorAll(".pill .keys").length).toBe(0);
});

it("gives the room beside the voice's badge to what tells the person to do something", () => {
  bar.run();
  bar.cloudVoice();
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.pause();
  expect(besideStop()).toBeNull();
  bar.do({ type: "open" });
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.do({ type: "resume" }, { type: "close" });
  bar.says({ type: "resumed", task: bar.state.task });
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.says({ type: "voice_alert", text: "Say it again" });
  expect(besideStop()).toBeNull();
  bar.apply({ type: "ui/voiceAlertExpired", text: bar.state.voiceAlert });
  expect(besideStop()).toBe("Esc Esc to stop");
  bar.apply({ type: "hands", task: bar.state.task!, agreement: "a1", state: "busy", until_ms: 3000 });
  expect([besideStop(), bar.root.querySelector(".keys")]).toEqual([null, null]); // the bar says to press Esc
  bar.apply({ type: "hands", task: bar.state.task!, agreement: "a1", state: "free", notice: "The bar takes no clicks" });
  expect(besideStop()).toBeNull();
});

it("shows the whole of a notice about the bar and of an alert, also without voice", () => {
  const full = (): boolean => bar.part("[data-part=pill]")!.hasAttribute("data-full");
  bar.run();
  bar.apply({ type: "helper_ended", reason: "The helper stopped" });
  expect([text("[data-part=title]"), full(), besideStop()]).toEqual(["The helper stopped", true, "Esc Esc to stop"]);
  bar = new WholeBar();
  bar.run();
  bar.apply({ type: "hands", task: bar.state.task!, agreement: "a1", state: "free", notice: "The bar takes no clicks" });
  expect([text("[data-part=title]"), full(), besideStop()]).toEqual(["The bar takes no clicks", true, "Esc Esc to stop"]);
});

it("shows the whole of what voice asks for beside its badge", () => {
  const full = (): boolean => bar.part("[data-part=pill]")!.hasAttribute("data-full");
  bar.run();
  bar.cloudVoice();
  expect(full()).toBe(false);
  bar.says({ type: "paused", task: bar.state.task, reason: "Paused by voice", resumable: true, say: { reason: { code: "paused.byVoice", values: {} } } });
  bar.says({ type: "voice_activity", state: "listening", text: "", resumes: true });
  expect([text("[data-part=title]"), full()]).toEqual(["Paused. Say “continue” or press Resume", true]);
  bar.hears("no, make it the report of last week and send it to Anna");
  expect([text("[data-part=title]"), full()]).toEqual(["“no, make it the report of last week and send it to Anna”", false]);
  bar.says({ type: "paused", task: bar.state.task, reason: "Paused", resumable: true, say: { reason: { code: "paused.byButton", values: {} } } });
  expect(full()).toBe(false);
  bar.says({ type: "voice_alert", text: "Say it again" });
  expect(full()).toBe(true);
  bar.says({ type: "resumed", task: bar.state.task });
  bar.done();
  expect([bar.state.voiceAlert, full()]).toEqual(["Say it again", false]); // the microphone stays beside the cross
});

it("has room for Pause but not for the key as well beside the voice's badge on Linux", () => {
  document.documentElement.dataset["platform"] = "linux";
  try {
    bar.run();
    expect(besideStop()).toBe("Esc Esc to stop");
    bar.cloudVoice();
    expect(besideStop()).toBeNull();
  } finally {
    delete document.documentElement.dataset["platform"];
  }
});

it("begins what became of the app as a sentence, and leaves other details as they are", () => {
  const detail = (say: object): string | null => {
    bar = new WholeBar();
    bar.run();
    bar.says({ type: "failed", task: bar.state.task, reason: "no", detail: "openSkydive went on", ...say });
    return text("[data-part=meta]");
  };
  expect([detail({ say: { detail: { code: "after.nothingChanged", values: {} } } }), detail({})]).toEqual(["Nothing changed", "openSkydive went on"]);
});

it("shows under a question what the person asked for, and only there", () => {
  bar.run("reply to Ben\nand send it");
  expect(text("[data-part=asked]")).toBeNull();
  ask();
  expect([text("[data-part=asked]"), bar.part("[data-part=asked]")?.title]).toEqual(["You asked: reply to Ben", "You asked: reply to Ben"]);
  bar.do({ type: "answer", allow: false });
  bar.says({ type: "step", task: bar.state.task, n: 2, title: "Closing", dry: false });
  expect(text("[data-part=asked]")).toBeNull();
});

it("holds the step that a pause interrupted, and ticks only those before it", () => {
  bar.run();
  bar.says({ type: "step", task: bar.state.task, n: 2, title: "Choosing PDF", dry: false });
  bar.do({ type: "open" });
  expect(steps()).toEqual(["done", "current"]);
  bar.pause();
  expect(steps()).toEqual(["done", "held"]);
  bar.do({ type: "resume" });
  bar.says({ type: "resumed", task: bar.state.task });
  expect(steps()).toEqual(["done", "current"]);
  bar.done();
  expect(steps()).toEqual(["done", "done"]);
});

it("says while dictation listens that the words run by themselves, and not where they do not", () => {
  const note = (): string => text("[data-part=runs-note]") ?? "";
  bar.do({ type: "open" });
  expect([note(), bar.part("[data-part=runs-note]")?.title]).toEqual(["Runs when you stop talking", "Runs when you stop talking"]);
  const listening = bar.state;
  bar.do({ type: "typed", text: "a" });
  expect([note(), bar.part("[data-part=runs-note]")?.title]).toEqual(["", ""]);
  bar.do({ type: "typed", text: "" }, { type: "toggleMic" });
  expect(note()).toBe("");
  bar = new WholeBar();
  bar.do({ type: "open" });
  bar.cloudVoice();
  expect(note()).toBe("");
  const show = createView(bar.root, () => {}, () => NO_KEY_LABELS, true, async () => []);
  show({ ...listening, midSentence: true }); // these words wait in the box
  expect(note()).toBe("");
  createView(bar.root, () => {}, () => NO_KEY_LABELS, { available: true, held: "Press Run to run it" }, async () => [])(listening);
  expect(note()).toBe("");
});

it("comes in once, and does not come in again as it opens", () => {
  bar.do({ type: "open" });
  expect(bar.root.hasAttribute("data-swapped")).toBe(false);
  bar.run();
  expect(bar.root.hasAttribute("data-swapped")).toBe(true);
});

it("writes how a task in the history ended, unless it was done", async () => {
  const item = (outcome: string): HistoryItem => ({ atMs: Date.now(), request: outcome, mode: "act", outcome, summary: "", steps: 1, durationMs: 1 }) as HistoryItem;
  const drawer = new HistoryDrawer(async () => ["done", "failed", "stopped", "answered"].map(item), () => {});
  drawer.update(true, false, "en");
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect([...drawer.node.querySelectorAll(".past-head")].map((each) => each.querySelector(".past-outcome")?.textContent)).toEqual([undefined, "Failed", "Stopped", "Answered"]);
});
