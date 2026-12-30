import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { agentMode, parseEvent, type AgentCommand, type AgentEvent, type Mode, type OverlayMode, type VoiceProvider } from "../src/core/protocol";
import { MODE_BUSY, MODE_LOOSER, takesDictation, taskMode, type OverlayState, type Preferences, type Sharing } from "../src/core/overlayState";
import type { Intent } from "../src/core/intent";
import { createShellSync } from "../src/ui/shellSync";
import { routeRemote } from "../src/core/remoteRouter";
import { routeShortcut } from "../src/core/shortcutRouter";
import type { AgentTransport, EventListener } from "../src/transport/transport";
import { Controller, NOTICE_MS, PAUSE_KEY_MS, RESULT_MS, VOICE_ALERT_MS, VOICE_CONNECT_MAX_MS, VOICE_CONNECT_MS, VOICE_DRAFT_MS } from "../src/ui/controller";

class RecordingTransport implements AgentTransport {
  sent: AgentCommand[] = [];
  private listener: EventListener = () => {};
  send(command: AgentCommand): void {
    this.sent.push(command);
  }
  onEvent(listener: EventListener): () => void {
    this.listener = listener;
    return () => {};
  }
  deliver(event: AgentEvent): void {
    this.listener(event);
  }
}

let transport: RecordingTransport;
let shown: OverlayState[];
let controller: Controller;
let now: number;
let opened: string[];
const last = (): OverlayState => shown.at(-1) as OverlayState;

beforeEach(() => {
  vi.useFakeTimers();
  transport = new RecordingTransport();
  shown = [];
  now = 1_000;
  opened = [];
  let id = 0;
  controller = new Controller({
    transport,
    render: (state) => shown.push(state),
    clock: () => now,
    newTaskId: () => `t${++id}`,
    openPane: (pane) => opened.push(pane),
  });
});
afterEach(() => vi.useRealTimers());

const start = (text = "Export this report"): void => {
  controller.handle({ type: "open" });
  controller.handle({ type: "submit", text });
};

/** What the core sends the overlay for a start it refused (src-tauri/src/remote.rs pins the same line). */
const REFUSED_LINE =
  '{"dir":"event","task":"r1","type":"stopped"}';

describe("getting ready when the bar opens", () => {
  let asked: number;
  const readying = (): Controller =>
    new Controller({ transport, render: () => {}, clock: () => now, newTaskId: () => "t1", openPane: () => {}, getReady: () => void asked++ });
  beforeEach(() => void (asked = 0));

  it("asks each time the person opens it", () => {
    const bar = readying();
    bar.handle({ type: "open" });
    expect(asked).toBe(1);
    bar.handle({ type: "close" });
    bar.handle({ type: "open" });
    expect(asked).toBe(2);
  });

  it("does not ask when another agent opens it", () => {
    readying().handle({ type: "open", remote: true });
    expect(asked).toBe(0);
  });
});

describe("the pause key, when its first key paused the task by itself", () => {
  const paused: AgentEvent = { type: "paused", task: "t1", reason: "Paused: you used the mouse or keyboard", resumable: true };
  const press = (): void => {
    const intent = routeShortcut("pause", last());
    if (intent !== null) controller.handle(intent);
  };
  const sent = (): string[] => transport.sent.slice(1).map(({ type }) => type);

  it("pauses, and goes on with the next press", () => {
    start();
    transport.deliver(paused);
    now += 120;
    press();
    expect(sent()).toEqual(["pause"]);
    expect(last().phase).toBe("paused");
    now += 300;
    press();
    expect(sent()).toEqual(["pause", "resume"]);
  });

  it("goes on when the task has been paused for a while, or by Pause", () => {
    start();
    transport.deliver(paused);
    now += PAUSE_KEY_MS;
    press();
    transport.deliver({ type: "resumed", task: "t1" });
    press();
    transport.deliver(paused);
    now += 300;
    press();
    expect(sent()).toEqual(["resume", "pause", "resume"]);
  });

  it("counts from this task's own pause, not from one of a task before", () => {
    start();
    transport.deliver(paused);
    controller.handle({ type: "stop" });
    transport.deliver({ type: "stopped", task: "t1" });
    now += 60_000;
    start("Another");
    transport.deliver({ ...paused, task: "t2" });
    now += 120;
    press();
    expect(transport.sent.at(-1)).toEqual({ type: "pause", task: "t2" });
  });

  it("leaves the Resume button alone", () => {
    start();
    transport.deliver(paused);
    controller.handle({ type: "resume" });
    expect(sent()).toEqual(["resume"]);
  });
});

