import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { routeShortcut } from "../src/core/shortcutRouter";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { createView, SEEN_AFTER_MS, type Seeing } from "../src/ui/view";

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
  body().dispatchEvent(new Event("scroll"));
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
    (intent) => intent.type === "seen" && handle({ type: "ui/partSeen", id: intent.id, part: intent.part }),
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
    const send = (): HTMLButtonElement => [...part("[data-part=ask]").querySelectorAll("button")].find((each) => each.textContent === "Send") as HTMLButtonElement;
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

  it("is scrolled up to when the person is further down", () => {
    expect(openAt({ top: 100, height: 120 }, 400)).toBe(100);
  });

  it("starts at its first line when it is taller than the panel, and says how to read the rest", () => {
    expect(openAt({ top: 800, height: 900 }, 0)).toBe(800);
    Object.defineProperty(body(), "scrollHeight", { value: 1700 });
    pass(SEEN_AFTER_MS);
    expect(allowKey()).toBeNull();
    expect(part("[data-part=scroll-hint]").textContent).toContain("Scroll down to see the whole question; Send works once you have.");
    body().scrollTop = 800 + 850 - (AREA - PINNED);
    pass(SEEN_AFTER_MS);
    pass(SEEN_AFTER_MS);
    expect(allowKey()).toEqual(ALLOWS);
    expect(root.querySelector("[data-part=scroll-hint]")).toBeNull();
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
  const pinned = (selector: string, ...inputs: OverlayInput[]): boolean => {
    document.head.innerHTML = `<style>${css}</style>`;
    handle(...working, { type: "ui/open" }, ...inputs);
    return getComputedStyle(part(selector)).position === "sticky";
  };

  it("stay in view under a question and under a failure, however long", () => {
    expect(pinned("[data-part=ask-foot]", question)).toBe(true);
    expect(pinned(".result .actions", failure)).toBe(true);
  });

  it("are not pinned under a pause or a good result", () => {
    expect(pinned("[data-part=ask-foot]", { type: "paused", task: "t1", reason: "Paused", resumable: true })).toBe(false);
    expect(pinned(".result .actions", { type: "done", task: "t1", summary: "Sent", steps: 1 })).toBe(false);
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

  it("keeps a step on one line", () => {
    expect(wrapsTitle()).toBe(false);
  });
});
