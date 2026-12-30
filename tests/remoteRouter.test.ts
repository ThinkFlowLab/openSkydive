import { describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { routeRemote } from "../src/core/remoteRouter";

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const running = state([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "x", at: 0 }]);
const done = reduce(running, { type: "done", task: "t1", summary: "ok", steps: 0 });

describe("routeRemote", () => {
  it("starts a fresh task in the asked mode when nothing runs", () => {
    expect(routeRemote({ type: "run_task", text: "Export it", mode: "dry" }, initialState(), false)).toEqual([
      { type: "dismiss", remote: true },
      { type: "open", remote: true },
      { type: "submit", text: "Export it", mode: "dry" },
    ]);
  });

  it.each([["run_task", "submit"], ["drive", "drive"]] as const)("starts a %s in Background when asked to", (type, starts) => {
    expect(routeRemote({ type, text: "Export it", mode: "background" }, initialState(), false).at(-1)).toEqual({
      type: starts, text: "Export it", mode: "background",
    });
  });

  it("starts fresh even when a finished task is still on screen", () => {
    expect(routeRemote({ type: "run_task", text: "x", mode: "act" }, done, false)[0]).toEqual({ type: "dismiss", remote: true });
  });

  it("starts a task the calling agent drives, the same way", () => {
    expect(routeRemote({ type: "drive", text: "Mail it to Dana", mode: "act" }, done, false)).toEqual([
      { type: "dismiss", remote: true },
      { type: "open", remote: true },
      { type: "drive", text: "Mail it to Dana", mode: "act" },
    ]);
    expect(routeRemote({ type: "drive", text: "x", mode: "act" }, running, false)).toEqual([]);
  });

  it("does not interrupt a running task", () => {
    expect(routeRemote({ type: "run_task", text: "x", mode: "act" }, running, false)).toEqual([]);
  });

  it("carries a waiting request's id to the start, and turns it down while a task runs", () => {
    expect(routeRemote({ type: "run_task", text: "Export it", mode: "act", request: "q1" }, done, false).at(-1)).toEqual({
      type: "submit", text: "Export it", mode: "act", remote: "q1",
    });
    expect(routeRemote({ type: "drive", text: "Mail it", mode: "act", request: "q2" }, initialState(), false).at(-1)).toEqual({
      type: "drive", text: "Mail it", mode: "act", remote: "q2",
    });
    expect(routeRemote({ type: "run_task", text: "x", mode: "act", request: "q3" }, running, false)).toEqual([
      { type: "declineRemote", request: "q3" },
    ]);
    expect(routeRemote({ type: "drive", text: "x", mode: "act", request: "q4" }, running, false)).toEqual([
      { type: "declineRemote", request: "q4" },
    ]);
  });

  describe("while the bar has the keyboard", () => {
    const open: OverlayInput = { type: "ui/open" };
    const typed: OverlayInput = { type: "ui/typed", text: "delete the old invo" };
    const heard: OverlayInput = { type: "heard", task: "", text: "delete the old invo", final: false };
    const ended = [open, { type: "ui/submit", task: "t1", text: "x", at: 0 }, { type: "done", task: "t1", summary: "ok", steps: 0 }] as OverlayInput[];
    const routed = (inputs: OverlayInput[], atKeyboard: boolean, type: "run_task" | "drive" = "run_task") =>
      routeRemote({ type, text: "Export the ledger", mode: "act", request: "q1" }, state(inputs), atKeyboard)[0];

    it.each<[string, OverlayInput[]]>([
      ["the box is open", [open]],
      ["words are typed in it", [open, typed]],
      ["words are heard into it", [open, heard]],
      ["words are typed under an answer", [...ended, open, typed]],
    ])("turns a task down when %s, so the box and its words stay", (_, inputs) => {
      for (const type of ["run_task", "drive"] as const) expect(routed(inputs, true, type)).toEqual({ type: "declineRemote", request: "q1" });
      expect(routed(inputs, false)).toEqual({ type: "dismiss", remote: true });
    });

    it.each<[string, OverlayInput[]]>([
      ["the bar is closed, with words kept from before", [open, typed, { type: "ui/close" }]],
      ["an answer is open with nothing typed under it", [...ended, open]],
      ["an answer is on the pill with words kept", [...ended, open, typed, { type: "ui/close" }]],
    ])("starts a task when %s", (_, inputs) => {
      expect(routed(inputs, true)).toEqual({ type: "dismiss", remote: true });
    });

    it("still stops a task", () => {
      expect(routeRemote({ type: "stop" }, state([open, typed]), true)).toEqual([{ type: "stop" }]);
    });
  });

  it("stops", () => {
    expect(routeRemote({ type: "stop" }, running, false)).toEqual([{ type: "stop" }]);
  });

  it("changes mode", () => {
    expect(routeRemote({ type: "set_mode", mode: "guide", request: "q1" }, initialState(), false)).toEqual([{ type: "agentSetsMode", mode: "guide", request: "q1" }]);
  });

  it("ignores a request it does not know", () => {
    expect(routeRemote({ type: "teleport" } as never, initialState(), false)).toEqual([]);
  });
});

describe("cloud voice and remote requests", () => {
  it("no remote request turns cloud voice on", () => {
    const request = { type: "set_live_voice", on: true } as unknown as Parameters<typeof routeRemote>[0];
    expect(routeRemote(request, initialState(), false)).toEqual([]);
  });
});