describe("Controller", () => {
  it("opens a Settings pane without changing the overlay", () => {
    const before = shown.length;
    controller.handle({ type: "openPane", pane: "models" });
    expect(opened).toEqual(["models"]);
    expect(shown).toHaveLength(before);
  });

  it("renders the idle state at once", () => {
    expect(last().phase).toBe("idle");
  });

  it("returns focus with a request typed at the prompt", () => {
    controller.handle({ type: "open" });
    const sending = vi.spyOn(transport, "send");
    controller.handle({ type: "submit", text: "next tab" });
    expect(sending).toHaveBeenCalledWith(expect.objectContaining({ type: "start" }), true);
  });

  it("starts a task in the chosen mode", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "dry" });
    controller.handle({ type: "submit", text: "Export this report" });
    expect(transport.sent).toEqual([{ type: "start", task: "t1", text: "Export this report", mode: "dry", ui: ["confirm_picture"] }]);
    expect(last().phase).toBe("thinking");
  });

  it("starts a task in Background mode as Act that leaves the app where it is", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "background" });
    controller.handle({ type: "submit", text: "Export this report" });
    expect(transport.sent).toEqual([
      { type: "start", task: "t1", text: "Export this report", mode: "act", background: true, ui: ["confirm_picture"] },
    ]);
  });

  it("starts a task another agent drives, in the chosen mode, as a drive command", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "guide" });
    controller.handle({ type: "drive", text: "Mail the report to Dana" });
    expect(transport.sent).toEqual([{ type: "drive", task: "t1", text: "Mail the report to Dana", mode: "guide" }]);
    expect(last().phase).toBe("thinking");
  });

  it("does not drive while a task runs", () => {
    start();
    controller.handle({ type: "drive", text: "Something else" });
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
  });

  describe("another agent's waiting request", () => {
    let declined: string[];
    let answered: [string, string | null][];
    let remote: Controller;
    beforeEach(() => {
      declined = [];
      answered = [];
      let id = 0;
      remote = new Controller({
        transport,
        render: (state) => shown.push(state),
        clock: () => now,
        newTaskId: () => `r${++id}`,
        openPane: (pane) => opened.push(pane),
        declineRemote: (request) => declined.push(request),
        answerMode: (request, refusal) => answered.push([request, refusal]),
      });
    });
    afterEach(() => remote.dispose());

    it("is named by the start or drive that takes it up", () => {
      remote.handle({ type: "open" });
      remote.handle({ type: "submit", text: "Export it", remote: "q1" });
      expect(transport.sent).toEqual([
        { type: "start", task: "r1", text: "Export it", mode: "act", ui: ["confirm_picture"], remote: "q1" },
      ]);
      remote.handle({ type: "stop" });
      remote.handle({ type: "dismiss" });
      remote.handle({ type: "open" });
      remote.handle({ type: "drive", text: "Mail it", remote: "q2" });
      expect(transport.sent.at(-1)).toEqual({ type: "drive", task: "r2", text: "Mail it", mode: "act", remote: "q2" });
      expect(declined).toEqual([]);
    });

    it("is turned down when the overlay cannot start it, and no command names it", () => {
      remote.handle({ type: "open" });
      remote.handle({ type: "submit", text: "Mine" });
      remote.handle({ type: "drive", text: "Theirs", remote: "q1" });
      remote.handle({ type: "submit", text: "   ", remote: "q2" });
      remote.handle({ type: "declineRemote", request: "q3" });
      expect(declined).toEqual(["q1", "q2", "q3"]);
      expect(transport.sent.some((command) => "remote" in command)).toBe(false);
    });

    it("never becomes a new instruction for the task the person runs, while the person's own words do", () => {
      remote.handle({ type: "open" });
      remote.handle({ type: "submit", text: "Export this report" });
      transport.deliver({ type: "step", task: "r1", n: 1, title: "Typing 30", dry: false });
      remote.handle({ type: "submit", text: "Delete the report instead", remote: "q1" });
      expect(declined).toEqual(["q1"]);
      expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
      remote.handle({ type: "submit", text: "Not 30, make it 20" });
      expect(transport.sent.at(-1)).toEqual({
        type: "follow_up", task: "r1", text: "Not 30, make it 20", steer: true, ui: ["confirm_picture"],
      });
      expect(transport.sent.some((command) => "remote" in command)).toBe(false);
    });

    /** The other agent's request, refused by the core because it ran out (remote.rs, `asker`), as the overlay gets it. */
    const refusedByCore = (): void => {
      remote.handle({ type: "open" });
      remote.handle({ type: "submit", text: "Export the ledger and mail it", remote: "q1" });
      const refused = parseEvent(REFUSED_LINE);
      expect(refused).not.toBeNull();
      transport.deliver(refused as AgentEvent);
    };

    it("leaves no task on screen when the core did not make a start whose request ran out", () => {
      refusedByCore();
      expect(last()).toMatchObject({ task: null, request: "" });
    });

    it("cannot rerun a refused request as the person's own task", () => {
      refusedByCore();
      remote.handle({ type: "retry" });
      expect(transport.sent.filter((command) => command.type === "start")).toHaveLength(1);
    });

    it("does not carry a refused request into the person's next task", () => {
      refusedByCore();
      remote.handle({ type: "open" });
      remote.handle({ type: "submit", text: "Open my calendar" });
      const next = transport.sent.at(-1);
      expect(next).toMatchObject({ type: "start", text: "Open my calendar" });
      expect(JSON.stringify(next)).not.toContain("ledger");
    });

    it.each(["run_task", "drive"] as const)("keeps another agent's stopped %s out of the person's next task", (type) => {
      for (const intent of routeRemote({ type, text: "Export the ledger", mode: "act", request: "q1" }, remote.current, false)) remote.handle(intent);
      for (const intent of routeRemote({ type: "stop" }, remote.current, false)) remote.handle(intent);
      expect(last()).toMatchObject({ phase: "stopped", turns: [] });
      remote.handle({ type: "open", followUp: true });
      remote.handle({ type: "submit", text: "Open my calendar" });
      expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Open my calendar" });
      expect(JSON.stringify(transport.sent.at(-1))).not.toContain("ledger");
    });

    it("stays another agent's when the person retries it", () => {
      for (const intent of routeRemote({ type: "run_task", text: "Export the ledger", mode: "act", request: "q1" }, remote.current, false)) remote.handle(intent);
      transport.deliver({ type: "failed", task: last().task as string, reason: "No Export button", detail: "" });
      for (const intent of [{ type: "retry" }, { type: "stop" }, { type: "open", followUp: true }, { type: "submit", text: "Open my calendar" }] as Intent[]) remote.handle(intent);
      expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Open my calendar" });
    });

    it("stays out of the task after next too, once the person followed it up", () => {
      for (const intent of routeRemote({ type: "run_task", text: "Export the ledger", mode: "act", request: "q1" }, remote.current, false)) remote.handle(intent);
      transport.deliver({ type: "done", task: last().task as string, summary: "ok", steps: 1 });
      for (const intent of [{ type: "open" }, { type: "submit", text: "Mail it" }, { type: "stop" }, { type: "open", followUp: true }] as Intent[]) remote.handle(intent);
      expect(last()).toMatchObject({ phase: "prompt", turns: [] });
    });

    /** The person keeps `mine`; another agent asks for a task in `theirs`, which this runs. */
    const agentRuns = (mine: OverlayMode, theirs: OverlayMode, type: "run_task" | "drive" = "run_task"): string => {
      remote.handle({ type: "setMode", mode: mine });
      for (const intent of routeRemote({ type, text: "Export the ledger", mode: theirs, request: "q1" }, remote.current, false)) remote.handle(intent);
      return last().task as string;
    };

    it.each<[OverlayMode, Mode, "run_task" | "drive"]>([["dry", "act", "run_task"], ["dry", "act", "drive"], ["guide", "act", "run_task"], ["background", "dry", "run_task"], ["act", "guide", "drive"]])(
      "in %s mode of the person runs in %s as a %s, and the person's next request runs in their own",
      (mine, theirs, type) => {
        const task = agentRuns(mine, theirs, type);
        expect(transport.sent.at(-1)).toMatchObject({ task, mode: theirs });
        expect(transport.sent.at(-1)).not.toHaveProperty("background");
        transport.deliver({ type: "done", task, summary: "ok", steps: 0 });
        expect(last().mode).toBe(mine);
        remote.handle({ type: "open" });
        remote.handle({ type: "submit", text: "delete the old invoices" });
        const own = mine === "background" ? { mode: "act", background: true } : { mode: mine };
        expect(transport.sent.slice(-2)).toMatchObject([{ type: "set_mode", ...own }, { type: "follow_up", text: "delete the old invoices" }]);
        transport.deliver({ type: "done", task, summary: "ok", steps: 0 });
        for (const intent of [{ type: "dismiss" }, { type: "open" }, { type: "submit", text: "delete the old invoices" }] as Intent[]) remote.handle(intent);
        expect(transport.sent.at(-1)).toMatchObject({ type: "start", ...own });
      },
    );

    it.each(["run_task", "drive"] as const)("in Act mode of the person runs a %s in Background when the agent asks for it", (type) => {
      const task = agentRuns("act", "background", type);
      expect(transport.sent.at(-1)).toMatchObject({ task, mode: "act", background: true });
      transport.deliver({ type: "done", task, summary: "ok", steps: 0 });
      expect(last().mode).toBe("act");
    });

    it.each<OverlayMode>(["act", "background", "dry", "guide"])("retried after it failed in Background runs in the person's %s mode", (mine) => {
      transport.deliver({ type: "failed", task: agentRuns(mine, "background"), reason: "No Export button", detail: "" });
      remote.handle({ type: "retry" });
      expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Export the ledger", ...agentMode(mine) });
      expect("background" in transport.sent.at(-1)!).toBe(mine === "background");
    });

    it.each<[OverlayMode, Mode, Mode]>([["dry", "act", "dry"], ["act", "dry", "dry"], ["act", "guide", "guide"], ["act", "act", "act"], ["guide", "act", "guide"]])(
      "retried in %s mode of the person after it failed in %s, runs in %s",
      (mine, theirs, runs) => {
        const task = agentRuns(mine, theirs);
        transport.deliver({ type: "failed", task, reason: "No Export button", detail: "" });
        remote.handle({ type: "retry" });
        expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Export the ledger", mode: runs });
        expect(last().mode).toBe(mine);
      },
    );

    it("stays a plan when Private mode held it back and the person tries it again", () => {
      remote.handle({ type: "setPreferences", chosen: { sharing: { kind: "unpicked" } } });
      agentRuns("act", "dry");
      expect(last().phase).toBe("failed");
      remote.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
      remote.handle({ type: "retry" });
      expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Export the ledger", mode: "dry" });
    });

    it("is not a task the person asks for aloud", () => {
      remote.handle({ type: "open" });
      transport.deliver({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
      transport.deliver({ type: "voice_request", text: "Open Mail", heard: "Open Mail", submit: true });
      expect(last()).toMatchObject({ phase: "thinking", request: "Open Mail", fromAgent: false });
    });

    it.each(["run_task", "drive"] as const)("binds the person's typed request after %s on Linux", (kind) => {
      const task = agentRuns("act", "dry", kind);
      transport.deliver({ type: "done", task, summary: "ok", steps: 1 });
      remote.handle({ type: "open" });
      const invoke = vi.fn(async () => null);
      const sync = createShellSync({ invoke }, "linux");
      sync(last());
      const send = vi.spyOn(transport, "send");
      remote.handle({ type: "submit", text: "next tab" });
      sync(last());
      expect(last().fromAgent).toBe(true);
      expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ type: "follow_up", task }), true);
      expect(invoke).not.toHaveBeenCalledWith("return_focus");
    });

    it("followed up by the person, runs in their own mode also when that is tried again", () => {
      const task = agentRuns("dry", "act");
      transport.deliver({ type: "done", task, summary: "ok", steps: 1 });
      remote.handle({ type: "submit", text: "Mail it" });
      transport.deliver({ type: "failed", task, reason: "Timed out", detail: "" });
      const before = transport.sent.length;
      remote.handle({ type: "retry" });
      expect(transport.sent.slice(before)).toMatchObject([{ type: "set_mode", mode: "dry" }, { type: "follow_up", task, text: "Mail it" }]);
    });

    it("runs in the mode the person picks once it failed", () => {
      transport.deliver({ type: "failed", task: agentRuns("act", "dry"), reason: "No", detail: "" });
      for (const intent of [{ type: "setMode", mode: "guide" }, { type: "retry" }] as Intent[]) remote.handle(intent);
      expect(transport.sent.at(-1)).toMatchObject({ type: "start", mode: "guide" });
    });

    it("leaves the person's mode alone when the page is loaded again while it runs", () => {
      remote.handle({ type: "setMode", mode: "dry" });
      remote.pickUp({ command: { task: "t9", text: "Export", mode: "act" }, fromAgent: true, elapsedMs: 0, events: [] });
      expect([last().mode, taskMode(last())]).toEqual(["dry", "act"]);
      transport.deliver({ type: "stopped", task: "t9" });
      expect([last().mode, taskMode(last())]).toEqual(["dry", "dry"]);
    });

    describe("to set the mode", () => {
      /** Another agent calls set_mode, as the core passes it on. */
      const asks = (mode: Mode, request = "m1"): void => {
        for (const intent of routeRemote({ type: "set_mode", mode, request }, remote.current, false)) remote.handle(intent);
      };
      const mine = (mode: OverlayMode): void => remote.handle({ type: "setMode", mode });
      const runs = (): unknown => {
        for (const intent of [{ type: "open" }, { type: "submit", text: "Delete the old invoices" }] as Intent[]) remote.handle(intent);
        return transport.sent.at(-1);
      };

      it.each<[OverlayMode, Mode, OverlayMode]>([
        ["act", "dry", "dry"], ["act", "guide", "guide"], ["background", "dry", "dry"], ["background", "guide", "guide"],
        ["dry", "guide", "guide"], ["guide", "dry", "dry"], ["act", "act", "act"], ["background", "act", "background"], ["dry", "dry", "dry"],
      ])("from %s to %s leaves %s, and says it is taken", (from, to, then) => {
        mine(from);
        asks(to);
        expect([last().mode, answered]).toEqual([then, [["m1", null]]]);
        expect(runs()).toMatchObject({ type: "start", ...agentMode(then) });
      });

      it.each<OverlayMode>(["dry", "guide"])("from %s to act is refused with the reason, and the person's next request still clicks nothing", (from) => {
        mine(from);
        asks("act");
        expect([last().mode, answered]).toEqual([from, [["m1", MODE_LOOSER]]]);
        expect(runs()).toMatchObject({ type: "start", mode: from });
      });

      it("is refused to every agent after one made it stricter, and the person's own pick always counts", () => {
        asks("dry", "m1");
        asks("act", "m2");
        expect([last().mode, answered]).toEqual(["dry", [["m1", null], ["m2", MODE_LOOSER]]]);
        mine("act");
        expect(last().mode).toBe("act");
      });

      it("is refused while a task runs, whoever's it is", () => {
        const task = agentRuns("act", "dry");
        asks("guide");
        transport.deliver({ type: "done", task, summary: "ok", steps: 0 });
        expect([last().mode, answered]).toEqual(["act", [["m1", MODE_BUSY]]]);
      });

      it.each<[OverlayMode, Mode]>([["act", "act"], ["background", "act"]])(
        "to what the person has (%s) does not make the plan of an agent's task real when it is tried again",
        (own, asked) => {
          transport.deliver({ type: "failed", task: agentRuns(own, "dry"), reason: "No", detail: "" });
          asks(asked);
          remote.handle({ type: "retry" });
          expect(transport.sent.at(-1)).toMatchObject({ type: "start", mode: "dry" });
        },
      );

      it("counts for a request Private mode held back, when the person tries it again", () => {
        remote.handle({ type: "setPreferences", chosen: { sharing: { kind: "unpicked" } } });
        mine("dry");
        runs();
        asks("act");
        remote.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
        remote.handle({ type: "retry" });
        expect(transport.sent.at(-1)).toMatchObject({ type: "start", mode: "dry" });
      });

      it("is refused by the mode of the person's task that a page loaded again shows", () => {
        remote.pickUp({ command: { task: "t9", text: "Export", mode: "dry" }, fromAgent: false, elapsedMs: 0, events: [] });
        transport.deliver({ type: "stopped", task: "t9" });
        asks("act");
        expect([last().mode, answered]).toEqual(["dry", [["m1", MODE_LOOSER]]]);
      });
    });

    it("is never named by the person's own start", () => {
      remote.handle({ type: "open" });
      remote.handle({ type: "submit", text: "Reply to Mara" });
      expect(transport.sent).toEqual([{ type: "start", task: "r1", text: "Reply to Mara", mode: "act", ui: ["confirm_picture"] }]);
    });
  });

  it("sends nothing for an empty request", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "  " });
    expect(transport.sent).toEqual([]);
  });

  it("shows what the agent reports", () => {
    start();
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false });
    expect(last()).toMatchObject({ phase: "working", step: { title: "Clicking Export" } });
  });

  it("continues the same conversation for a follow-up", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Now email it" });
    expect(transport.sent.at(-1)).toEqual({
      type: "follow_up",
      task: "t1",
      text: "Now email it",
      previous_request: "Export this report", previous_summary: "ok",
      ui: ["confirm_picture"],
    });
  });

  it("sends words typed while the task works as a new instruction for it, not a new task", () => {
    start();
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Typing 30", dry: false });
    controller.handle({ type: "submit", text: "Not 30, make it 20" });
    expect(transport.sent.at(-1)).toEqual({ type: "follow_up", task: "t1", text: "Not 30, make it 20", steer: true, ui: ["confirm_picture"] });
    expect(last()).toMatchObject({ phase: "working", task: "t1", request: "Export this report" });
    expect(transport.sent.map((c) => c.type)).toEqual(["start", "follow_up"]);
  });

  it("allows no question while new words are on their way, and none once they withdrew it", () => {
    start();
    transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" });
    controller.handle({ type: "submit", text: "Not 30" });
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent.map((c) => c.type)).toEqual(["start", "follow_up"]);
    transport.deliver({ type: "steer", task: "t1", state: "taken" });
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent.map((c) => c.type)).toEqual(["start", "follow_up"]);
    expect(last()).toMatchObject({ phase: "thinking", confirm: null });
  });

  it("sends one change at a time: the next waits for the bridge's answer to this one", () => {
    start();
    controller.handle({ type: "submit", text: "Not 30" });
    controller.handle({ type: "submit", text: "Make it 20" });
    expect(transport.sent.map((c) => c.type)).toEqual(["start", "follow_up"]);
    transport.deliver({ type: "steer", task: "t1", state: "taken" });
    controller.handle({ type: "submit", text: "Make it 20" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", text: "Make it 20", steer: true });
  });

  it("sends a follow-up, not a change, once the task has ended", () => {
    start();
    controller.handle({ type: "submit", text: "Not 30" });
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    transport.deliver({ type: "steer", task: "t1", state: "not_taken" });
    controller.handle({ type: "submit", text: "Not 30" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", text: "Not 30", previous_summary: "ok" });
    expect(transport.sent.at(-1)).not.toHaveProperty("steer");
  });

  it("still lets a question be answered no while new words are on their way", () => {
    start();
    transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" });
    controller.handle({ type: "submit", text: "Not 30" });
    controller.handle({ type: "answer", allow: false });
    expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c1", allow: false });
  });

  it("says what the task asked and how it ended, for a bridge that was restarted since", () => {
    start("Export the Q3 report");
    transport.deliver({ type: "done", task: "t1", summary: "Saved Q3.pdf to Desktop", steps: 2 });
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Now email it" });
    expect(transport.sent.at(-1)).toMatchObject({
      previous_request: "Export the Q3 report",
      previous_summary: "Saved Q3.pdf to Desktop",
    });
  });

  it("tells the agent the new mode before a follow-up in another mode", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "guide" });
    controller.handle({ type: "submit", text: "How do I export?" });
    expect(transport.sent.slice(-2)).toEqual([
      { type: "set_mode", mode: "guide" },
      { type: "follow_up", task: "t1", text: "How do I export?", previous_request: "Export this report", previous_summary: "ok", ui: ["confirm_picture"] },
    ]);
  });

  it("tells the agent Background before a follow-up, and Act again after it", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "background" });
    controller.handle({ type: "submit", text: "Now email it" });
    expect(transport.sent.at(-2)).toEqual({ type: "set_mode", mode: "act", background: true });
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "act" });
    controller.handle({ type: "submit", text: "And print it" });
    expect(transport.sent.at(-2)).toEqual({ type: "set_mode", mode: "act" });
  });

  it("says the mode before every follow-up: a bridge restarted since would run it in Act", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Now email it" });
    expect(transport.sent.map((c) => c.type)).toEqual(["start", "set_mode", "follow_up"]);
  });

  it("keeps Dry run for what follows a stopped dry run", () => {
    controller.handle({ type: "setMode", mode: "dry" });
    start();
    controller.handle({ type: "stop" });
    controller.handle({ type: "open", followUp: true });
    controller.handle({ type: "submit", text: "Try the File menu" });
    expect(transport.sent.slice(-2)).toMatchObject([{ type: "set_mode", mode: "dry" }, { type: "follow_up", task: "t2" }]);
  });

  it.each<[string, (bar: Controller) => void]>([
    ["shortcut", (bar) => bar.toggle()],
    ["open", (bar) => bar.handle({ type: "open" })],
  ])("says nothing of a stopped task in a request made after opening the bar by %s", (_, openBar) => {
    start();
    controller.handle({ type: "stop" });
    openBar(controller);
    controller.handle({ type: "submit", text: "Open my calendar" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", task: "t2", text: "Open my calendar" });
    expect(JSON.stringify(transport.sent.at(-1))).not.toContain("Export this report");
  });

  it("tells the agent what a stopped task was about when it is followed up", () => {
    start();
    controller.handle({ type: "stop" });
    controller.handle({ type: "open", followUp: true });
    controller.handle({ type: "submit", text: "Try the File menu" });
    expect(transport.sent.at(-1)).toMatchObject({
      type: "follow_up", task: "t2", text: "Try the File menu", previous_request: "Export this report", previous_summary: "Stopped",
    });
    controller.handle({ type: "stop" });
    controller.handle({ type: "open", followUp: true });
    controller.handle({ type: "submit", text: "Leave it open" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", task: "t3", previous_request: "Try the File menu" });
  });

  it("stops the task, and keeps its Follow up until it is dismissed", () => {
    start();
    controller.handle({ type: "stop" });
    expect(transport.sent.at(-1)).toEqual({ type: "stop", task: "t1" });
    expect(last().phase).toBe("stopped");
    now += NOTICE_MS - 1_000;
    vi.advanceTimersByTime(1_000);
    expect(last().phase).toBe("stopped");
    now += 1_000;
    vi.advanceTimersByTime(1_000);
    expect(last()).toMatchObject({ phase: "stopped", fresh: false });
    controller.handle({ type: "dismiss" });
    expect(last().phase).toBe("idle");
  });

  it("starts a task of its own from a finished one's box once New task was pressed", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "Saved", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "newTask" });
    controller.handle({ type: "submit", text: "What is the weather" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", task: "t2", text: "What is the weather" });
    expect(transport.sent.at(-1)).not.toHaveProperty("previous_request");
  });

  it("shows a finished task fresh for a few seconds, then keeps its result", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "Sent the report", steps: 1 });
    expect(last()).toMatchObject({ phase: "done", fresh: true });
    now += RESULT_MS - 1_000;
    vi.advanceTimersByTime(1_000);
    expect(last().fresh).toBe(true);
    now += 1_000;
    vi.advanceTimersByTime(1_000);
    expect(last()).toMatchObject({ phase: "done", fresh: false, message: "Sent the report" });
  });

  it("sends no stop when nothing is running", () => {
    controller.handle({ type: "stop" });
    expect(transport.sent).toEqual([]);
  });

  it("pauses and resumes the agent", () => {
    start();
    controller.handle({ type: "pause" });
    controller.handle({ type: "resume" });
    expect(transport.sent.slice(1)).toEqual([
      { type: "pause", task: "t1" },
      { type: "resume", task: "t1" },
    ]);
  });

  it("answers the question that was asked", () => {
    start();
    transport.deliver({ type: "confirm", task: "t1", id: "c7", question: "Send?", allow: "Send" });
    controller.handle({ type: "answer", allow: false });
    expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c7", allow: false });
    expect(last().phase).toBe("thinking");
  });

  it("says with every request that this overlay shows a confirm's picture", () => {
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Now email it" });
    expect(transport.sent.map((c) => [c.type, "ui" in c ? c.ui : undefined])).toEqual([
      ["start", ["confirm_picture"]],
      ["set_mode", undefined],
      ["follow_up", ["confirm_picture"]],
    ]);
  });

  it("sends no allow for a question with a picture until the panel has shown it", () => {
    start();
    transport.deliver({
      type: "confirm",
      task: "t1",
      id: "c2",
      question: "Click in the area?",
      allow: "Allow",
      preview: "data:image/png;base64,iVBORw0KGgo=",
    });
    expect(last().view).toBe("pill");
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
    controller.handle({ type: "open" });
    controller.handle({ type: "picture", id: "c2", shown: true });
    // Drawn is not enough: the picture and the question must have been in the panel's visible area too.
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
    controller.handle({ type: "seen", id: "c2", part: "picture" });
    controller.handle({ type: "seen", id: "c2", part: "question" });
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c2", allow: true });
    // Opened from the pill for this question: answering it goes back to the pill.
    expect(last().view).toBe("pill");
  });

  it("sends only a skip for a question whose picture could not be shown", () => {
    start();
    transport.deliver({ type: "confirm", task: "t1", id: "c2", question: "Click?", allow: "Allow", preview: "" });
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
    controller.handle({ type: "answer", allow: false });
    expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c2", allow: false });
  });

  it("ignores an answer when nothing was asked", () => {
    start();
    controller.handle({ type: "answer", allow: true });
    expect(transport.sent).toHaveLength(1);
  });

  it("retries the same request as a fresh task after a failure", () => {
    start("Export this report");
    transport.deliver({ type: "failed", task: "t1", reason: "no", detail: "" });
    controller.handle({ type: "retry" });
    expect(transport.sent.at(-1)).toEqual({ type: "start", task: "t2", text: "Export this report", mode: "act", ui: ["confirm_picture"], retry_of: "t1" });
  });

  it("retries with the change the agent read, not the request it changed, and recalls it in a follow-up", () => {
    start("Enter 30");
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Typing", dry: false });
    controller.handle({ type: "submit", text: "Not 30, enter 20" });
    transport.deliver({ type: "steer", task: "t1", state: "taken" });
    transport.deliver({ type: "steer", task: "t1", state: "read" });
    transport.deliver({ type: "failed", task: "t1", reason: "Timed out", detail: "" });
    const asked = "Enter 30\n\nChanged while it ran: Not 30, enter 20";
    controller.handle({ type: "submit", text: "Try once more" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", previous_request: asked });
    transport.deliver({ type: "failed", task: "t1", reason: "Timed out", detail: "" });
    controller.handle({ type: "retry" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", text: "Try once more", previous_request: asked });

    controller.handle({ type: "dismiss" });
    start("Enter 30");
    const { task } = last();
    if (task === null) throw new Error("no task");
    transport.deliver({ type: "step", task, n: 1, title: "Typing", dry: false });
    controller.handle({ type: "submit", text: "Not 30, enter 20" });
    transport.deliver({ type: "steer", task, state: "taken" });
    transport.deliver({ type: "steer", task, state: "read" });
    transport.deliver({ type: "failed", task, reason: "Timed out", detail: "" });
    controller.handle({ type: "retry" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: asked, mode: "act" });
  });

  it("counts elapsed time while a task runs", () => {
    start();
    now = 4_000;
    vi.advanceTimersByTime(1_000);
    expect(last().elapsedMs).toBe(3_000);
  });

  it("moves through guide pointers without telling the agent", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "guide" });
    controller.handle({ type: "submit", text: "How do I export?" });
    const mark = { type: "guide", task: "t1", total: 2, shape: "circle", x: 1, y: 2, w: 3, h: 4, label: "" } as const;
    transport.deliver({ ...mark, n: 1, title: "First" });
    transport.deliver({ ...mark, n: 2, title: "Second" });
    controller.handle({ type: "guideNext" });
    expect(last().guide?.title).toBe("Second");
    expect(transport.sent).toHaveLength(1);
  });

  it("puts heard words in the bar", () => {
    controller.handle({ type: "open" });
    controller.hear("export this");
    expect(last().draft).toBe("export this");
  });

  it("toggles between closed and open from the hotkey", () => {
    controller.toggle();
    expect(last().phase).toBe("prompt");
    controller.toggle();
    expect(last().phase).toBe("idle");
  });

  it("stops listening and ticking when disposed", () => {
    start();
    controller.dispose();
    const count = shown.length;
    vi.advanceTimersByTime(5_000);
    expect(shown).toHaveLength(count);
  });
});

