import { afterEach, beforeEach, expect, it } from "vitest";
import { MODE_BUSY, MODE_LOOSER, taskMode } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent, Mode, OverlayMode } from "../src/core/protocol";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { Controller } from "../src/ui/controller";
import { createShellSync } from "../src/ui/shellSync";
import { createView } from "../src/ui/view";

const MARK = { type: "guide", task: "t1", total: 0, shape: "circle", x: 1, y: 2, w: 3, h: 4, label: "" } as const;
const NEXT = "Open the notes app";

let sent: AgentCommand[];
let deliver: (event: AgentEvent) => void;
let bar: Controller;
let shell: [string, unknown][];
let refusals: (string | null)[];

const says = (more: { submit?: boolean } = {}): void =>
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

const setUp = (mode: OverlayMode): void => {
  sent = [];
  shell = [];
  refusals = [];
  const sync = createShellSync({ invoke: async (command, args) => void shell.push([command, args]) });
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: (listener) => { deliver = listener; return () => {}; } },
    render: sync, clock: () => 0, newTaskId: () => "t1", openPane: () => {}, preferences: { mode },
    answerMode: (_, refusal) => void refusals.push(refusal),
  });
  deliver({ type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" });
  bar.handle({ type: "open" });
};

beforeEach(() => {
  setUp("guide");
  bar.handle({ type: "submit", text: "Show me how to export" });
  sent = [];
});
afterEach(() => {
  bar.dispose();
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

/** What was told to History, the newest last. */
const recorded = (): unknown[] => shell.filter(([command]) => command === "record_history").map(([, args]) => {
  const { request, outcome, summary } = (args as { entry: { request: string; outcome: string; summary: string } }).entry;
  return [request, outcome, summary];
});
const GUIDE_ENTRY = ["Show me how to export", "done", "That's how you export"];
const waits = (): unknown[] => sent.flatMap((line) => (line.type === "voice_queue_wait" ? [line.on] : []));

it("a request that waited for the guide leaves its pointers, stays the next one, and starts once the person is through", () => {
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  explained();
  says();
  expect([started(), waits(), bar.current.phase, bar.current.guide?.title]).toEqual([[], [true], "guiding", "Click Export"]);
  deliver({ type: "voice_queue", text: "", count: 0 });
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  bar.handle({ type: "guideNext" });
  expect(waits()).toEqual([true]);
  bar.handle({ type: "guideNext" });
  expect([waits(), bar.current.phase]).toEqual([[true, false], "done"]);
  says();
  expect([started(), bar.current.draft]).toEqual([[["follow_up", NEXT]], ""]);
});

it("a request that waited for a guide which ended while paused leaves its pointers and waits for Done", () => {
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  deliver({ ...MARK, n: 1, title: "Click Export" });
  deliver({ ...MARK, n: 2, title: "Choose PDF" });
  deliver({ type: "paused", task: "t1", reason: "Paused", resumable: true });
  deliver({ type: "done", task: "t1", summary: "That's how you export", steps: 2 });
  says();
  expect([started(), waits(), bar.current.phase, bar.current.guide?.title]).toEqual([[], [true], "guiding", "Click Export"]);
  clicksThrough();
  expect([waits(), bar.current.phase]).toEqual([[true, false], "done"]);
});

it.each<[string, () => void, string]>([
  ["Done", clicksThrough, "done"],
  ["Stop", () => bar.handle({ type: "stop" }), "stopped"],
])("%s ends the wait also before the bridge has said that the request is queued again", (_, leaves, phase) => {
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  explained();
  says();
  deliver({ type: "voice_queue", text: "", count: 0 });
  leaves();
  expect([waits(), bar.current.phase]).toEqual([[true, false], phase]);
  bar.handle({ type: "open" });
  bar.handle({ type: "submit", text: "Show me how to print" });
  explained();
  clicksThrough();
  expect([waits(), bar.current.phase]).toEqual([[true, false], "done"]);
});

it("a voice that went off took the wait with it: Done tells the bridge nothing", () => {
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  explained();
  says();
  deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "limit" });
  clicksThrough();
  expect([waits(), bar.current.phase]).toEqual([[true], "done"]);
});

it("the pill says that a request waits and that Done starts it, once the guide is explained", () => {
  document.body.innerHTML = '<div id="root"></div>';
  const show = createView(document.getElementById("root")!, () => {}, () => NO_KEY_LABELS, true, async () => []);
  const meta = (): string | null | undefined => {
    show(bar.current);
    return document.querySelector(".pill .meta")?.textContent;
  };
  deliver({ type: "voice_queue", text: NEXT, count: 1 });
  deliver({ ...MARK, n: 1, title: "Click Export" });
  expect(meta()).toBe("Guide · Step 1");
  deliver({ type: "done", task: "t1", summary: "That's how you export", steps: 1 });
  expect(meta()).toBe("Request waits for Done");
  deliver({ type: "voice_queue", text: "", count: 0 });
  expect(meta()).toBe("Guide · Step 1");
});

it("ending a guide tells the bridge nothing when no request waits", () => {
  explained();
  clicksThrough();
  expect([bar.current.phase, waits()]).toEqual(["done", []]);
});

it("a request over a guide puts the guide in History once, before the request", () => {
  explained();
  says();
  expect(recorded()).toEqual([GUIDE_ENTRY]);
  deliver({ type: "done", task: "t1", summary: "Opened", steps: 1 });
  expect(recorded()).toEqual([GUIDE_ENTRY, [NEXT, "done", "Opened"]]);
});

it.each<[string, () => void, unknown[]]>([
  ["is done", () => deliver({ type: "done", task: "t1", summary: "Opened", steps: 1 }), [NEXT, "done", "Opened"]],
  ["fails", () => deliver({ type: "failed", task: "t1", reason: "No", detail: "" }), [NEXT, "failed", "No"]],
  ["is stopped", () => bar.handle({ type: "stop" }), [NEXT, "stopped", ""]],
])("a request over a guide is in History after the guide when its task %s", (_, ends, entry) => {
  explained();
  says();
  ends();
  expect([recorded(), bar.current.fresh]).toEqual([[GUIDE_ENTRY, entry], true]);
});

it("a request for another guide puts the first in History at once, and the second when the person is through", () => {
  explained();
  says();
  deliver({ ...MARK, n: 1, title: "Click Notes" });
  expect(recorded()).toEqual([GUIDE_ENTRY]);
  deliver({ type: "done", task: "t1", summary: "That's Notes", steps: 1 });
  expect([recorded(), bar.current.guide?.title]).toEqual([[GUIDE_ENTRY], "Click Notes"]);
  bar.handle({ type: "guideNext" });
  expect(recorded()).toEqual([GUIDE_ENTRY, [NEXT, "done", "That's Notes"]]);
});

it.each<[string, () => void]>([
  ["Cloud voice is off", () => deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" })],
  ["Private mode is on", () => bar.handle({ type: "setPreferences", chosen: { sharing: { kind: "app", app: "Mail" } } })],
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

const modesRecorded = (): unknown[] => shell.filter(([command]) => command === "record_history").map(([, args]) => (args as { entry: { mode: string } }).entry.mode);

it("another agent's guide is in History as a guide, and what you ask over it in your own mode", () => {
  bar.dispose();
  setUp("act");
  bar.handle({ type: "drive", text: "Show me how to export", mode: "guide" });
  explained();
  says();
  deliver({ type: "done", task: "t1", summary: "Opened", steps: 1 });
  expect(modesRecorded()).toEqual(["guide", "act"]);
});

it.each<[OverlayMode, Mode, OverlayMode, string | null]>([
  ["act", "dry", "dry", null],
  ["act", "act", "act", null],
  ["dry", "act", "dry", MODE_LOOSER],
])("a request over another agent's guide in %s mode of the person: an agent sets %s only once it is over", (mine, asked, then, answer) => {
  const asks = (): void => bar.handle({ type: "agentSetsMode", mode: asked, request: "m1" });
  bar.dispose();
  setUp(mine);
  bar.handle({ type: "drive", text: "Show me how to export", mode: "guide" });
  explained();
  asks();
  says();
  asks();
  expect([taskMode(bar.current), bar.current.mode]).toEqual([mine, mine]);
  deliver({ type: "done", task: "t1", summary: "Opened", steps: 1 });
  asks();
  expect([bar.current.mode, refusals]).toEqual([then, [MODE_BUSY, MODE_BUSY, answer]]);
});
