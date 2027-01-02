import { appendFileSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { routeShortcut } from "../src/core/shortcutRouter";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import type { AgentTransport, EventListener } from "../src/transport/transport";
import { Controller, VOICE_ALERT_MS } from "../src/ui/controller";
import { createView, SEEN_AFTER_MS, type Seeing } from "../src/ui/view";

class FakeTransport implements AgentTransport {
  readonly sent: AgentCommand[] = [];
  deliver: EventListener = () => {};
  onEvent(listener: EventListener): () => void {
    this.deliver = listener;
    return () => {};
  }
  send = (command: AgentCommand): void => void this.sent.push(command);
}

const css = readFileSync(resolve(__dirname, "../src/styles/glass.css"), "utf8");
const AREA = 300;
const PINNED = 40;

const working: OverlayInput[] = [
  { type: "ui/open" },
  { type: "ui/submit", task: "t1", text: "Send the totals", at: 0 },
  { type: "step", task: "t1", n: 1, title: "Opening Mail", dry: false },
];
const question: OverlayInput = { type: "confirm", task: "t1", id: "c1", question: "Send them to Ana?", allow: "Send" };
const failure: OverlayInput = { type: "failed", task: "t1", reason: "The model did not answer", detail: "HTTP 500" };

let root: HTMLElement;
let current: OverlayState;
let draw: (state: OverlayState) => void;
let queued: (() => void)[];
let timers: { at: number; run: () => void }[];
let now: number;
/** Where the question or the failure is in the panel's content; the content's other parts are above it. */
let block: { top: number; height: number };

const part = (selector: string): HTMLElement => root.querySelector(selector) as HTMLElement;
const body = (): HTMLElement => part("[data-part=panel-body]");
const shownBlock = (): HTMLElement => part(current.phase === "failed" ? ".result" : "[data-part=ask]");

/** The panel's scroll area is 300 px tall; a question's text ends 50 px before its block, and 40 px of buttons are pinned. */
function edges(node: Element): { top: number; bottom: number } {
  const top = 100 + block.top - body().scrollTop;
  if (node === body()) return { top: 100, bottom: 100 + AREA };
  if (node === part("[data-part=ask-foot]")) return { top: 100 + AREA - PINNED, bottom: 100 + AREA };
  if (node === shownBlock()) return { top, bottom: top + block.height };
  return node === part("[data-part=question]") ? { top, bottom: top + block.height - 50 } : { top: 0, bottom: 0 };
}

const seeing: Seeing = {
  edges,
  later: (run) => void queued.push(run),
  now: () => now,
  after: (ms, run) => void timers.push({ at: now + ms, run }),
};

/** The page is laid out, scroll events come, and `ms` pass. */
function pass(ms: number): void {
  queued.splice(0).forEach((run) => run());
  root.querySelector("[data-part=panel-body]")?.dispatchEvent(new Event("scroll")); // none on a small bar
  now += ms;
  const due = timers.filter(({ at }) => at <= now);
  timers = timers.filter(({ at }) => at > now);
  due.forEach(({ run }) => run());
}

function handle(...inputs: OverlayInput[]): void {
  for (const input of inputs) current = reduce(current, input);
  draw(current);
}

beforeEach(() => {
  document.body.innerHTML = '<div id="root"></div>';
  root = document.getElementById("root") as HTMLElement;
  [queued, timers, now] = [[], [], 10_000];
  current = initialState();
  draw = createView(
    root,
    (intent) => {
      if (intent.type === "seen") handle({ type: "ui/partSeen", id: intent.id, part: intent.part });
      if (intent.type === "tallQuestion") handle({ type: "ui/tallQuestion", id: intent.id });
    },
    () => NO_KEY_LABELS,
    true,
    async () => [],
    seeing,
  );
});

const allowKey = (): unknown => routeShortcut("allow", current);
const ALLOWS = { type: "answer", allow: true };

describe("a question under a long answer in the panel", () => {
  beforeEach(() => {
    block = { top: 800, height: 120 };
    handle(...working, { type: "ui/open" }, question);
  });

  it("is brought into view with its buttons", () => {
    pass(0);
    expect(body().scrollTop).toBe(800 + 120 - AREA);
  });

  it("cannot be allowed by its key or its button until it has been in view for half a second", () => {
    const send = (): HTMLButtonElement => [...part("[data-part=ask-foot]").querySelectorAll("button")].find((each) => each.textContent === "Send") as HTMLButtonElement;
    expect([allowKey(), send().disabled]).toEqual([null, true]);
    pass(SEEN_AFTER_MS - 1);
    expect([allowKey(), send().disabled]).toEqual([null, true]);
    pass(1);
    expect([allowKey(), send().disabled]).toEqual([ALLOWS, false]);
  });

  it("stays where the person scrolls to, while the clock ticks", () => {
    pass(0);
    body().scrollTop = 40;
    handle({ type: "ui/tick", at: 5_000 });
    pass(SEEN_AFTER_MS);
    expect(body().scrollTop).toBe(40);
    expect(allowKey()).toBeNull();
  });

  it("is brought back after a pause, and after the pill, where it must be seen again", () => {
    pass(SEEN_AFTER_MS);
    body().scrollTop = 0;
    handle({ type: "paused", task: "t1", reason: "Paused", resumable: true });
    handle({ type: "resumed", task: "t1" });
    pass(0);
    expect(body().scrollTop).toBe(620);
    const left = body();
    handle({ type: "ui/close" });
    expect(allowKey()).toEqual(ALLOWS); // the pill shows the whole question
    left.scrollTop = 0; // as a browser does with what leaves the page
    handle({ type: "ui/open" });
    expect(allowKey()).toBeNull();
    pass(0);
    expect(body().scrollTop).toBe(620);
  });
});

describe("a question's place in the panel", () => {
  const openAt = (at: typeof block, scrolled: number): number => {
    block = at;
    handle(...working, { type: "ui/open" });
    body().scrollTop = scrolled;
    handle(question);
    pass(0);
    return body().scrollTop;
  };

  it("is left alone when the whole of it is in view", () => {
    expect(openAt({ top: 100, height: 120 }, 10)).toBe(10);
  });

  it("is brought up from the lower edge, no further than its buttons need", () => {
    expect(openAt({ top: 250, height: 120 }, 0)).toBe(70);
  });

  it("does not move the panel once the question has gone", () => {
    block = { top: 800, height: 120 };
    handle(...working, { type: "ui/open" });
    body().scrollTop = 597;
    handle(question);
    handle({ type: "ui/answer", allow: false });
    pass(0);
    expect(body().scrollTop).toBe(597);
  });

  it("is scrolled up to when the person is further down", () => {
    expect(openAt({ top: 100, height: 120 }, 400)).toBe(100);
  });

  it("starts at its first line when it is taller than the panel, and says how to read the rest", () => {
    expect(openAt({ top: 800, height: 900 }, 0)).toBe(800);
    Object.defineProperty(body(), "scrollHeight", { value: 1700, configurable: true });
    pass(SEEN_AFTER_MS);
    expect(allowKey()).toBeNull();
    expect(part("[data-part=scroll-hint]").textContent).toContain("Scroll to the end to turn on Send.");
    const end = 800 + 900 - (AREA - PINNED);
    const scrollTo = (top: number): void => {
      body().scrollTop = top;
      pass(SEEN_AFTER_MS);
      pass(SEEN_AFTER_MS);
    };
    scrollTo(end);
    expect(allowKey()).toBeNull(); // a jump to its end leaves the middle unread
    for (let top = 800; top < end; top += AREA - PINNED) scrollTo(top);
    scrollTo(end);
    expect(allowKey()).toEqual(ALLOWS);
    expect(root.querySelector("[data-part=scroll-hint]")).toBeNull();
  });
});

describe("a bar that got another room", () => {
  const room = (height: string): void => document.documentElement.style.setProperty("--bar-height", height);
  beforeEach(() => room("1000px"));
  afterEach(() => document.documentElement.removeAttribute("style"));

  it.each<[string, OverlayInput, number, number, number, number]>([
    ["a question", question, 300, 0, 800, 800],
    ["a question as high as the panel", question, AREA, 700, 800, 800],
    ["a failure", failure, 120, 0, 800, 620],
    ["a question longer than the panel, out of view above", question, AREA + 1, 1101, 800, 800],
    ["a question longer than the panel, out of view below", question, AREA + 1, 500, 800, 800],
    ["not one longer than the panel that is being read", question, AREA + 1, 1100, 800, 1100],
  ])("brings back %s", (_what, input, height, scrolled, top, expected) => {
    block = { top, height };
    handle(...working, { type: "ui/open" }, input);
    pass(0);
    body().scrollTop = scrolled;
    draw(current);
    pass(0);
    expect(body().scrollTop).toBe(scrolled); // the same room
    room("448px");
    draw(current);
    pass(0);
    expect(body().scrollTop).toBe(expected);
  });

  it("leaves the panel where it is once the question went away in the same moment", () => {
    block = { top: 800, height: 120 };
    handle(...working, { type: "ui/open" }, question);
    pass(0);
    body().scrollTop = 500;
    room("448px");
    draw(current);
    handle({ type: "done", task: "t1", summary: "Sent", steps: 1 });
    block = { top: 0, height: 0 }; // hidden
    pass(0);
    expect(body().scrollTop).toBe(500);
  });

  it("leaves the panel where it is while nothing is asked", () => {
    block = { top: 800, height: 120 };
    handle(...working, { type: "ui/open" });
    room("448px");
    draw(current);
    pass(0);
    expect(body().scrollTop).toBe(0);
  });
});

describe("a failure under a long answer in the panel", () => {
  it("is brought into view once", () => {
    block = { top: 800, height: 120 };
    handle(...working, { type: "ui/open" }, failure);
    pass(0);
    expect(body().scrollTop).toBe(620);
    body().scrollTop = 0;
    handle({ type: "ui/typed", text: "a" });
    pass(0);
    expect(body().scrollTop).toBe(0);
  });

  it("does not move the panel for a task that ended well", () => {
    block = { top: 800, height: 120 };
    handle(...working, { type: "ui/open" }, { type: "done", task: "t1", summary: "Sent", steps: 1 });
    pass(0);
    expect(body().scrollTop).toBe(0);
  });
});

describe("the buttons in the panel", () => {
  it.each<[string, string, OverlayInput]>([["a question", "Skip", question], ["a failure", "Retry", failure]])("of %s are outside what scrolls, so they stay in view and nothing passes behind them", (_name, label, input) => {
    handle(...working, { type: "ui/open" }, input);
    const button = [...root.querySelectorAll("button")].find((each) => (each.getAttribute("aria-label") ?? each.textContent) === label) as HTMLButtonElement;
    expect(body().contains(button)).toBe(false);
    expect(button.closest("[hidden]")).toBeNull();
  });

  it("Pause and Stop are outside it too while the task runs; the request, time and tags go back to the steps after it", () => {
    const head = (): HTMLElement => part("[data-part=now-head]");
    const stop = (): HTMLButtonElement | undefined => [...head().querySelectorAll("button")].find((each) => each.getAttribute("aria-label") === "Stop");
    handle(...working, { type: "ui/open" });
    for (const input of [question, { type: "paused", task: "t1", reason: "Paused", resumable: true }] as OverlayInput[]) {
      handle(input);
      expect([body().contains(head()), stop() !== undefined, head().closest("[hidden]")]).toEqual([false, true, null]);
      expect(part("[data-part=request]").title).toBe("Send the totals");
    }
    handle(failure);
    expect([part("[data-part=now]").firstElementChild === head(), stop()]).toEqual([true, undefined]);
    handle({ type: "ui/dismiss" }, { type: "ui/open" });
    expect([head().closest("[hidden]") === null, part("[data-part=ask-foot]").hidden]).toEqual([false, true]);
  });
});

describe("the hint of a question longer than the panel", () => {
  const hint = (): string => part("[data-part=scroll-hint-said]").textContent ?? "";

  it.each([["Send", "Send"], ["发送", "发送"], ["", "Allow"]])("says how to turn on the button that says “%s”", (allow, label) => {
    block = { top: 800, height: 900 };
    handle(...working, { type: "ui/open" }, { ...question, allow } as OverlayInput);
    Object.defineProperty(body(), "scrollHeight", { value: 1700, configurable: true });
    pass(0);
    pass(SEEN_AFTER_MS);
    expect(hint()).toBe(`Scroll to the end to turn on ${label}.`);
    Object.defineProperty(body(), "scrollHeight", { value: 801, configurable: true });
    pass(0);
    expect(hint()).toBe(`Scroll to the end to turn on ${label}.`); // one pixel left to scroll
    body().scrollTop = 1690;
    pass(0);
    expect(hint()).toBe(`Scroll up to turn on ${label}.`);
    body().scrollTop = 800;
    pass(0);
    Object.defineProperty(body(), "scrollHeight", { value: 0, configurable: true });
    pass(0);
    expect(hint()).toBe(`See the whole question to turn on ${label}.`);
  });
});

describe("a spoken yes to a question in the panel", () => {
  const TOO_EARLY = "Not allowed yet: the whole question was not in view. Read it, then say yes again or press Send";
  let transport: FakeTransport;
  let controller: Controller;
  const yes = (): void => transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: true });
  const answers = (): unknown[] => transport.sent.filter(({ type }) => type === "answer");
  const ask = (more: Record<string, unknown> = {}): void => {
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Send the totals" });
    transport.deliver({ type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" });
    transport.deliver({ type: "voice_listening" });
    controller.handle({ type: "open" });
    transport.deliver({ ...question, ...more } as AgentEvent);
  };

  beforeEach(() => {
    vi.useFakeTimers();
    transport = new FakeTransport();
    const show = createView(root, (intent) => controller.handle(intent), () => NO_KEY_LABELS, true, async () => [], seeing);
    controller = new Controller({ transport, clock: () => 0, newTaskId: () => "t1", openPane: () => {}, render: (state) => {
      current = state;
      show(state);
    } });
  });

  afterEach(() => {
    controller.dispose();
    vi.useRealTimers();
  });

  it("is not taken while the question is out of view: the bar says so, brings it there, and takes the same yes then", () => {
    block = { top: 800, height: 120 };
    ask();
    pass(0);
    body().scrollTop = 0;
    pass(0);
    yes();
    expect(answers()).toEqual([]);
    expect(part("[data-part=cloud-note]").textContent).toContain(TOO_EARLY);
    pass(0);
    expect(body().scrollTop).toBe(620);
    pass(SEEN_AFTER_MS);
    pass(SEEN_AFTER_MS);
    yes();
    expect(answers()).toEqual([{ type: "answer", task: "t1", id: "c1", allow: true }]);
  });

  it("shows the next page of a question longer than the panel each time, and allows it after the last", () => {
    block = { top: 800, height: 900 };
    ask();
    Object.defineProperty(body(), "scrollHeight", { value: 1700, configurable: true });
    const places: number[] = [];
    for (let said = 0; said < 10 && answers().length === 0; said += 1) {
      pass(0);
      pass(SEEN_AFTER_MS);
      pass(SEEN_AFTER_MS);
      places.push(body().scrollTop);
      yes();
    }
    // A page is the 260 px over the buttons, less the 24 px kept in view.
    expect(places).toEqual([800, 1036, 1272, 1398]);
    expect(answers()).toEqual([{ type: "answer", task: "t1", id: "c1", allow: true }]);
  });

  it.each([[500, 620], [920, 800]])("brings back a question that is just out of view, from %d px", (from, to) => {
    block = { top: 800, height: 120 };
    ask();
    pass(0);
    body().scrollTop = from;
    yes();
    pass(0);
    expect(body().scrollTop).toBe(to);
  });

  describe.each<[string, Record<string, unknown>, number]>([
    ["a plain question", {}, 120],
    ["a command, or a question that is read whole", { whole: true }, 120],
    ["a question with a picture", { preview: "data:image/png;base64,iVBORw0KGgo=" }, 120],
    ["a command longer than the panel", { whole: true }, 900],
  ])("%s", (kind, more, height) => {
    const long = height > AREA;
    const looks = (): void => {
      controller.handle({ type: "picture", id: "c1", shown: true });
      controller.handle({ type: "seen", id: "c1", part: "picture" }); // jsdom draws no picture to look at
      const area = root.querySelector("[data-part=panel-body]");
      if (area !== null) Object.defineProperty(area, "scrollHeight", { value: height, configurable: true });
      for (let looked = 0; looked < 3; looked += 1) pass(SEEN_AFTER_MS);
    };
    const said = (): number => {
      let times = 0;
      while (answers().length === 0 && times < 10) {
        yes();
        times += 1;
        looks();
      }
      return times;
    };
    const comes = (folded: boolean): void => {
      block = { top: 0, height };
      controller.handle({ type: "open" });
      controller.handle({ type: "submit", text: "Send the totals" });
      transport.deliver({ type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" });
      controller.handle({ type: folded ? "close" : "open" });
      transport.deliver({ ...question, ...more } as AgentEvent);
    };
    const table = (when: string, times: number): void => {
      const to = process.env["SPOKEN_YES_TABLE"];
      if (to !== undefined) appendFileSync(to, `${JSON.stringify({ kind, when, times })}\n`);
    };

    it.each([["on a small bar", true], ["on a large bar", false]])("%s, is allowed by one yes once it was seen, or by one for each page", (when, folded) => {
      comes(folded);
      looks();
      const times = said();
      table(when, times);
      expect(times).toBe(long ? 4 : 1);
    });

    it("on a bar the person made small again, is allowed by the second yes at the latest, or by one for each page", () => {
      comes(false);
      looks();
      controller.handle({ type: "close" });
      const times = said();
      table("small again", times);
      expect(times).toBe(kind === "a plain question" ? 1 : long ? 5 : 2);
    });
  });

  it("stays folded on a question too long for the small bar, until a yes asks for more of it", () => {
    block = { top: 0, height: 120 };
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Send the totals" });
    transport.deliver({ type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" });
    controller.handle({ type: "open" });
    transport.deliver({ ...question, question: "Send the totals of every month to the whole team? ".repeat(12) } as AgentEvent);
    pass(0);
    controller.handle({ type: "close" });
    controller.handle({ type: "tallQuestion", id: "c1" }); // jsdom measures no text; the bar itself says so
    pass(SEEN_AFTER_MS);
    expect(current.view).toBe("pill");
    yes();
    expect([current.view, answers()]).toEqual(["panel", []]);
  });

  it("is told at once each time, for its own full time", () => {
    block = { top: 800, height: 120 };
    ask();
    yes();
    vi.advanceTimersByTime(VOICE_ALERT_MS - 1);
    yes();
    vi.advanceTimersByTime(VOICE_ALERT_MS - 1);
    expect(current.voiceAlert).toBe(TOO_EARLY);
    vi.advanceTimersByTime(1);
    expect(current.voiceAlert).toBe("");
  });

  const tooEarly = (): void => {
    block = { top: 800, height: 120 };
    ask();
    yes();
    expect(current.voiceAlert).toBe(TOO_EARLY);
  };

  it.each<[string, () => void]>([
    ["the same yes was taken", () => {
      pass(0);
      pass(SEEN_AFTER_MS);
      pass(SEEN_AFTER_MS);
      yes();
      expect(answers()).toHaveLength(1);
    }],
    ["it was skipped", () => controller.handle({ type: "answer", allow: false })],
    ["the agent went on without it", () => transport.deliver({ type: "thinking", task: "t1" })],
    ["another question took its place", () => transport.deliver({ ...question, id: "c2" } as AgentEvent)],
    ["the task was paused", () => transport.deliver({ type: "paused", task: "t1", reason: "Paused", resumable: true })],
  ])("is not asked for again once %s", (_what, then) => {
    tooEarly();
    then();
    expect(current.voiceAlert).toBe("");
  });

  it("leaves a newer notice alone when its question goes", () => {
    tooEarly();
    transport.deliver({ type: "voice_alert", text: "Too quiet" });
    controller.handle({ type: "answer", allow: false });
    expect(current.voiceAlert).toBe("Too quiet");
  });

  it("allows and opens nothing while the person has paused the question, and says that it is paused", () => {
    block = { top: 800, height: 120 };
    ask();
    controller.handle({ type: "close" });
    transport.deliver({ type: "voice_alert", text: "Too quiet" });
    transport.deliver({ type: "paused", task: "t1", reason: "Paused", resumable: true });
    vi.advanceTimersByTime(VOICE_ALERT_MS - 1);
    yes();
    expect([current.view, current.phase, answers()]).toEqual(["pill", "paused", []]);
    expect(current.voiceAlert).toBe("Not allowed yet: the task is paused. Say “continue”, then answer the question");
    vi.advanceTimersByTime(VOICE_ALERT_MS);
    expect(current.voiceAlert).toBe("");
  });

  it("opens the panel again on a picture question that was put away, until it is answered", () => {
    block = { top: 0, height: 120 };
    ask({ preview: "data:image/png;base64,iVBORw0KGgo=" });
    controller.handle({ type: "close" });
    expect([...root.querySelectorAll("[data-part=pill] button")].map((each) => each.getAttribute("aria-label") ?? each.textContent)).toEqual(["Confirmation level: No extra confirmations. Click to change.", "Review", "Skip", "Stop", "Expand"]);
    yes();
    expect([answers(), root.querySelector("[data-part=panel]") === null, current.voiceAlert]).toEqual([[], false, TOO_EARLY]);
    controller.handle({ type: "answer", allow: false });
    expect(current.view).toBe("pill");
  });

  it("is told that it cannot be, when the question's picture cannot be shown", () => {
    block = { top: 0, height: 120 };
    ask({ preview: "" });
    yes();
    expect(current.voiceAlert).toBe("Not allowed: the question's picture cannot be shown. Say no or press Skip");
    expect(answers()).toEqual([]);
  });

  it("a spoken no is taken wherever the question is", () => {
    block = { top: 800, height: 120 };
    ask();
    transport.deliver({ type: "voice_answer", task: "t1", id: "c1", allow: false });
    expect(answers()).toEqual([{ type: "answer", task: "t1", id: "c1", allow: false }]);
  });
});

describe("a question that comes back when the page is loaded again", () => {
  const load = (): void => {
    current = initialState();
    handle({ type: "ui/pickUp", task: "t1", text: "Send the totals", at: 0, fromAgent: false, mode: "act" }, { type: "ui/open" }, question);
  };

  it("must be in view in the panel before it can be allowed", () => {
    block = { top: 800, height: 120 };
    load();
    expect(allowKey()).toBeNull();
    pass(0);
    expect(body().scrollTop).toBe(620);
    expect(allowKey()).toBeNull();
    pass(SEEN_AFTER_MS);
    pass(SEEN_AFTER_MS);
    expect(allowKey()).toEqual(ALLOWS);
  });
});

describe("a question too long for the pill", () => {
  const nothing = async (): Promise<void> => void (await Promise.resolve());
  /** The question's words are `px` high, on a pill that shows 160 px of them. */
  const height = (px: number): void => {
    vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(px);
    vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(160);
  };
  const names = (): (string | null)[] => [...root.querySelectorAll("[data-part=pill] button")].map((each) => each.getAttribute("aria-label") ?? each.textContent);

  beforeEach(() => {
    block = { top: 0, height: 900 };
  });

  afterEach(() => vi.restoreAllMocks());

  it("waits in the pill for the panel, which allows it once all of it was in view, and goes back once answered", async () => {
    height(162);
    handle(...working, question);
    await nothing();
    expect([current.view, allowKey(), names()]).toEqual(["pill", null, ["Confirmation level: No extra confirmations. Click to change.", "Review", "Skip", "Stop", "Expand"]]);
    handle({ type: "ui/open" });
    expect([current.view, allowKey()]).toEqual(["panel", null]);
    handle({ type: "ui/answer", allow: false });
    expect(current.view).toBe("pill");
  });

  it("goes back to the pill also when another question took its place", async () => {
    height(162);
    handle(...working, question);
    await nothing();
    height(20);
    handle({ type: "ui/open" }, { ...question, id: "c2" } as OverlayInput);
    expect(current.view).toBe("panel");
    handle({ type: "ui/answer", allow: false });
    expect(current.view).toBe("pill");
  });

  it("stays collapsed when the person puts it away, and is not allowed there", async () => {
    height(162);
    handle(...working, { type: "ui/open" }, question);
    await nothing();
    handle({ type: "ui/close" });
    await nothing();
    expect(current.view).toBe("pill");
    expect(allowKey()).toBeNull();
    expect(names()).toEqual(["Confirmation level: No extra confirmations. Click to change.", "Review", "Skip", "Stop", "Expand"]);
    handle({ type: "ui/open" }, { type: "ui/close" });
    await nothing();
    expect([current.view, allowKey()]).toEqual(["pill", null]);
  });

  it("does not hold back one that the pill shows whole, nor the question after it", async () => {
    height(161);
    handle(...working, question);
    await nothing();
    expect([current.view, allowKey()]).toEqual(["pill", ALLOWS]);
    handle({ type: "ui/tallQuestion", id: "c0" });
    expect(allowKey()).toEqual(ALLOWS);
  });

  it("does not open the panel for a long step or failure", async () => {
    height(900);
    handle(...working);
    handle(failure);
    await nothing();
    expect(current.view).toBe("pill");
  });
});

describe("an answer button whose label is a whole sentence", () => {
  it("keeps the whole label for a screen reader and on hover", () => {
    const label = "把第三季度的销售报告和所有附件一起发送给财务部的全体同事并且抄送给上海和北京两个分公司的负责人";
    handle(...working, { ...question, allow: label } as OverlayInput);
    const allow = part("[data-part=pill] .btn.primary");
    expect([allow.textContent, allow.title]).toEqual([label, label]);
    expect([...part("[data-part=pill] .actions").children].slice(1).map((each) => each.getAttribute("aria-label") ?? each.textContent)).toEqual(["Skip", "Stop", "Expand"]);
  });
});

describe("the pill", () => {
  const wrapsTitle = (...inputs: OverlayInput[]): boolean => {
    document.head.innerHTML = `<style>${css}</style>`;
    handle(...working, ...inputs);
    return getComputedStyle(part("[data-part=title]")).whiteSpace === "pre-wrap";
  };
  const busy: OverlayInput = { type: "hands", task: "t1", agreement: "a1", state: "busy", until_ms: 3000 };

  it.each<[string, OverlayInput[]]>([["a question", [question]], ["a failure", [failure]], ["the click-through notice", [busy]]])("shows the whole of %s, on as many lines as it takes", (_name, inputs) => {
    expect(wrapsTitle(...inputs)).toBe(true);
  });

  it.each([["Your chat server gave no usable answer (HTTP 500)", "asr-chat"], ["Cloud voice could not take My language: it guesses your language until you turn it on again", "gemini"]] as const)("gives the notice “%s” lines of its own, under a question", (notice, voice_provider) => {
    expect(wrapsTitle(question, { type: "live_voice", voice_provider, on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_alert", text: notice })).toBe(true);
    const { flexBasis, whiteSpace } = getComputedStyle(part("[data-part=pill] [data-part=meta]"));
    expect(part("[data-part=pill] [data-part=meta]").textContent).toBe(notice);
    expect([flexBasis, whiteSpace]).toEqual(["100%", "pre-wrap"]);
  });

  it("keeps a step on one line", () => {
    expect(wrapsTitle()).toBe(false);
  });
});