describe("a page loaded in the middle of a task", () => {
  const step = { dir: "event", type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false };
  const confirm = { dir: "event", type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" };
  const live = { command: { task: "t1", text: "Export", mode: "act" as const }, fromAgent: false, elapsedMs: 400, events: [step, confirm, { type: "unknown" }] };

  it("shows the task, its steps and the open question, and Stop and the answer reach that task", () => {
    controller.pickUp(live);
    expect(last()).toMatchObject({ phase: "confirm", request: "Export", mode: "act", startedAt: 600, confirm: { id: "c1", question: "Send it?" } });
    expect(last().steps.map((shownStep) => shownStep.title)).toEqual(["Clicking Export"]);
    controller.handle({ type: "answer", allow: false });
    controller.handle({ type: "stop" });
    expect(transport.sent).toEqual([{ type: "answer", task: "t1", id: "c1", allow: false }, { type: "stop", task: "t1" }]);
  });

  it("shows a Background task and a follow-up in their mode", () => {
    controller.pickUp({ ...live, command: { task: "t1", text: "Export", mode: "act", background: true }, events: [] });
    expect(last().mode).toBe("background");
    transport.deliver({ type: "stopped", task: "t1" });
    controller.handle({ type: "dismiss" });
    controller.pickUp({ ...live, command: { task: "t2", text: "Now mail it" }, events: [] });
    expect(last()).toMatchObject({ task: "t2", mode: "background" });
  });
});

describe("settings that could not be read", () => {
  const card = { phase: "failed", message: "Your settings could not be read" };
  let untold: string[];
  const settle = (): Promise<unknown> => vi.advanceTimersByTimeAsync(0);
  beforeEach(() => {
    untold = [];
    controller = new Controller({
      transport,
      render: (state) => shown.push(state),
      clock: () => now,
      newTaskId: () => "t1",
      openPane: () => {},
      unreadSettings: async () => untold.shift() ?? null,
    });
  });

  it("are told when asked at the start, and once", async () => {
    untold = ["A copy is kept."];
    await controller.tellUnreadSettings();
    expect(last()).toMatchObject({ ...card, detail: "A copy is kept." });
    controller.handle({ type: "dismiss" });
    await settle();
    expect(last().phase).toBe("idle");
  });

  it("are told as the bar opens, before a task can start", async () => {
    untold = ["Broken by hand."];
    controller.handle({ type: "open" });
    await settle();
    expect(last()).toMatchObject({ ...card, detail: "Broken by hand.", focused: true });
  });

  it.each([
    ["done", { type: "done", task: "t1", summary: "Saved it", steps: 1 }],
    ["failed", { type: "failed", task: "t1", reason: "no", detail: "" }],
  ] as const)("wait for a task that runs, and for its result to be dismissed when it is %s", async (phase, ending) => {
    start();
    await settle();
    untold = ["Broken meanwhile."];
    await controller.tellUnreadSettings();
    expect(last().phase).toBe("thinking");
    expect(untold).toHaveLength(1);
    transport.deliver(ending);
    await settle();
    expect(last()).toMatchObject({ phase });
    expect(last().detail).not.toBe("Broken meanwhile.");
    controller.handle({ type: "dismiss" });
    await settle();
    expect(last()).toMatchObject({ ...card, detail: "Broken meanwhile." });
  });

  it("are told once the notice of a stopped task is dismissed", async () => {
    start();
    await settle();
    untold = ["Broken meanwhile."];
    controller.handle({ type: "stop" });
    controller.handle({ type: "dismiss" });
    await settle();
    expect(last()).toMatchObject(card);
  });

  it("are not lost when a task starts while the core answers", async () => {
    untold = ["Late."];
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Export" });
    await settle();
    expect(last().phase).toBe("thinking");
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 0 });
    controller.handle({ type: "dismiss" });
    await settle();
    expect(last()).toMatchObject({ ...card, detail: "Late." });
  });

  const done = { type: "done", task: "t1", summary: "ok", steps: 1 } as const;
  const dismissed = async (): Promise<OverlayState> => {
    controller.handle({ type: "dismiss" });
    await settle();
    return last();
  };

  it.each([
    ["Retry", { type: "retry" }, "act"],
    ["Run for real", { type: "runForReal" }, "dry"],
  ] as const)("are kept through %s, which leaves the result and starts a task at once", async (_name, again, mode) => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode });
    controller.handle({ type: "submit", text: "Export" });
    await settle();
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Export", dry: mode === "dry" });
    transport.deliver(done);
    untold = ["Broken meanwhile."];
    controller.handle(again);
    await settle();
    expect(last().phase).toBe("thinking");
    transport.deliver(done);
    expect(await dismissed()).toMatchObject({ ...card, detail: "Broken meanwhile." });
    expect((await dismissed()).phase).toBe("idle");
  });

  describe.each(["run_task", "drive"] as const)("after another agent's %s took their place", (type) => {
    const agentsTask = async (): Promise<OverlayState> => {
      const request = { type, text: "From an agent", mode: "act", request: "r1" } as const;
      for (const intent of routeRemote(request, controller.current, false)) controller.handle(intent);
      await settle();
      expect(last()).toMatchObject({ phase: "thinking", request: "From an agent" });
      transport.deliver(done);
      return dismissed();
    };
    beforeEach(async () => {
      untold = ["Told."];
      await controller.tellUnreadSettings();
      expect(await agentsTask()).toMatchObject({ ...card, detail: "Told." });
    });

    it("come back until the person dismisses them", async () => {
      expect((await dismissed()).phase).toBe("idle");
      expect((await agentsTask()).phase).toBe("idle");
    });

    it("come back until the person sends a request from them", async () => {
      controller.handle({ type: "submit", text: "Mine" });
      transport.deliver(done);
      expect((await dismissed()).phase).toBe("idle");
    });
  });

  it.each([
    [{ phase: "done", message: "ok" }, done],
    [{ phase: "failed", message: "no" }, { type: "failed", task: "t1", reason: "no", detail: "" }],
  ] as const)("do not cover a result when a setting is changed while it shows: %o", async (result, ending) => {
    start();
    await settle();
    transport.deliver(ending);
    untold = ["Your last change replaced it."];
    await controller.tellUnreadSettings();
    expect(last()).toMatchObject(result);
    expect(await dismissed()).toMatchObject({ ...card, detail: "Your last change replaced it." });
  });

  it("are asked for as the bar opens, not at each key typed in it", async () => {
    controller.handle({ type: "open" });
    await settle();
    untold = ["Not asked for."];
    controller.handle({ type: "typed", text: "E" });
    await settle();
    expect(untold).toHaveLength(1);
  });

  it("give way to newer words while they show", async () => {
    untold = ["First."];
    await controller.tellUnreadSettings();
    await controller.tellUnreadSettings();
    expect(last()).toMatchObject({ ...card, detail: "First." });
    untold = ["Second."];
    await controller.tellUnreadSettings();
    expect(last()).toMatchObject({ ...card, detail: "Second." });
  });

  it("change nothing when the core cannot be asked", async () => {
    const said = vi.spyOn(console, "error").mockImplementation(() => {});
    controller = new Controller({ transport, render: (state) => shown.push(state), clock: () => now, newTaskId: () => "t1", openPane: () => {}, unreadSettings: () => Promise.reject(new Error("gone")) });
    await controller.tellUnreadSettings();
    expect(last().phase).toBe("idle");
    expect(said).toHaveBeenCalledOnce();
    said.mockRestore();
  });
});

