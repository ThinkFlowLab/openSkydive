import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { Controller, VOICE_ALERT_MS } from "../src/ui/controller";

const MARK = { type: "guide", task: "t1", total: 0, shape: "circle", x: 1, y: 2, w: 3, h: 4, label: "" } as const;
const NEXT = "Open the notes app";

let sent: AgentCommand[];
let deliver: (event: AgentEvent) => void;
let bar: Controller;

const says = (more: { submit?: boolean; early?: true } = {}): void =>
  deliver({ type: "voice_request", text: NEXT, heard: NEXT, submit: true, ...more });
const started = (): unknown[] => sent.flatMap((line) => (line.type === "start" || line.type === "follow_up" ? [[line.type, line.text]] : []));
const clicksThrough = (): void => {
  bar.handle({ type: "guideNext" });
  bar.handle({ type: "guideNext" });
};
/** A guide of two pointers, the first on screen, explained up to its summary. */
const explained = (summary = "That's how you export"): void => {
  deliver({ ...MARK, n: 1, title: "Click Export" });
  deliver({ ...MARK, n: 2, title: "Choose PDF" });
  deliver({ type: "done", task: "t1", summary, steps: 2 });
};

beforeEach(() => {
  vi.useFakeTimers();
  sent = [];
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: (listener) => { deliver = listener; return () => {}; } },
    render: () => {}, clock: () => 0, newTaskId: () => "t1", openPane: () => {}, preferences: { mode: "guide" },
  });
  deliver({ type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" });
  bar.handle({ type: "open" });
  bar.handle({ type: "submit", text: "Show me how to export" });
  sent = [];
});
afterEach(() => {
  bar.dispose();
  vi.useRealTimers();
});

it.each(["That's how you export", ""])("a request said once the guide is explained starts, as a follow-up of the guide (summary: %j)", (summary) => {
  explained(summary);
  says();
  expect(started()).toEqual([["follow_up", NEXT]]);
  expect(sent.at(-1)).toMatchObject({ previous_request: "Show me how to export", previous_summary: summary || "Guide finished" });
  expect(bar.current).toMatchObject({ phase: "thinking", request: NEXT, guide: null, guides: [] });
});

it("a request to check first is put in the box, ready to run", () => {
  explained();
  bar.handle({ type: "guideNext" });
  says({ submit: false });
  expect(started()).toEqual([]);
  expect(bar.current).toMatchObject({ phase: "done", fresh: true, draft: NEXT, guide: null, guides: [], guideIndex: 0 });
});

it("a request that waited for the guide does not take its pointers away: it is in the box once the person is through", () => {
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  explained();
  says();
  deliver({ type: "voice_queue", text: "", count: 0 });
  expect([started(), bar.current.phase, bar.current.guide?.title]).toEqual([[], "guiding", "Click Export"]);
  expect(bar.current.voiceAlert).toContain("press Run after this guide");
  vi.advanceTimersByTime(VOICE_ALERT_MS);
  expect(bar.current.voiceAlert).toBe("");
  clicksThrough();
  expect([bar.current.phase, bar.current.draft]).toEqual(["done", NEXT]);
  bar.handle({ type: "submit", text: bar.current.draft });
  expect(started()).toEqual([["follow_up", NEXT]]);
});

it("the first words of a sentence start the task, and the guide comes back when they were no request", () => {
  explained();
  bar.handle({ type: "guideNext" });
  const { view, turns } = bar.current;
  says({ early: true });
  expect(sent.at(-1)).toMatchObject({ type: "follow_up", text: NEXT, early: true });
  deliver({ type: "step", task: "t1", n: 1, title: "Look at the screen", dry: false });
  deliver({ type: "stopped", task: "t1", withdrawn: true });
  expect(bar.current).toMatchObject({ phase: "guiding", request: "Show me how to export", guide: { title: "Choose PDF" }, message: "That's how you export", view, turns });
  expect(bar.current.liveVoice.on).toBe(true);
  says();
  expect(started()).toHaveLength(2);
});

it("the guide does not come back once the person stopped the task, or for a later one", () => {
  explained();
  says({ early: true });
  deliver({ type: "done", task: "t1", summary: "Opened", steps: 1 });
  says({ early: true });
  deliver({ type: "stopped", task: "t1", withdrawn: true });
  expect(bar.current).toMatchObject({ phase: "prompt", guide: null });
});

it("a task the person stopped does not bring the guide back", () => {
  explained();
  says({ early: true });
  bar.handle({ type: "stop" });
  deliver({ type: "stopped", task: "t1", withdrawn: true });
  expect(bar.current).toMatchObject({ phase: "stopped", guide: null });
  bar.handle({ type: "open" });
  deliver({ type: "stopped", task: "t1", withdrawn: true });
  expect(bar.current).toMatchObject({ phase: "prompt", guide: null });
});

it.each<[string, () => void]>([
  ["Cloud voice is off", () => deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" })],
  ["Private mode is on", () => bar.handle({ type: "setPreferences", chosen: { defaultView: "pill", sharing: { kind: "app", app: "Mail" } } })],
])("a late request leaves the guide as it is once %s", (_, change) => {
  explained();
  change();
  says();
  expect([started(), bar.current.phase, bar.current.guide?.title]).toEqual([[], "guiding", "Click Export"]);
});

it("blank words leave the guide as it is", () => {
  explained();
  deliver({ type: "voice_request", text: "  ", heard: "", submit: true });
  expect([started(), bar.current.phase]).toEqual([[], "guiding"]);
});

it("while the guide is still being explained, a request does not start", () => {
  deliver({ ...MARK, n: 1, title: "Click Export" });
  says();
  expect([started(), bar.current.phase]).toEqual([[], "guiding"]);
});
