import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { createView, PAGE_SEEING, type Intent } from "../src/ui/view";

let root: HTMLElement;
let intents: Intent[];
let show: (state: OverlayState) => void;
let now: number;

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started: OverlayInput[] = [
  { type: "ui/open" },
  { type: "ui/submit", task: "t1", text: "Send the reply", at: 0 },
];
const step: OverlayInput = { type: "step", task: "t1", n: 1, title: "Writing the reply", dry: false };
const thinking: OverlayInput = { type: "thinking", task: "t1" };
const question = (id: string): OverlayInput => ({ type: "confirm", task: "t1", id, question: "Send the reply?", allow: "Send" });
const paused = (resumable: boolean): OverlayInput => ({ type: "paused", task: "t1", reason: "Paused: you used the mouse", resumable });
const done: OverlayInput = { type: "done", task: "t1", summary: "Sent", steps: 1 };
const inPanel: OverlayInput = { type: "ui/open" };

const nameOf = (button: Element): string => button.getAttribute("aria-label") ?? button.firstChild?.textContent ?? "";
const buttons = (within = "[data-part=pill]"): HTMLButtonElement[] => [...root.querySelectorAll<HTMLButtonElement>(`${within} button`)];
const button = (name: string, within?: string): HTMLButtonElement => {
  const found = buttons(within).find((each) => nameOf(each) === name);
  if (found === undefined) throw new Error(`no button named ${name}`);
  return found;
};
const send = (type: string, to: Element, detail: number): boolean => to.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail }));

/** A pointer's click as a browser gives it, none to a greyed out button: `nth` counts the clicks of a double-click. */
const click = (on: HTMLButtonElement, nth = 1): void => {
  if (on.disabled) return;
  send("mousedown", on, nth);
  now += 50;
  send("click", on, nth);
};

/** Draws these states one after the other, half a second and more apart. */
const settle = (...inputs: OverlayInput[]): void => {
  show(state(inputs));
  now += 1000;
};

beforeEach(() => {
  document.body.innerHTML = '<div id="root"></div>';
  root = document.getElementById("root") as HTMLElement;
  intents = [];
  now = 10_000;
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, async () => [], { ...PAGE_SEEING, now: () => now });
});

describe("a press aimed at Pause", () => {
  const rightToLeft = (): string[] => buttons().map(nameOf).reverse();

  it.each([["working", step], ["thinking", thinking]] as const)("finds Pause and Expand where they were once the hand's own movement paused it while %s", (_phase, before) => {
    settle(...started, before);
    const aimedAt = rightToLeft();
    settle(...started, before, paused(true));
    expect(rightToLeft().slice(0, 3)).toEqual(aimedAt);
    click(button("Pause"));
    expect(button("Pause").disabled).toBe(true);
    expect(intents).toEqual([]);
  });

  it("goes on only from Resume, left of the others", () => {
    settle(...started, step, paused(true));
    expect(nameOf(buttons()[0]!)).toBe("Resume");
    click(button("Resume"));
    expect(intents).toEqual([{ type: "resume" }]);
  });

  it("pauses while the agent thinks, and again after a pause ended", () => {
    settle(...started, thinking);
    click(button("Pause"));
    settle(...started, thinking, paused(true));
    settle(...started, step);
    click(button("Pause"));
    expect(intents).toEqual([{ type: "pause" }, { type: "pause" }]);
  });
});