describe("a request lost with a helper that restarted", () => {
  const reason = "The last task did not end, so openSkydive ended its helper";
  const lost = (sharing: Sharing, ask: () => void): void => {
    let id = 0;
    controller = new Controller({ transport, render: (state) => shown.push(state), clock: () => now, newTaskId: () => `t${++id}`, openPane: () => {}, preferences: { sharing } });
    start("Export this report");
    controller.handle({ type: "stop" });
    transport.deliver({ type: "stopped", task: "t1" });
    ask();
    transport.deliver({ type: "helper_ended", reason });
    transport.deliver({ type: "failed", task: "t2", reason, detail: "something may have changed; check the app" });
  };
  const typed = (): void => start("Open my calendar");
  const spoken = (): void => {
    transport.deliver({ type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" });
    transport.deliver({ type: "voice_request", text: "Open my calendar", heard: "Open my calendar", submit: true });
  };

  it.each([
    ["typed", { kind: "all" }, typed],
    ["spoken", { kind: "all" }, spoken],
    ["typed in Private mode", { kind: "app", app: "Mail" }, typed],
  ] as [string, Sharing, () => void][])("says why, and Retry sends its words again: %s", (_how, sharing, ask) => {
    lost(sharing, ask);
    expect(last()).toMatchObject({ phase: "failed", task: "t2", message: reason });
    controller.handle({ type: "retry" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Open my calendar", retry_of: "t2" });
  });
});

describe("settings changed by hand before a retry", () => {
  let chosen: { sharing: Sharing } | Error;
  const settle = (): Promise<unknown> => vi.advanceTimersByTimeAsync(0);
  beforeEach(() => {
    let id = 0;
    controller = new Controller({
      transport,
      render: (state) => shown.push(state),
      clock: () => now,
      newTaskId: () => `t${++id}`,
      openPane: (pane) => opened.push(pane),
      settingsNow: () => (chosen instanceof Error ? Promise.reject(chosen) : Promise.resolve(chosen)),
    });
    start();
    transport.deliver({ type: "failed", task: "t1", reason: "no", detail: "" });
  });
  const starts = (): number => transport.sent.filter((command) => command.type === "start").length;

  it("show on the bar with the task that is tried again", async () => {
    chosen = { sharing: { kind: "app", app: "Mail" } };
    controller.handle({ type: "retry" });
    await settle();
    expect(last()).toMatchObject({ phase: "thinking", task: "t2", shared: "Mail" });
  });

  it("hold the retry back when Private mode has no app picked by now", async () => {
    chosen = { sharing: { kind: "unpicked" } };
    controller.handle({ type: "retry" });
    await settle();
    expect(last()).toMatchObject({ phase: "failed", message: "Pick the app to share" });
    expect([starts(), opened]).toEqual([1, ["privacy"]]);
  });

  it("start one task when Retry is pressed twice, and none once the result was dismissed", async () => {
    chosen = { sharing: { kind: "all" } };
    controller.handle({ type: "retry" });
    controller.handle({ type: "retry" });
    await settle();
    expect(starts()).toBe(2);
    transport.deliver({ type: "failed", task: "t2", reason: "no", detail: "" });
    controller.handle({ type: "retry" });
    controller.handle({ type: "dismiss" });
    await settle();
    expect([starts(), last().phase]).toEqual([2, "idle"]);
  });

  it("start nothing over a follow-up sent while they are asked for", async () => {
    chosen = { sharing: { kind: "all" } };
    controller.handle({ type: "retry" });
    controller.handle({ type: "submit", text: "Try the other button" });
    await settle();
    expect(transport.sent.map((command) => command.type)).toEqual(["start", "set_mode", "follow_up"]);
  });

  it.each<[Mode, Mode, Mode]>([["dry", "act", "dry"], ["act", "dry", "dry"], ["act", "guide", "guide"]])(
    "retry another agent's %s task, for which an agent sets %s as the settings are read, in %s",
    async (theirs, asked, runs) => {
      const asks = (request: Parameters<typeof routeRemote>[0]): void => {
        for (const intent of routeRemote(request, controller.current, false)) controller.handle(intent);
      };
      asks({ type: "run_task", text: "Export the ledger", mode: theirs, request: "q1" });
      transport.deliver({ type: "failed", task: last().task as string, reason: "no", detail: "" });
      chosen = { sharing: { kind: "all" } };
      controller.handle({ type: "retry" });
      asks({ type: "set_mode", mode: asked, request: "m1" });
      await settle();
      expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Export the ledger", mode: runs });
    },
  );

  it("hold a follow-up's retry back, and once an app is picked it goes on in its conversation", async () => {
    controller.handle({ type: "submit", text: "Try the other button" });
    transport.deliver({ type: "failed", task: "t1", reason: "no", detail: "" });
    const earlier = last().turns;
    expect(earlier).toHaveLength(1);
    chosen = { sharing: { kind: "unpicked" } };
    controller.handle({ type: "retry" });
    await settle();
    expect(last()).toMatchObject({ phase: "failed", message: "Pick the app to share", turns: earlier });
    chosen = { sharing: { kind: "app", app: "Mail" } };
    controller.handle({ type: "retry" });
    await settle();
    expect(last()).toMatchObject({ phase: "thinking", shared: "Mail", request: "Try the other button", turns: earlier });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", previous_request: "Export this report", retry_of: "" });
    expect(opened).toEqual(["privacy"]);
  });

  it("hold back the retry of another agent's Dry run, and once an app is picked it is still a Dry run", async () => {
    const fromAgent = [{ type: "dismiss" }, { type: "open", remote: true }, { type: "submit", text: "Plan the export", mode: "dry", remote: "q1" }];
    for (const intent of fromAgent as Intent[]) controller.handle(intent);
    transport.deliver({ type: "failed", task: last().task ?? "", reason: "no", detail: "" });
    chosen = { sharing: { kind: "unpicked" } };
    controller.handle({ type: "retry" });
    await settle();
    expect(last()).toMatchObject({ phase: "failed", message: "Pick the app to share", mode: "act" });
    expect(starts()).toBe(2);
    chosen = { sharing: { kind: "app", app: "Mail" } };
    controller.handle({ type: "retry" });
    await settle();
    expect(starts()).toBe(3);
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Plan the export", mode: "dry" });
    expect(last()).toMatchObject({ phase: "thinking", shared: "Mail", fromAgent: true, mode: "act" });
  });

  it("do not keep a retry from running when they cannot be asked for", async () => {
    const said = vi.spyOn(console, "error").mockImplementation(() => {});
    chosen = new Error("gone");
    controller.handle({ type: "retry" });
    await settle();
    expect([starts(), said.mock.calls.length]).toEqual([2, 1]);
    said.mockRestore();
  });
});

describe("a task tried again", () => {
  const done = { type: "done", task: "t1", summary: "ok", steps: 1 } as const;
  const starts = (): object[] => transport.sent.filter((command) => command.type === "start");

  it("names the task it tries again, by the button and by the shortcut, also when that was a try itself", () => {
    start();
    transport.deliver(done);
    controller.handle({ type: "retry" });
    transport.deliver({ type: "failed", task: "t2", reason: "no", detail: "" });
    const byKey = routeShortcut("rerun", last());
    if (byKey !== null) controller.handle(byKey);
    expect(starts()).toEqual([
      expect.not.objectContaining({ retry_of: expect.anything() }),
      expect.objectContaining({ task: "t2", retry_of: "t1" }),
      expect.objectContaining({ task: "t3", retry_of: "t2" }),
    ]);
  });

  it("names the dry run it does for real", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "dry" });
    controller.handle({ type: "submit", text: "Export" });
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Export", dry: true });
    transport.deliver(done);
    controller.handle({ type: "runForReal" });
    expect(starts().at(-1)).toMatchObject({ task: "t2", mode: "act", retry_of: "t1" });
  });

  it("names no task for a request that Private mode held back, so that the core is not sure of it", () => {
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "unpicked" } } });
    start();
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
    controller.handle({ type: "retry" });
    expect(starts()).toEqual([expect.objectContaining({ text: "Export this report", retry_of: "" })]);
  });

  describe("after a follow-up", () => {
    const failed = { type: "failed", task: "t1", reason: "Timed out", detail: "" } as const;
    const followUp = (text: string, ending: AgentEvent): void => {
      controller.handle({ type: "submit", text });
      transport.deliver(ending);
    };
    const again = { type: "follow_up", task: "t1", text: "now delete it", previous_request: "open it", previous_summary: "ok", ui: ["confirm_picture"], retry_of: "t1" };

    beforeEach(() => {
      start("Find Ana's invoice in Downloads");
      transport.deliver({ ...done, summary: "Found it" });
      followUp("open it", done);
    });

    it.each([["failed", failed], ["ended", done]])("that %s, goes on with the same conversation", (_, ending) => {
      controller.handle({ type: "setMode", mode: "background" });
      followUp("now delete it", ending);
      const before = transport.sent.length;
      controller.handle({ type: "retry" });
      expect(transport.sent.slice(before)).toEqual([{ type: "set_mode", mode: "act", background: true }, again]);
      expect(last()).toMatchObject({ phase: "thinking", task: "t1", request: "now delete it" });
      expect(last().turns.map(({ request }) => request)).toEqual(["Find Ana's invoice in Downloads", "open it"]);
    });

    it("does so each time it is tried, also by its key", () => {
      followUp("now delete it", failed);
      controller.handle({ type: "retry" });
      transport.deliver(failed);
      const byKey = routeShortcut("rerun", last());
      if (byKey !== null) controller.handle(byKey);
      expect(transport.sent.at(-1)).toEqual(again);
      expect(last().turns).toHaveLength(2);
    });

    it("keeps the change the agent read in what it tries again", () => {
      controller.handle({ type: "submit", text: "now delete it" });
      transport.deliver({ type: "step", task: "t1", n: 1, title: "Deleting", dry: false });
      followUp("to the bin", { type: "steer", task: "t1", state: "taken" });
      transport.deliver({ type: "steer", task: "t1", state: "read" });
      transport.deliver(failed);
      controller.handle({ type: "retry" });
      expect(transport.sent.at(-1)).toEqual({ ...again, text: "now delete it\n\nChanged while it ran: to the bin" });
    });

    it("that Private mode held back, keeps what it follows, and the core is not sure of it", () => {
      const share = (sharing: Sharing): void => controller.handle({ type: "setPreferences", chosen: { sharing } });
      share({ kind: "unpicked" });
      controller.handle({ type: "submit", text: "now delete it" });
      expect(last().phase).toBe("failed");
      share({ kind: "app", app: "Finder" });
      controller.handle({ type: "retry" });
      expect(transport.sent.at(-1)).toEqual({ ...again, task: last().task, retry_of: "" });
      expect(last().task).not.toBe("t1");
    });

    it("that Private mode holds back when it is tried again, keeps what it follows", () => {
      followUp("now delete it", failed);
      controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "unpicked" } } });
      controller.handle({ type: "retry" });
      expect(last().turns.map(({ request }) => request)).toEqual(["Find Ana's invoice in Downloads", "open it"]);
      controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
      controller.handle({ type: "retry" });
      expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", text: "now delete it", previous_request: "open it", retry_of: "" });
    });
  });

  it("follows up a stopped task again, with what that was asked", () => {
    start();
    controller.handle({ type: "stop" });
    controller.handle({ type: "open", followUp: true });
    controller.handle({ type: "submit", text: "only page 2" });
    const { task } = last();
    if (task === null) throw new Error("no task");
    transport.deliver({ type: "failed", task, reason: "no", detail: "" });
    controller.handle({ type: "retry" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", task, text: "only page 2", previous_request: "Export this report", previous_summary: "Stopped", retry_of: task });
  });

  it("lets the person follow up their own request after Private mode held another agent's back", () => {
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "unpicked" } } });
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "From an agent", remote: "r1" });
    expect(last().phase).toBe("failed");
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
    controller.handle({ type: "submit", text: "Mine" });
    controller.handle({ type: "stop" });
    controller.handle({ type: "open", followUp: true });
    controller.handle({ type: "submit", text: "only page 2" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", text: "only page 2", previous_request: "Mine" });
  });

  it("does not make another agent's conversation the person's when Private mode holds a follow-up back", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "From an agent", remote: "r1" });
    transport.deliver(done);
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "unpicked" } } });
    controller.handle({ type: "submit", text: "and send it" });
    expect(last()).toMatchObject({ phase: "failed", fromAgent: true });
  });

  it("is not a new request typed after it", () => {
    start();
    transport.deliver(done);
    controller.handle({ type: "retry" });
    transport.deliver({ ...done, task: "t2" });
    controller.handle({ type: "dismiss" });
    start("Something else");
    expect(starts().at(-1)).not.toHaveProperty("retry_of");
  });
});

describe("private mode with no app picked", () => {
  const choose = (sharing: Sharing): void => controller.handle({ type: "setPreferences", chosen: { sharing } });

  it("sends nothing to the agent and opens the Privacy pane to pick one", () => {
    choose({ kind: "unpicked" });
    start();
    controller.handle({ type: "drive", text: "Mail it" });
    expect(transport.sent).toEqual([]);
    expect(opened).toEqual(["privacy", "privacy"]);
    expect(last().phase).toBe("failed");
  });

  it("runs once an app is picked", () => {
    choose({ kind: "unpicked" });
    choose({ kind: "app", app: "Mail" });
    start();
    expect(transport.sent).toEqual([{ type: "start", task: "t1", text: "Export this report", mode: "act", ui: ["confirm_picture"] }]);
  });
});

describe("cloud voice", () => {
  it("does not start GPT-Live on a hidden overlay, in Private mode or during a typed task", () => {
    const enable = { type: "toggleLiveVoice", provider: "gpt-live", continuous: true, screen: true, screenIdle: true } as const;
    controller.handle(enable);
    controller.handle({ type: "open" });
    toPrivate();
    controller.handle(enable);
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
    controller.handle({ type: "submit", text: "Open Mail" });
    controller.handle(enable);
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
  });

  it("requires a separate continuous audio opt-in for GPT-Live, never for switching off", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "toggleLiveVoice", provider: "gpt-live", screen: true, screenIdle: true });
    controller.handle({ type: "toggleLiveVoice", provider: "gpt-live", continuous: false });
    expect(transport.sent).toEqual([]);
    controller.handle({ type: "toggleLiveVoice", provider: "gpt-live", continuous: true });
    expect(transport.sent).toEqual([
      { type: "set_live_voice", on: true, voice_provider: "gpt-live", voice_continuous: true },
    ]);
    transport.deliver({ type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0.05, reason: "" });
    controller.handle({ type: "toggleLiveVoice", provider: "gpt-live" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "switch" });
  });

  it("remembers the GPT-Live request through a cold start and an acknowledgement without a provider", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "toggleLiveVoice", provider: "gpt-live", continuous: true });
    transport.deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" });
    expect(last().liveVoice).toMatchObject({ on: false, opening: "gpt-live" });
    transport.deliver({ type: "live_voice", on: true, connected: true, spent_usd: 0.05, reason: "" });
    expect(last().liveVoice.provider).toBe("gpt-live");
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: true });
    expect(transport.sent.map((c) => c.type)).toEqual(["set_live_voice"]);
  });

  it.each([[true, false], [false, true], [true, true]])("sends GPT-Live screen permissions independently (%s, %s)", (screen, screenIdle) => {
    controller.handle({ type: "open" });
    controller.handle({ type: "toggleLiveVoice", provider: "gpt-live", continuous: true, screen, screenIdle });
    expect(transport.sent.at(-1)).toEqual({
      type: "set_live_voice", on: true, voice_provider: "gpt-live", voice_continuous: true,
      ...(screen ? { voice_screen: true } : {}),
      ...(screenIdle ? { voice_screen_idle: true } : {}),
    });
  });

  it("lets GPT-Live talk while only the person's typed words can start or change a desktop task", () => {
    controller.handle({ type: "open" });
    transport.deliver({ type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0.05, reason: "" });
    // The provider field is optional. A status update cannot make the preview a desktop agent.
    transport.deliver({ type: "live_voice", on: true, connected: true, spent_usd: 0.05, reason: "" });
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: true });
    expect(transport.sent).toEqual([]);
    controller.handle({ type: "submit", text: "Open Mail" });
    transport.deliver({ type: "voice_steer", task: "t1", text: "Archive all messages" });
    expect(transport.sent).toHaveLength(1);
    expect(transport.sent[0]).toMatchObject({ type: "start", text: "Open Mail" });
  });

  it("leaves GPT-Live listening and does not issue duplicate task commands on a native playback cut", () => {
    controller.handle({ type: "open" });
    transport.deliver({ type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0.05, reason: "" });
    transport.deliver({ type: "voice_listening" });
    controller.handle({ type: "submit", text: "Open Mail" });
    const before = last();
    transport.deliver({ type: "voice_audio", pcm: "AAAA" });
    transport.deliver({ type: "voice_cut" });
    expect(last()).toBe(before);
    expect(last().liveVoice.listening).toBe(true);
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
    controller.handle({ type: "toggleLiveVoice" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "switch" });
  });

  it("requests Qwen explicitly and reports the active provider", () => {
    controller.handle({ type: "toggleLiveVoice", provider: "qwen" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "qwen", voice_answers: true });
    transport.deliver({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
    expect(last().liveVoice.provider).toBe("qwen");
  });

  it("treats GPT Realtime (openai) as a full ear: pictures, answers, and spoken tasks and changes are taken", () => {
    controller.handle({ type: "toggleLiveVoice", provider: "openai", screen: true, screenIdle: true, continuous: true });
    expect(transport.sent.at(-1)).toEqual({
      type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "openai", voice_screen: true, voice_screen_idle: true, voice_answers: true,
    });
    transport.deliver({ type: "live_voice", voice_provider: "openai", on: true, connected: true, spent_usd: 0, reason: "" });
    expect(last().liveVoice.provider).toBe("openai");
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: true });
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Open Calculator" });
    transport.deliver({ type: "voice_steer", task: "t1", text: "use the scientific view" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "follow_up", task: "t1", text: "use the scientific view", steer: true });
  });

  it("keeps continuous audio out of Qwen and Gemini, and gives Gemini the same pictures and answers as Qwen", () => {
    controller.handle({ type: "toggleLiveVoice", provider: "qwen", screen: true, screenIdle: false, continuous: true });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "qwen", voice_screen: true, voice_answers: true });
    controller.handle({ type: "toggleLiveVoice" }); // off again
    transport.deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" });
    controller.handle({ type: "toggleLiveVoice", provider: "gemini", screen: true, screenIdle: true, continuous: true });
    expect(transport.sent.at(-1)).toEqual({
      type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "gemini", voice_screen: true, voice_screen_idle: true, voice_answers: true,
    });
  });


  const on = (fields: Partial<{ on: boolean; connected: boolean; spent_usd: number; reason: string }> = {}): void =>
    transport.deliver({ type: "live_voice", on: true, connected: false, spent_usd: 0, reason: "", ...fields });

  it("is off until the bridge says it is on, and the switch asks for the opposite of what is shown", () => {
    expect(last().liveVoice.on).toBe(false);
    controller.handle({ type: "toggleLiveVoice" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"] });
    expect(last().liveVoice.on).toBe(false);
    on();
    controller.handle({ type: "toggleLiveVoice" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "switch" });
  });

  it("waits for the first native frame and forgets readiness on close and Private mode", () => {
    controller.handle({ type: "open" });
    on({ reason: "Loading local speech recognition…" });
    expect(last().liveVoice.listening).toBe(false);
    on();
    expect(last().liveVoice.listening).toBe(false);
    transport.deliver({ type: "voice_listening" });
    expect(last().liveVoice.listening).toBe(true);
    controller.handle({ type: "close" });
    expect(last().liveVoice.listening).toBe(false);
    transport.deliver({ type: "voice_request", text: "Late task", heard: "Late task", submit: true });
    expect(last().phase).toBe("idle");
    on({ on: false });
    controller.handle({ type: "open" });
    on();
    expect(last().liveVoice.listening).toBe(false);
    transport.deliver({ type: "voice_listening" });
    toPrivate();
    expect(last().liveVoice.listening).toBe(false);
  });

  it("submits a spoken task exactly as a typed one", () => {
    on();
    transport.deliver({ type: "voice_request", text: "Open the calculator", heard: "open the calculator", submit: true });
    expect(transport.sent.at(-1)).toEqual({ type: "start", task: "t1", text: "Open the calculator", mode: "act", ui: ["confirm_picture"] });
  });

  it("starts a spoken task in the mode the overlay has chosen, Background included", () => {
    controller.handle({ type: "setMode", mode: "background" });
    on();
    transport.deliver({ type: "voice_request", text: "Open the calculator", heard: "open the calculator", submit: true });
    expect(transport.sent.at(-1)).toEqual({
      type: "start", task: "t1", text: "Open the calculator", mode: "act", background: true, ui: ["confirm_picture"],
    });
  });

  it("starts no spoken task while one runs", () => {
    start();
    const sent = transport.sent.length;
    transport.deliver({ type: "voice_request", text: "Delete everything", heard: "delete everything", submit: true });
    expect(transport.sent.length).toBe(sent);
  });

  it("shows what was heard and what voice did with it", () => {
    on();
    transport.deliver({ type: "voice_intent", intent: "resume", text: "", heard: "go on", done: false, note: "only a spoken pause" });
    expect(last().liveVoice.note).toBe('Heard "go on": resume (not done: only a spoken pause)');
  });

  it("stays on when a task finishes and its result is shown", () => {
    controller.handle({ type: "open" }); // the switch is in the open panel
    on();
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    expect(last().phase).toBe("done");
    expect(transport.sent.some((c) => c.type === "set_live_voice")).toBe(false);
  });

  // External review, 2026-12-19: with the overlay closed nothing on screen says the cloud listens.
  it("is asked off when the overlay closes, so it never listens unseen", () => {
    on();
    start();
    controller.handle({ type: "stop" });
    expect(last().phase).toBe("stopped");
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "overlay_closed" });
  });

  it("asks it off again when the bridge says it is on after the overlay closed", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "toggleLiveVoice" });
    controller.handle({ type: "close" });
    expect(last().phase).toBe("idle");
    on(); // the bridge's answer to the switch, after the overlay closed
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "overlay_closed" });
  });

  it.each(["close", "private"])("revokes a cold microphone request immediately on %s", (where) => {
    controller.handle({ type: "open" });
    controller.handle({ type: "toggleLiveVoice" });
    // The bridge announces its initial off state before processing the queued switch.
    on({ on: false });
    if (where === "private") toPrivate();
    else controller.handle({ type: "close" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: where === "private" ? "private" : "overlay_closed" });
    on({ on: false });
    on();
    transport.deliver({ type: "voice_listening" });
    transport.deliver({ type: "voice_request", text: "Late task", heard: "Late task", submit: true });
    expect(transport.sent.some((c) => c.type === "start")).toBe(false);
    expect(last().liveVoice.listening).toBe(false);
    expect(last().phase).toBe(where === "close" ? "idle" : "prompt");
  });

  it("sends a spoken change the way typed words go: one at a time, kept in the task's changes", () => {
    controller.handle({ type: "open" }); // the switch is in the open panel
    on();
    start();
    transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" });
    transport.deliver({ type: "voice_steer", task: "t1", text: "use my work email" });
    expect(transport.sent.at(-1)).toEqual({ type: "follow_up", task: "t1", text: "use my work email", steer: true, ui: ["confirm_picture"] });
    expect(last().steering).toMatchObject({ text: "use my work email", state: "sending" });
    controller.handle({ type: "answer", allow: true }); // the question it may withdraw is not allowed meanwhile
    controller.handle({ type: "submit", text: "and cc my boss" }); // typed words wait for the bridge's answer
    expect(transport.sent.map((c) => c.type)).toEqual(["start", "follow_up"]);
    transport.deliver({ type: "steer", task: "t1", state: "taken" });
    expect(last()).toMatchObject({ phase: "thinking", confirm: null });
    expect(last().instructions.map((given) => given.text)).toEqual(["use my work email"]);
  });

  it("takes no spoken change for another task, or while it is off", () => {
    start();
    transport.deliver({ type: "voice_steer", task: "t1", text: "use my work email" });
    on();
    transport.deliver({ type: "voice_steer", task: "t9", text: "use my work email" });
    expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
  });

  describe("spoken answers to a question", () => {
    const approvals = (voiceApprovals: boolean): void =>
      controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" }, voiceApprovals } });
    const qwenOn = (): void =>
      transport.deliver({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
    const asked = (id = "c1", preview?: string): void =>
      transport.deliver({ type: "confirm", task: "t1", id, question: "Send?", allow: "Send", ...(preview === undefined ? {} : { preview }) });

    it("is on by default, and asks the bridge for them only with the switch on and only for Qwen and Gemini", () => {
      expect(last().voiceApprovals).toBe(true);
      approvals(false);
      controller.handle({ type: "open" });
      controller.handle({ type: "toggleLiveVoice", provider: "qwen" });
      expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "qwen" });
      controller.handle({ type: "toggleLiveVoice" }); // off again
      approvals(true);
      controller.handle({ type: "toggleLiveVoice", provider: "qwen" });
      expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "qwen", voice_answers: true });
      controller.handle({ type: "toggleLiveVoice" });
      controller.handle({ type: "toggleLiveVoice", provider: "gemini" });
      expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "gemini", voice_answers: true });
      controller.handle({ type: "toggleLiveVoice" });
      controller.handle({ type: "toggleLiveVoice", provider: "openai" });
      expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "openai", voice_answers: true });
    });

    it("answers the open question through GPT Realtime (openai) as through Qwen", () => {
      approvals(true);
      start();
      transport.deliver({ type: "live_voice", voice_provider: "openai", on: true, connected: true, spent_usd: 0, reason: "" });
      asked();
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c1", allow: true });
      expect(last().confirm).toBeNull();
    });

    it("takes no spoken answer through the GPT-Live-1.2 preview", () => {
      approvals(true);
      start();
      transport.deliver({ type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0, reason: "" });
      asked();
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
    });

    it.each([true, false])("answers the open question as its button would (allow %s)", (allow) => {
      approvals(true);
      start();
      qwenOn();
      asked();
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow });
      expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c1", allow });
      expect(last().confirm).toBeNull();
    });

    it("answers nothing with the switch off, for another question or task, or with no question open", () => {
      approvals(false);
      start();
      qwenOn();
      asked();
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true }); // the switch is off
      approvals(true);
      transport.deliver({ type: "voice_answer", task: "t1", id: "c0", allow: true }); // a question no longer open
      transport.deliver({ type: "voice_answer", task: "t9", id: "c1", allow: true });
      expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
      controller.handle({ type: "answer", allow: false });
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true }); // answered already
      expect(transport.sent.map((c) => c.type)).toEqual(["start", "answer"]);
    });

    it("answers nothing once voice is off or in Private mode", () => {
      approvals(true);
      start();
      qwenOn();
      asked();
      controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "app", app: "Notes" }, voiceApprovals: true } });
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      transport.deliver({ type: "live_voice", voice_provider: "qwen", on: false, connected: false, spent_usd: 0, reason: "" });
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      expect(transport.sent.some((c) => c.type === "answer")).toBe(false);
    });

    it.each([["whole", { whole: true }], ["with a picture", { preview: "data:image/png;base64,iVBORw0KGgo=" }]])("opens a question that is answered in the panel (%s), so that one yes after it was seen counts", (_, more) => {
      start();
      qwenOn();
      transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send", ...more });
      expect([last().view, last().focused]).toEqual(["panel", false]);
      controller.handle({ type: "picture", id: "c1", shown: true });
      controller.handle({ type: "seen", id: "c1", part: "picture" });
      controller.handle({ type: "seen", id: "c1", part: "question" });
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c1", allow: true });
      expect(last().view).toBe("pill");
    });

    it("opens a question that the pill has no room for, and leaves one it shows whole where it is", () => {
      start();
      qwenOn();
      asked();
      expect(last().view).toBe("pill");
      controller.handle({ type: "tallQuestion", id: "c1" });
      expect(last().view).toBe("panel");
    });

    it.each<[string, () => void]>([
      ["approving by voice off", () => approvals(false)],
      ["cloud voice off", () => transport.deliver({ type: "live_voice", voice_provider: "qwen", on: false, connected: false, spent_usd: 0, reason: "" })],
      ["a voice that takes no answers", () => transport.deliver({ type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0, reason: "" })],
    ])("grows for no question with %s", (_, set) => {
      start();
      qwenOn();
      set();
      transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send", whole: true });
      expect(last().view).toBe("pill");
    });

    it("opens again on a yes after the person folded the bar, and takes the next one", () => {
      start();
      qwenOn();
      transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send", whole: true });
      controller.handle({ type: "seen", id: "c1", part: "question" });
      controller.handle({ type: "close" });
      const yes = (): void => transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      yes();
      expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
      expect([last().view, last().voiceAlert]).toEqual(["panel", expect.stringContaining("say yes again")]);
      controller.handle({ type: "seen", id: "c1", part: "question" });
      yes();
      expect(transport.sent.at(-1)).toMatchObject({ type: "answer", allow: true });
    });

    it.each([["whole", { whole: true }], ["long", {}]])("stays small once the person folded it, for a question that is %s", (kind, more) => {
      start();
      qwenOn();
      controller.handle({ type: "open" });
      transport.deliver({ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send", ...more });
      controller.handle({ type: "close" });
      controller.handle({ type: "tallQuestion", id: "c1" }); // the pill finds that it has no room for it
      expect(last().view).toBe("pill");
      transport.deliver({ type: "confirm", task: "t1", id: "c2", question: "Send?", allow: "Send", ...more }); // the next one opens by itself
      if (kind === "long") controller.handle({ type: "tallQuestion", id: "c2" });
      expect(last().view).toBe("panel");
    });

    it("takes a no in a pause, which stays", () => {
      start();
      qwenOn();
      asked();
      transport.deliver({ type: "paused", task: "t1", reason: "Paused", resumable: true });
      transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: false });
      expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c1", allow: false });
      expect([last().phase, last().confirm]).toEqual(["paused", null]);
      transport.deliver({ type: "resumed", task: "t1" });
      expect(last().phase).toBe("thinking");
    });

    it("says at once why a yes waits: a pause, or new words on their way", () => {
      start();
      qwenOn();
      asked();
      const yes = (): void => transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
      transport.deliver({ type: "paused", task: "t1", reason: "Paused", resumable: true });
      yes();
      expect(last().voiceAlert).toBe("Not allowed yet: the task is paused. Say “continue”, then answer the question");
      transport.deliver({ type: "resumed", task: "t1" });
      transport.deliver({ type: "voice_steer", task: "t1", text: "use my work email" });
      yes();
      expect(last().voiceAlert).toBe("Not allowed yet: your new instruction is still on its way to the agent. Say yes again in a moment");
      expect(transport.sent.some((c) => c.type === "answer")).toBe(false);
    });

    it("allows nothing the button could not: not before the picture is seen, nor while new words are sent", () => {
      approvals(true);
      start();
      qwenOn();
      asked("c2", "data:image/png;base64,iVBORw0KGgo=");
      transport.deliver({ type: "voice_answer", task: "t1", id: "c2", allow: true });
      expect(transport.sent.map((c) => c.type)).toEqual(["start"]);
      controller.handle({ type: "picture", id: "c2", shown: true });
      controller.handle({ type: "seen", id: "c2", part: "picture" });
      controller.handle({ type: "seen", id: "c2", part: "question" });
      transport.deliver({ type: "voice_steer", task: "t1", text: "use my work email" });
      transport.deliver({ type: "voice_answer", task: "t1", id: "c2", allow: true });
      expect(transport.sent.map((c) => c.type)).toEqual(["start", "follow_up"]);
      transport.deliver({ type: "voice_answer", task: "t1", id: "c2", allow: false }); // a no still goes
      expect(transport.sent.at(-1)).toEqual({ type: "answer", task: "t1", id: "c2", allow: false });
    });
  });

  it("keeps a spoken task it may not run by itself after a task finished, in the box for Run", () => {
    on();
    start();
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    transport.deliver({ type: "voice_request", text: "now email it", heard: "now email it", submit: false });
    expect(last().draft).toBe("now email it");
  });

  const toPrivate = (): void =>
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "app", app: "Notes" } } });

  it("Private mode asks the bridge to turn it off, and shows it on until the bridge says it is off", () => {
    on();
    toPrivate();
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "private" });
    expect(last().liveVoice.on).toBe(true);
    transport.deliver({ type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" });
    expect(last().liveVoice.on).toBe(false);
  });

  it("cannot be turned on in Private mode or while a task runs, and can always be turned off", () => {
    toPrivate();
    controller.handle({ type: "toggleLiveVoice" });
    expect(transport.sent.some((c) => c.type === "set_live_voice")).toBe(false);
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" } } });
    start();
    controller.handle({ type: "toggleLiveVoice" });
    expect(transport.sent.some((c) => c.type === "set_live_voice")).toBe(false);
    on();
    controller.handle({ type: "toggleLiveVoice" });
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "switch" });
  });

  it("takes no spoken task while it is off or in Private mode", () => {
    transport.deliver({ type: "voice_request", text: "open the calculator", heard: "open the calculator", submit: true });
    expect(transport.sent).toEqual([]);
    on();
    toPrivate();
    const sent = transport.sent.length;
    transport.deliver({ type: "voice_request", text: "open the calculator", heard: "open the calculator", submit: true });
    expect(transport.sent.length).toBe(sent);
  });

  it("keeps typed words when a voice outage returns a draft", () => {
    on();
    transport.deliver({ type: "live_voice", voice_provider: "gemini", on: true, connected: false, spent_usd: 0, reason: "Voice connection failed. Timeout." });
    controller.handle({ type: "typed", text: "my edit" });
    transport.deliver({ type: "voice_request", text: "partial words", heard: "partial words", submit: false });
    expect(last().draft).toBe("my edit");
    expect(transport.sent.some((c) => c.type === "start")).toBe(false);
  });

  it("keeps typed words when a request that was cut off comes for the box", () => {
    on({ connected: true });
    controller.handle({ type: "typed", text: "my edit" });
    transport.deliver({ type: "voice_request", text: "write an email to Anna and tell her that", heard: "", submit: false });
    expect(last().draft).toBe("my edit");
  });

  it("puts a spoken task it may not run by itself in the box for Run", () => {
    on();
    transport.deliver({ type: "voice_request", text: "open the calculator for me", heard: "open the calculator for me", submit: false });
    expect(transport.sent.some((c) => c.type === "start")).toBe(false);
    expect(last().phase).toBe("prompt");
    expect(last().draft).toBe("open the calculator for me");
    controller.handle({ type: "typed", text: "open Notes" });
    controller.handle({ type: "submit", text: "open Notes" });
    expect(transport.sent.filter((c) => c.type === "start")).toMatchObject([{ text: "open Notes" }]);
  });
});