describe("a press aimed at a button that another one replaced", () => {
  it.each([[0, "Send"], [100, "Send"], [499, "Send"], [499, "Skip"]])("does not answer a question that came %d ms before it, with %s", (ms, name) => {
    settle(...started, step);
    show(state([...started, step, question("c1")]));
    now += ms;
    click(button(name));
    expect(intents).toEqual([]);
  });

  it("answers a question that has been there for half a second", () => {
    settle(...started, step);
    show(state([...started, step, question("c1")]));
    now += 500;
    click(button("Send"));
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("does not approve the next question, which looks the same", () => {
    settle(...started, question("c1"));
    show(state([...started, question("c1"), question("c2")]));
    click(button("Send"));
    expect(intents).toEqual([]);
  });

  it("is judged by when it went down, not by when it was let go", () => {
    settle(...started, step);
    show(state([...started, step, question("c1")]));
    now += 100;
    send("mousedown", button("Send"), 1);
    now += 900;
    send("click", button("Send"), 1);
    expect(intents).toEqual([]);
  });

  it("does not approve a question that follows a line with no buttons", () => {
    settle(...started, step);
    const busy: OverlayInput = { type: "hands", task: "t1", agreement: "a1", state: "busy", until_ms: 3000 };
    const free: OverlayInput = { type: "hands", task: "t1", agreement: "a1", state: "free" };
    show(state([...started, step, busy]));
    expect(buttons()).toEqual([]);
    show(state([...started, step, busy, free, question("c1")]));
    click(button("Send"));
    expect(intents).toEqual([]);
  });

  it("does not approve in the panel, where Allow comes in Skip's place", () => {
    const ask = "[data-part=ask] .actions";
    settle(...started, step, inPanel, paused(true));
    show(state([...started, step, inPanel, question("c1")]));
    click(button("Send", ask));
    expect(intents).toEqual([]);
    now += 500;
    click(button("Send", ask));
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("does not skip in the panel, where Skip slides into Allow's place", () => {
    const ask = "[data-part=ask] .actions";
    settle(...started, question("c1"), inPanel);
    const open = state([...started, question("c1"), inPanel]);
    show({ ...open, confirm: { ...open.confirm!, picture: "pending" } });
    click(button("Skip", ask));
    expect(intents).toEqual([]);
  });
});

describe("the keyboard and screen readers", () => {
  it("answer a question at once from its focused button", () => {
    settle(...started, step);
    show(state([...started, step, question("c1")]));
    button("Send").click();
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });
});

describe("Stop", () => {
  it.each([
    ["a step begins", [thinking], [step]],
    ["a step ends", [step], [thinking]],
    ["the hand pauses the task", [step], [step, paused(true)]],
    ["the task waits for the hand", [step], [step, paused(false)]],
    ["a pause ends", [step, paused(true)], [step]],
  ] as [string, OverlayInput[], OverlayInput[]][])("takes a press during which %s", (_change, before, after) => {
    settle(...started, ...before);
    const held = button("Stop");
    const removed = new MutationObserver(() => {});
    removed.observe(root, { childList: true, subtree: true });
    send("mousedown", held, 1);
    show(state([...started, ...after]));
    // A browser gives no click to a button that left the page while it was pressed, even if it came back.
    expect(removed.takeRecords().flatMap((record) => [...record.removedNodes])).not.toContain(held);
    send("click", held, 1);
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("works at once however the buttons beside it change, also on a clock that starts at 0", () => {
    now = 0;
    show(state([...started, question("c1")]));
    settle(...started, thinking);
    show(state([...started, step, paused(true)]));
    click(button("Stop"));
    show(state([...started, step]));
    click(button("Stop"));
    expect(intents).toEqual([{ type: "stop" }, { type: "stop" }]);
  });

  it("works at once in the panel, where nothing was in its place", () => {
    show(state([{ type: "ui/open" }]));
    now += 1000;
    show(state([...started, inPanel]));
    click(button("Stop", "[data-part=now]"));
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("takes every one of many fast presses while it stays", () => {
    settle(...started, step);
    // The first of these went through the bar to the app behind it, so the page sees the count start at 2.
    click(button("Stop"), 2);
    click(button("Stop"), 3);
    expect(intents).toEqual([{ type: "stop" }, { type: "stop" }]);
  });
});

describe("a double-click", () => {
  /** The second click of a slow double-click, as the system's own setting may allow. */
  const again = (on: HTMLButtonElement): void => {
    now += 900;
    click(on, 2);
  };

  it.each([["Send", true], ["Skip", false]] as const)("on %s answers once and does not stop the task", (name, allow) => {
    settle(...started, question("c1"));
    click(button(name));
    show(state([...started, question("c1"), { type: "ui/answer", allow }]));
    again(button("Stop"));
    expect(intents).toEqual([{ type: "answer", allow }]);
  });

  it("on Stop stops once and does not open the bar again", () => {
    settle(...started, step);
    click(button("Stop"));
    show(state([...started, step, { type: "ui/stop" }]));
    again(button("Follow up"));
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("on Collapse does not press the pill's Stop, and on Expand nothing in the panel", () => {
    settle(...started, step, inPanel);
    click(button("Collapse", "[data-part=panel]"));
    show(state([...started, step, inPanel, { type: "ui/close" }]));
    again(button("Stop"));
    expect(intents).toEqual([{ type: "close" }]);
    now += 1000;
    click(button("Expand"));
    show(state([...started, step, inPanel]));
    again(button("Settings", "[data-part=panel]"));
    expect(intents).toEqual([{ type: "close" }, { type: "open" }]);
    now += 1000;
    click(button("Settings", "[data-part=panel]"));
    expect(intents.at(-1)).toEqual({ type: "openPane", pane: "models" });
  });
});

describe("a finished task", () => {
  it("offers its buttons once they have been there", () => {
    settle(...started, step);
    settle(...started, step, done);
    click(button("Follow up"));
    expect(intents).toEqual([{ type: "open" }]);
  });
});