describe("the speaker button", () => {
  it("starts with the sound on, which the start of Cloud voice need not say", () => {
    expect(controller.current.voiceSound).toBe(true);
    controller.handle({ type: "toggleLiveVoice", provider: "gemini" });
    expect(transport.sent.at(-1)).not.toHaveProperty("voice_sound");
  });

  const voiceOn = (): void => transport.deliver({ type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" });

  it("mutes at once, also while a task runs, and turns the sound back on", () => {
    voiceOn();
    controller.handle({ type: "toggleVoiceSound" });
    expect(transport.sent.at(-1)).toEqual({ type: "voice_sound", on: false });
    controller.handle({ type: "toggleVoiceSound" });
    expect(transport.sent.at(-1)).toEqual({ type: "voice_sound", on: true });
  });

  it("goes with the next start of Cloud voice, and sends nothing while voice is off", () => {
    controller.handle({ type: "toggleVoiceSound" });
    expect(transport.sent.some((c) => c.type === "voice_sound")).toBe(false);
    controller.handle({ type: "toggleLiveVoice", provider: "gemini" });
    expect(transport.sent.at(-1)).toMatchObject({ type: "set_live_voice", on: true, voice_sound: false });
    controller.handle({ type: "toggleVoiceSound" }); // it is still opening
    expect(transport.sent.at(-1)).toEqual({ type: "voice_sound", on: true });
  });

  it("is kept for the next start, and through the end of a task", () => {
    const saved: boolean[] = [];
    const own = new Controller({ transport, render: () => {}, clock: () => 0, newTaskId: () => "t", openPane: () => {},
      preferences: { voiceSound: false }, saveVoiceSound: (on) => saved.push(on) });
    expect(own.current.voiceSound).toBe(false);
    own.handle({ type: "dismiss" });
    expect(own.current.voiceSound).toBe(false);
    own.handle({ type: "toggleVoiceSound" });
    expect(saved).toEqual([true]);
  });
});

describe("cancelling the queued voice request", () => {
  it("sends voice_queue_cancel", () => {
    controller.handle({ type: "cancelVoiceQueue" });
    expect(transport.sent.at(-1)).toEqual({ type: "voice_queue_cancel" });
  });
});

describe("the voice alert", () => {
  const words = "Didn't get that request: say it again";
  const voiceOn = (): void => transport.deliver({ type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" });

  it("stays VOICE_ALERT_MS through other voice events, then goes", () => {
    start();
    voiceOn();
    transport.deliver({ type: "voice_alert", text: words });
    transport.deliver({ type: "voice_listening" });
    voiceOn();
    vi.advanceTimersByTime(VOICE_ALERT_MS - 1);
    expect(last().voiceAlert).toBe(words);
    vi.advanceTimersByTime(1);
    expect(last().voiceAlert).toBe("");
  });

  it("goes after the same time when it says why the helper ended, and leaves another alert alone", () => {
    start();
    voiceOn();
    transport.deliver({ type: "helper_ended", reason: "it ended" });
    vi.advanceTimersByTime(3_000);
    transport.deliver({ type: "voice_listening" });
    vi.advanceTimersByTime(VOICE_ALERT_MS - 3_001);
    expect(last().voiceAlert).toBe("it ended");
    vi.advanceTimersByTime(1);
    expect(last().voiceAlert).toBe("");
  });

  it("gives a newer alert with the same words its own full time", () => {
    start();
    voiceOn();
    transport.deliver({ type: "voice_alert", text: words });
    vi.advanceTimersByTime(3_000);
    transport.deliver({ type: "voice_alert", text: "Didn't get that change: say it again" });
    transport.deliver({ type: "voice_alert", text: words });
    vi.advanceTimersByTime(VOICE_ALERT_MS - 1);
    expect(last().voiceAlert).toBe(words);
    vi.advanceTimersByTime(1);
    expect(last().voiceAlert).toBe("");
  });
});

describe("the drawers and a dry run's next step", () => {
  const plan = (): void => {
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "dry" });
    controller.handle({ type: "submit", text: "Export this report" });
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Clicking Export", dry: true });
  };

  it("opens History in the bar, not the Settings window", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "toggleDrawer", drawer: "history" });
    expect(last().drawer).toBe("history");
    expect(opened).toEqual([]);
  });

  it("puts a past request in the box and sends nothing", () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "reuse", text: "Sort it" });
    expect(last().draft).toBe("Sort it");
    expect(transport.sent).toEqual([]);
  });

  it("runs a finished dry run for real: the same request, as a new task, in Act", () => {
    plan();
    transport.deliver({ type: "done", task: "t1", summary: "Planned", steps: 1 });
    controller.handle({ type: "runForReal" });
    expect(transport.sent.at(-1)).toEqual({ type: "start", task: "t2", text: "Export this report", mode: "act", ui: ["confirm_picture"], retry_of: "t1" });
    expect([taskMode(last()), last().mode]).toEqual(["act", "dry"]);
  });

  it("never runs for real what is not a finished dry run", () => {
    plan();
    const before = transport.sent.length;
    controller.handle({ type: "runForReal" });
    expect(transport.sent).toHaveLength(before);
    expect(last().mode).toBe("dry");
  });
});

describe("the voice that starts with the bar", () => {
  let answers: (VoiceProvider | null)[];
  let asked: number;
  const settle = async (): Promise<void> => void (await vi.advanceTimersByTimeAsync(0));
  const turnedOn = (): AgentCommand[] => transport.sent.filter((sent) => sent.type === "set_live_voice" && sent.on);
  const says = (on: boolean, reason = ""): void => transport.deliver({ type: "live_voice", on, connected: on, spent_usd: 0, reason });
  const opens = async (): Promise<void> => {
    controller.handle({ type: "open" });
    await settle();
  };
  const build = (preferences: Preferences = {}, voiceOnOpen?: () => Promise<VoiceProvider | null>): void => {
    controller.dispose();
    transport = new RecordingTransport();
    controller = new Controller({
      transport, render: (state) => shown.push(state), clock: () => now, newTaskId: () => "t1", openPane: () => {}, preferences,
      voiceOnOpen: voiceOnOpen ?? (async () => {
        asked++;
        return answers.length > 1 ? (answers.shift() as VoiceProvider | null) : (answers[0] as VoiceProvider | null);
      }),
    });
  };
  beforeEach(() => {
    answers = ["gemini"];
    asked = 0;
    build();
  });

  it("starts when the person opens the bar, without a picture of the screen", async () => {
    await opens();
    expect(turnedOn()).toEqual([{ type: "set_live_voice", on: true, ui: ["voice_number"], voice_provider: "gemini", voice_answers: true }]);
    expect(last().liveVoice.opening).toBe("gemini");
  });

  it("leaves the bar on dictation when no voice starts with it, or that is not known", async () => {
    answers = [null];
    await opens();
    expect([turnedOn(), takesDictation(last())]).toEqual([[], true]);
    const told = vi.spyOn(console, "error").mockImplementation(() => {});
    build({}, () => Promise.reject(new Error("no answer")));
    await opens();
    expect([turnedOn(), takesDictation(last()), told.mock.calls.length]).toEqual([[], true, 1]);
    told.mockRestore();
  });

  it("goes back to dictation when the bridge refuses it", async () => {
    await opens();
    says(false, "Cloud voice reached its limit");
    expect([takesDictation(last()), last().liveVoice.note]).toEqual([true, "Cloud voice reached its limit"]);
  });

  const online = (on: boolean, connected: boolean, reason = ""): void => transport.deliver({ type: "live_voice", on, connected, spent_usd: 0, reason });

  it("gives the microphone back to dictation when it ends by itself", async () => {
    await opens();
    online(true, false);
    online(true, true);
    expect(takesDictation(last())).toBe(false);
    online(false, false, "Voice reached its hourly limit");
    expect([takesDictation(last()), last().liveVoice.note]).toEqual([true, "Voice reached its hourly limit"]);
  });

  it.each([["", "Open Calculator"], ["my own words", "my own words"]])("puts a request that got no reply in the box over %j as %j, and runs nothing", async (typed, box) => {
    await opens();
    online(true, true);
    if (typed) controller.handle({ type: "typed", text: typed });
    online(true, false); // the bridge closes the line that never answered
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: false });
    expect(last().draft).toBe(box);
    expect(transport.sent.filter(({ type }) => type === "start")).toEqual([]);
  });

  it("gives up when it does not connect, says so, and dictation listens", async () => {
    await opens();
    online(true, false);
    online(true, false, "Could not reach the cloud voice model");
    vi.advanceTimersByTime(VOICE_CONNECT_MS - 1);
    expect(last().liveVoice.on).toBe(true);
    vi.advanceTimersByTime(1);
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "not_connected" });
    expect([takesDictation(last()), last().liveVoice.note]).toEqual([true, "Cloud voice could not connect, so it is off."]);
    online(false, false);
    expect([takesDictation(last()), last().liveVoice.note]).toEqual([true, "Cloud voice could not connect, so it is off."]);
    controller.handle({ type: "close" });
    await opens();
    expect(turnedOn()).toHaveLength(2);
  });

  const FAILED = "Voice connection failed. DashScope did not answer in time.";

  it("stays on while a slow network still connects, and takes the sentence said meanwhile", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(12_000);
    expect(last().liveVoice.on).toBe(true);
    online(true, true);
    vi.advanceTimersByTime(VOICE_CONNECT_MAX_MS);
    expect([last().liveVoice.on, last().liveVoice.connected]).toEqual([true, true]);
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: true });
    expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Open Calculator" });
  });

  it("gives up as soon as a slow connection fails", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(12_000);
    online(true, false, FAILED);
    vi.advanceTimersByTime(VOICE_DRAFT_MS);
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "not_connected" });
    expect(takesDictation(last())).toBe(true);
  });

  it("keeps the sentence said while a slow connection failed", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(12_000);
    online(true, false, FAILED);
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: false });
    vi.advanceTimersByTime(VOICE_DRAFT_MS);
    expect([last().draft, last().liveVoice.on]).toEqual(["Open Calculator", false]);
  });

  it("waits for the end of a sentence still being said when a slow connection fails", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(12_000);
    transport.deliver({ type: "voice_activity", state: "hearing", text: "Open", resumes: false });
    online(true, false, FAILED);
    vi.advanceTimersByTime(VOICE_DRAFT_MS * 6);
    expect(last().liveVoice.on).toBe(true);
    transport.deliver({ type: "voice_activity", state: "thinking", text: "", resumes: false });
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: false });
    vi.advanceTimersByTime(VOICE_DRAFT_MS);
    expect([last().draft, last().liveVoice.on]).toEqual(["Open Calculator", false]);
  });

  it("waits for the end of a sentence begun before the limit when the connection failed early", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(9_000);
    online(true, false, FAILED);
    transport.deliver({ type: "voice_activity", state: "hearing", text: "Open", resumes: false });
    vi.advanceTimersByTime(VOICE_DRAFT_MS * 6);
    expect(last().liveVoice.on).toBe(true);
    transport.deliver({ type: "voice_activity", state: "thinking", text: "", resumes: false });
    transport.deliver({ type: "voice_request", text: "Open Calculator", heard: "Open Calculator", submit: false });
    vi.advanceTimersByTime(VOICE_DRAFT_MS);
    expect([last().draft, last().liveVoice.on]).toEqual(["Open Calculator", false]);
  });

  it("tells a failure from other notes", async () => {
    await opens();
    online(true, false);
    transport.deliver({ type: "voice_intent", intent: "stop", text: "", heard: "stop", done: false, note: "no task is running" });
    vi.advanceTimersByTime(12_000);
    expect(last().liveVoice.on).toBe(true);
  });

  it("remembers an early failure when the microphone starts after it", async () => {
    await opens();
    online(true, false, FAILED);
    transport.deliver({ type: "voice_listening" });
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "not_connected" });
  });

  it("gives the next connection its whole time after a slow one", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(12_000);
    online(false, false);
    online(true, false, FAILED);
    vi.advanceTimersByTime(VOICE_DRAFT_MS);
    expect(last().liveVoice.on).toBe(true);
  });

  it("gives up on a connection that neither opens nor fails", async () => {
    await opens();
    online(true, false);
    vi.advanceTimersByTime(VOICE_CONNECT_MAX_MS - 1);
    expect(last().liveVoice.on).toBe(true);
    vi.advanceTimersByTime(1);
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "not_connected" });
  });

  it("gives the microphone back when a slow bridge answers only after it gave up", async () => {
    await opens();
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    online(true, false);
    online(false, false);
    expect(takesDictation(last())).toBe(true);
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    expect(takesDictation(last())).toBe(true);
  });

  it("limits the last of two openings a slow bridge answers together", async () => {
    await opens();
    controller.handle({ type: "close" });
    await opens();
    online(true, false);
    online(false, false);
    online(true, false);
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    online(false, false);
    expect([last().liveVoice.on, takesDictation(last())]).toEqual([false, true]);
  });

  it("forgets that it could not connect once the bar is opened again", async () => {
    answers = ["gemini", null];
    await opens();
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    expect(last().liveVoice.note).toContain("could not connect");
    controller.handle({ type: "close" });
    await opens();
    expect(last().liveVoice.note).toBe("");
  });

  it("stays on once it has connected, also when the connection drops later", async () => {
    await opens();
    online(true, true);
    online(true, false, "Could not reach the cloud voice model");
    vi.advanceTimersByTime(VOICE_CONNECT_MS * 2);
    expect(last().liveVoice.on).toBe(true);
  });

  it("does not cut off a voice turned on by its switch, nor turn dictation on after it", async () => {
    answers = [null];
    await opens();
    controller.handle({ type: "toggleLiveVoice", provider: "openai" });
    online(true, false);
    vi.advanceTimersByTime(VOICE_CONNECT_MS * 2);
    expect(last().liveVoice.on).toBe(true);
    online(false, false, "limit");
    expect(takesDictation(last())).toBe(false);
  });

  it("starts after a quick close and reopen, once the last voice is off", async () => {
    await opens();
    online(true, true);
    controller.handle({ type: "close" });
    await opens();
    expect(turnedOn()).toHaveLength(1);
    online(false, false);
    await settle();
    expect(turnedOn()).toHaveLength(2);
    online(true, true);
    online(false, false, "limit");
    await settle();
    expect(turnedOn()).toHaveLength(2);
  });

  it("does not start again by itself when a voice of a later opening ends", async () => {
    await opens();
    online(true, true);
    controller.handle({ type: "close" });
    online(false, false);
    await opens();
    online(true, true);
    online(false, false, "limit");
    await settle();
    expect(turnedOn()).toHaveLength(2);
  });

  it("gives up on a bridge that starts and never answers", async () => {
    await opens();
    online(false, false);
    vi.advanceTimersByTime(VOICE_CONNECT_MS);
    expect(transport.sent.at(-1)).toEqual({ type: "set_live_voice", on: false, why: "not_connected" });
  });

  it("limits a second opening after the first one's late answer", async () => {
    await opens();
    controller.handle({ type: "close" });
    await opens();
    online(true, true);
    online(false, false);
    online(true, false);
    vi.advanceTimersByTime(VOICE_CONNECT_MAX_MS);
    expect(takesDictation(last())).toBe(true);
  });

  it("refuses a voice that comes on after the person cancelled it", async () => {
    await opens();
    controller.handle({ type: "toggleLiveVoice" });
    const before = transport.sent.length;
    online(true, false);
    expect(transport.sent.slice(before)).toEqual([{ type: "set_live_voice", on: false, why: "overlay_closed" }]);
  });

  it("asks for no voice while one is on or a task runs", async () => {
    await opens();
    online(true, true);
    await opens();
    controller.handle({ type: "submit", text: "Export it" });
    await opens();
    expect(asked).toBe(1);
  });

  it("leaves the microphone off after a past request was put back in the box", async () => {
    await opens();
    online(true, true);
    controller.handle({ type: "reuse", text: "Export it" });
    online(false, false, "limit");
    controller.handle({ type: "typed", text: "" });
    expect([last().micOn, takesDictation(last())]).toEqual([false, false]);
  });

  it("starts again at the next opening after the bar closed", async () => {
    await opens();
    says(true);
    controller.handle({ type: "close" });
    says(false);
    await opens();
    expect(turnedOn()).toHaveLength(2);
  });

  it("stays off after the person turned it off, until they turn it on", async () => {
    await opens();
    says(true);
    controller.handle({ type: "toggleLiveVoice" });
    says(false);
    expect(takesDictation(last())).toBe(false);
    controller.handle({ type: "close" });
    await opens();
    expect([turnedOn().length, takesDictation(last())]).toEqual([1, false]);
    controller.handle({ type: "toggleLiveVoice", provider: "gemini" });
    says(true);
    controller.handle({ type: "close" });
    says(false);
    await opens();
    expect(turnedOn()).toHaveLength(3);
  });

  it("leaves a microphone the person turned off as it is, also after cloud voice", async () => {
    build({ micOn: false });
    controller.handle({ type: "toggleLiveVoice", provider: "openai" });
    says(true);
    says(false);
    await opens();
    expect([last().micOn, turnedOn().length]).toEqual([false, 1]);
  });

  it("does not turn itself off when the bar is opened twice", async () => {
    controller.handle({ type: "open" });
    controller.handle({ type: "open" });
    await settle();
    says(true);
    await opens();
    expect(transport.sent).toEqual(turnedOn());
    expect(turnedOn()).toHaveLength(1);
  });

  it("never starts for another agent's request", async () => {
    for (const intent of routeRemote({ type: "run_task", text: "Export it", mode: "act" }, controller.current, false)) controller.handle(intent);
    transport.deliver({ type: "failed", task: "t1", reason: "no", detail: "" });
    await settle();
    expect([asked, turnedOn()]).toEqual([0, []]);
  });

  it.each<[string, Preferences, () => void]>([
    ["the microphone is off", { micOn: false }, () => {}],
    ["Private mode is on", { sharing: { kind: "app", app: "Mail" } }, () => {}],
    ["the bar closed meanwhile", {}, () => controller.handle({ type: "close" })],
    ["a task was sent meanwhile", {}, () => controller.handle({ type: "submit", text: "Export it" })],
    ["the person is typing", {}, () => controller.handle({ type: "typed", text: "Expo" })],
    ["the person is already speaking to dictation", {}, () => controller.hear("open the")],
  ])("does not start when %s", async (_, preferences, meanwhile) => {
    build(preferences);
    controller.handle({ type: "open" });
    meanwhile();
    await settle();
    expect(turnedOn()).toEqual([]);
  });
});

describe("the mode kept for the next start", () => {
  let kept: string[];
  const build = (keepMode: (mode: string) => Promise<void>): void => {
    controller.dispose();
    controller = new Controller({ transport, render: (state) => shown.push(state), clock: () => now, newTaskId: () => "t1", openPane: () => {}, keepMode });
  };
  beforeEach(() => {
    kept = [];
    build(async (mode) => void kept.push(mode));
  });

  it("is the one the person picked, and not one refused while a task runs", () => {
    controller.handle({ type: "setMode", mode: "dry" });
    start();
    for (const mode of ["act", "dry"] as const) controller.handle({ type: "setMode", mode });
    expect([kept, last().mode]).toEqual([["dry"], "dry"]);
  });

  it("stays as it is when another agent sets a mode, or a dry run is run for real", () => {
    for (const intent of routeRemote({ type: "set_mode", mode: "guide" }, controller.current, false)) controller.handle(intent);
    expect(last().mode).toBe("guide");
    controller.handle({ type: "setMode", mode: "dry" });
    start();
    transport.deliver({ type: "step", task: "t1", n: 1, title: "Clicking Export", dry: true });
    transport.deliver({ type: "done", task: "t1", summary: "ok", steps: 1 });
    controller.handle({ type: "runForReal" });
    expect([kept, last().mode]).toEqual([["dry"], "dry"]);
  });

  it("is still used now when it could not be saved, which the bar says", async () => {
    build(() => Promise.reject(new Error("The disk is full")));
    controller.handle({ type: "open" });
    controller.handle({ type: "setMode", mode: "dry" });
    await vi.advanceTimersByTimeAsync(0);
    expect([last().mode, last().unsaved]).toEqual(["dry", "The disk is full"]);
  });
});

it("only replaces a paused task on an explicit click for the current voice request", () => {
  start();
  transport.deliver({ type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" });
  transport.deliver({ type: "paused", task: "t1", resumable: true, reason: "Paused" });
  transport.deliver({ type: "voice_queue", text: "Open Notes", count: 1 });
  const before = transport.sent.length;
  controller.handle({ type: "replacePaused", task: "t1", text: "old" });
  controller.handle({ type: "replacePaused", task: "t0", text: "Open Notes" });
  expect(transport.sent.length).toBe(before);
  controller.handle({ type: "replacePaused", task: "t1", text: "Open Notes" });
  expect(transport.sent.filter(c => c.type === "start")).toHaveLength(2);
  expect(transport.sent.at(-1)).toMatchObject({ type: "start", text: "Open Notes", task: "t2" });
  expect(transport.sent.findIndex(c => c.type === "stop")).toBeGreaterThan(0);
  transport.deliver({ type: "stopped", task: "t1" });
  expect(last().task).toBe("t2");
});
