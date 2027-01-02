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
const seen: OverlayInput = { type: "ui/partSeen", id: "c1", part: "question" };
const paused = (resumable: boolean): OverlayInput => ({ type: "paused", task: "t1", reason: "Paused: you used the mouse", resumable });
const done: OverlayInput = { type: "done", task: "t1", summary: "Sent", steps: 1 };
const inPanel: OverlayInput = { type: "ui/open" };

const nameOf = (button: Element): string => button.getAttribute("aria-label") ?? button.firstChild?.textContent ?? "";
const buttons = (within = "[data-part=pill]"): HTMLButtonElement[] =>
  [...root.querySelectorAll<HTMLButtonElement>(`${within} button`)].filter((each) => each.dataset["part"] !== "confirm-level");
const button = (name: string, within?: string): HTMLButtonElement => {
  const found = buttons(within).find((each) => nameOf(each) === name);
  if (found === undefined) throw new Error(`no button named ${name}`);
  return found;
};
const busy: OverlayInput = { type: "hands", task: "t1", agreement: "a1", state: "busy", until_ms: 3000 };
const free: OverlayInput = { type: "hands", task: "t1", agreement: "a1", state: "free" };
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
  document.documentElement.dataset["platform"] = "linux"; // where Pause shows in Act too
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, async () => [], { ...PAGE_SEEING, now: () => now });
});

describe("a press aimed at Pause", () => {
  it("or Expand is taken at once after the hand pauses, also when they came at 0 on the clock", () => {
    now = 0;
    settle(...started, step);
    show(state([...started, step, paused(true)]));
    click(button("Expand"));
    expect(intents).toEqual([{ type: "open" }]);
  });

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

  it.each([["pill", []], ["panel", [inPanel]]] as const)("counts when its own press paused the task as your hand, in the %s", async (part, open) => {
    settle(...started, step, ...open);
    send("mousedown", button("Pause", `[data-part=${part}]`), 1);
    show(state([...started, step, ...open, paused(true)]));
    await Promise.resolve();
    expect(intents).toEqual([{ type: "pause" }]);
    show(state([...started, step, ...open, paused(true), thinking]));
    await Promise.resolve();
    expect(intents).toHaveLength(1);
  });

  it("does nothing when a question took its place under the press", async () => {
    settle(...started, step);
    send("mousedown", button("Pause"), 1);
    show(state([...started, step, question("c1")]));
    await Promise.resolve();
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
  it.each([0, 100, 499])("does not approve a question that came %d ms before it", (ms) => {
    settle(...started, step);
    show(state([...started, step, question("c1")]));
    now += ms;
    click(button("Send"));
    expect(intents).toEqual([]);
  });

  it("does not approve a question that comes under a click on Stop: it stops, or does nothing", async () => {
    // Stop's button and then Allow's under the same pointer, whenever in the click the question comes.
    for (const between of ["before the press", "during the press"]) {
      intents.length = 0;
      settle(...started, step);
      const stop = button("Stop");
      stop.getBoundingClientRect = () => new DOMRect(0, 0, 80, 32);
      if (between === "during the press") send("mousedown", stop, 1);
      stop.getBoundingClientRect = () => new DOMRect(300, 0, 80, 32);
      show(state([...started, step, question("c1")]));
      await Promise.resolve();
      const allow = button("Send");
      if (between === "before the press") send("mousedown", allow, 1);
      now += 50;
      send("click", allow, 1);
      expect(intents, between).toEqual(between === "during the press" ? [{ type: "stop" }] : []);
    }
  });

  it("skips the question at once: nothing is done", () => {
    settle(...started, step);
    show(state([...started, step, question("c1")]));
    click(button("Skip"));
    expect(intents).toEqual([{ type: "answer", allow: false }]);
  });

  it.each(["Send", "Skip"])("does not answer the next question with the second click of a double-click on %s", (name) => {
    settle(...started, question("c1"));
    click(button(name));
    const answered: OverlayInput = { type: "ui/answer", allow: name === "Send" };
    show(state([...started, question("c1"), answered, question("c2")]));
    now += 100;
    click(button(name), 2);
    expect(intents).toHaveLength(1);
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
    settle(...started, step, busy);
    now += 2000;
    expect(buttons()).toEqual([]);
    show(state([...started, step, busy, free, question("c1")]));
    click(button("Send"));
    expect(intents).toEqual([]);
  });

  it("does not approve in the panel, where another part of the panel was before the question", () => {
    settle(...started, step, inPanel);
    show(state([...started, step, inPanel, question("c1"), seen]));
    click(button("Send", "[data-part=ask-foot]"));
    expect(intents).toEqual([]);
  });

  it("does not approve when the question's buttons move under it, as Show less does", () => {
    const steps = [1, 2, 3].map((n): OverlayInput => ({ type: "step", task: "t1", n, title: `Step ${n}`, dry: false }));
    settle(...started, ...steps, inPanel);
    const row = root.querySelector("[data-part=ask-foot] .actions") as HTMLElement;
    // Each step takes 25 px over the buttons.
    row.getBoundingClientRect = () => new DOMRect(20, 25 * root.querySelectorAll("[data-part=steps] li:not([hidden])").length, 100, 32);
    settle(...started, ...steps, inPanel, question("c1"), seen);
    click(button("Show all 3 steps", "[data-part=now]"));
    now += 1000;
    click(button("Show less", "[data-part=now]"));
    now += 50;
    click(button("Send", "[data-part=ask-foot]"), 2);
    expect(intents).toEqual([]);
    now += 1500;
    click(button("Send", "[data-part=ask-foot]"));
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("is not approved by a burst of presses that began on the question before", () => {
    settle(...started, question("c1"));
    click(button("Send"));
    show(state([...started, question("c1"), { type: "ui/answer", allow: true }, question("c2")]));
    now += 600;
    click(button("Send"), 2);
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("does not approve in the panel, where Allow comes in Skip's place", () => {
    const ask = "[data-part=ask-foot] .actions";
    settle(...started, step, inPanel, paused(true));
    show(state([...started, step, inPanel, question("c1")]));
    click(button("Send", ask));
    expect(intents).toEqual([]);
    show(state([...started, step, inPanel, question("c1"), seen]));
    click(button("Send", ask));
    expect(intents).toEqual([]);
    now += 500;
    click(button("Send", ask));
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("does not approve in the panel that has just taken the pill's place, though the question was there before", () => {
    const ask = "[data-part=ask-foot] .actions";
    settle(...started, step, inPanel, question("c1"), seen);
    settle(...started, step, inPanel, question("c1"), seen, { type: "ui/close" });
    show(state([...started, step, inPanel, question("c1"), seen]));
    expect(button("Send", ask).dataset["early"]).toBe("true");
    click(button("Send", ask));
    expect(intents).toEqual([]);
    now += 500;
    click(button("Send", ask));
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  const dryStep: OverlayInput = { type: "step", task: "t1", n: 1, title: "Writing the reply", dry: true };
  const voiceOn: OverlayInput = { type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "", voice_provider: "gemini" };
  it.each<[string, OverlayInput[], OverlayInput, Intent]>([
    ["Retry", [step], { type: "failed", task: "t1", reason: "The model did not answer", detail: "" }, { type: "retry" }],
    ["Run it for real", [dryStep, inPanel], done, { type: "runForReal" }],
    ["Yes, that is right", [voiceOn], { type: "voice_number", id: "n1", question: "I heard 1500. Is that right?", note: "" }, { type: "answerNumber", id: "n1", yes: true }],
  ])("does not press %s in its first half second", (name, before, comes, pressed) => {
    settle(...started, ...before);
    show(state([...started, ...before, comes]));
    now += 499 - 50;
    click(button(name, ":scope"));
    expect(intents).toEqual([]);
    now += 1000;
    click(button(name, ":scope"));
    expect(intents).toEqual([pressed]);
  });

  it.each<[string, OverlayInput[], OverlayInput, Intent]>([
    ["Resume", [step], paused(true), { type: "resume" }],
    ["Dismiss", [step], done, { type: "dismiss" }],
    ["No, that is wrong", [voiceOn], { type: "voice_number", id: "n1", question: "I heard 1500. Is that right?", note: "" }, { type: "answerNumber", id: "n1", yes: false }],
  ])("presses %s at once", (name, before, comes, pressed) => {
    settle(...started, ...before);
    show(state([...started, ...before, comes]));
    click(button(name, ":scope"));
    expect(intents).toEqual([pressed]);
  });
});

describe("a press after an earlier one", () => {
  const askAfterAPress = (): void => {
    settle(...started, step);
    click(button("Expand"));
    show(state([...started, step, question("c1")]));
  };

  it("is judged by itself when it is a click of its own", () => {
    askAfterAPress();
    now += 700;
    click(button("Send"), 1);
    expect(intents).toEqual([{ type: "open" }, { type: "answer", allow: true }]);
  });

  it.each([[949, 1], [950, 1], [951, 2]])("belongs to one burst with it while no more than a second passes: %d ms after it", (ms, sent) => {
    askAfterAPress();
    now += ms;
    click(button("Send"), 2);
    expect(intents).toHaveLength(sent);
  });
});

describe("a row that moves", () => {
  /** Puts the pill and the row of its buttons at these edges. */
  const place = (pill: { left: number; top: number }, row: { left: number; right: number; top: number }): void => {
    const edges = (selector: string, rect: DOMRect): void => {
      (root.querySelector(selector) as HTMLElement).getBoundingClientRect = () => rect;
    };
    edges("[data-part=pill]", new DOMRect(pill.left, pill.top, 750, 48));
    edges("[data-part=pill] .actions", new DOMRect(row.left, row.top, row.right - row.left, 32));
  };
  const asked = [...started, step, question("c1")];
  const clicked = (then: Parameters<typeof place>): Intent[] => {
    settle(...asked);
    place({ left: 10, top: 5 }, { left: 600, right: 740, top: 12 });
    settle(...asked);
    place(...then);
    show(state([...asked, { type: "ui/tick", at: 1_000 }]));
    click(button("Send"));
    return intents;
  };

  it.each<[string, Parameters<typeof place>]>([
    ["a notice pushes it aside", [{ left: 10, top: 5 }, { left: 660, right: 800, top: 12 }]],
    ["it goes down a line", [{ left: 10, top: 5 }, { left: 600, right: 740, top: 40 }]],
    ["it moves two pixels", [{ left: 10, top: 5 }, { left: 600, right: 740, top: 14 }]],
  ])("takes no click at once when %s", (_name, then) => {
    expect(clicked(then)).toEqual([]);
  });

  it.each<[string, Parameters<typeof place>]>([
    ["the whole pill moved with it", [{ left: 30, top: 15 }, { left: 620, right: 760, top: 22 }]],
    ["it moved by less than two pixels", [{ left: 10, top: 5 }, { left: 600, right: 740, top: 13.9 }]],
    ["only its open end did", [{ left: 10, top: 5 }, { left: 560, right: 740, top: 12 }]],
  ])("takes the click when %s", (_name, then) => {
    expect(clicked(then)).toEqual([{ type: "answer", allow: true }]);
  });
});

describe("the keyboard and screen readers", () => {
  it("stop the task right after a double-click on Skip", () => {
    settle(...started, question("c1"));
    click(button("Skip"));
    show(state([...started, question("c1"), { type: "ui/answer", allow: false }]));
    click(button("Stop"), 2);
    button("Stop").click();
    expect(intents).toEqual([{ type: "answer", allow: false }, { type: "stop" }]);
  });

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

  const answered = (allow: boolean): OverlayInput[] => [...started, question("c1"), { type: "ui/answer", allow }];

  it.each<[string, OverlayInput[], OverlayInput[]]>([
    ["the pill takes the panel's place", [...started, step, inPanel], [...started, step, inPanel, { type: "ui/close" }]],
    ["a question was answered by its key", [...started, question("c1")], answered(true)],
    ["the panel opens by its key", [...started, step], [...started, step, inPanel]],
    ["the bar takes clicks again", [...started, step, busy], [...started, step, busy, free]],
    ["the task starts", [{ type: "ui/open" }], started],
  ])("works at once when %s", (_change, before, after) => {
    settle(...before);
    show(state(after));
    click(button("Stop", ":scope"));
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("takes a burst that an earlier click elsewhere, or presses the page did not see, came before", () => {
    settle(...started, step);
    click(button("Pause"));
    settle(...started, step, busy);
    show(state([...started, step, busy, free]));
    // The first press of the burst went through the bar to the app behind it.
    for (const nth of [2, 3, 4]) click(button("Stop"), nth);
    expect(intents).toEqual([{ type: "pause" }, { type: "stop" }, { type: "stop" }, { type: "stop" }]);
  });

  it("takes the third press of a burst that began on Skip, and every later one", () => {
    settle(...started, question("c1"));
    click(button("Skip"));
    show(state(answered(false)));
    for (const nth of [2, 3, 4]) {
      now += 250;
      click(button("Stop"), nth);
    }
    expect(intents).toEqual([{ type: "answer", allow: false }, { type: "stop" }, { type: "stop" }]);
  });

  it.each<[string, OverlayInput[]]>([
    ["the bar lets clicks through", [step, busy]],
    ["the panel opens", [step, inPanel]],
  ])("takes a press during which %s and Stop goes", async (_change, after) => {
    settle(...started, step);
    send("mousedown", button("Stop"), 1);
    show(state([...started, ...after]));
    await Promise.resolve();
    expect(intents).toEqual([{ type: "stop" }]);
    show(state([...started, step]));
    await Promise.resolve();
    expect(intents).toHaveLength(1);
  });

  it.each<[string, OverlayInput[]]>([
    ["a question comes", [step, question("c1")]],
    ["a guide begins", [step, { type: "guide", task: "t1", n: 1, total: 1, title: "Click", shape: "circle", x: 0, y: 0, w: 1, h: 1, label: "" }]],
  ])("takes a press during which %s and Stop moves away from the pointer, and only once", async (_change, after) => {
    settle(...started, step);
    const held = button("Stop");
    const at = (left: number) => () => new DOMRect(left, 0, 80, 32);
    held.getBoundingClientRect = at(0);
    send("mousedown", held, 1);
    held.getBoundingClientRect = at(300);
    show(state([...started, ...after]));
    await Promise.resolve();
    expect(intents).toEqual([{ type: "stop" }]);
    show(state([...started, ...after]));
    await Promise.resolve();
    expect(intents).toHaveLength(1);
  });

  it.each([[0, 0], [80, 32], [-5, -5], [85, 37]])("is left to the browser while the pointer is on its edge or just around it, where it takes a press too, at %i, %i", async (clientX, clientY) => {
    settle(...started, step);
    const held = button("Stop");
    held.getBoundingClientRect = () => new DOMRect(0, 0, 80, 32);
    held.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, detail: 1, clientX, clientY }));
    show(state([...started, step, paused(true)]));
    await Promise.resolve();
    expect(intents).toEqual([]);
  });

  it.each([[-6, 0], [86, 0], [0, -6], [0, 38]])("is taken once the pointer is further from it than that, at %i, %i", async (clientX, clientY) => {
    settle(...started, step);
    const held = button("Stop");
    held.getBoundingClientRect = () => new DOMRect(0, 0, 80, 32);
    held.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, detail: 1, clientX, clientY }));
    show(state([...started, step, paused(true)]));
    await Promise.resolve();
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it.each<[string, OverlayInput[], () => void]>([
    ["was let go before", [step, busy], () => void send("mouseup", document.body, 1)],
    ["was the right button's", [step, busy], () => {}],
    ["was on a task that ended meanwhile", [step, done], () => {}],
  ])("is not pressed by a press that %s", async (name, after, meanwhile) => {
    settle(...started, step);
    const button2 = name.includes("right") ? 2 : 0;
    button("Stop").dispatchEvent(new MouseEvent("mousedown", { bubbles: true, detail: 1, button: button2 }));
    meanwhile();
    show(state([...started, ...after]));
    await Promise.resolve();
    expect(intents).toEqual([]);
  });

  it("is not pressed by a double-click on Skip that the next question interrupts", async () => {
    settle(...started, question("c1"));
    click(button("Skip"));
    show(state(answered(false)));
    send("mousedown", button("Stop"), 2);
    show(state([...answered(false), question("c2")]));
    await Promise.resolve();
    expect(intents).toEqual([{ type: "answer", allow: false }]);
  });
});

describe("a double-click", () => {
  /** The second press of a double-click, `ms` after the first was let go. */
  const again = (on: HTMLButtonElement, ms: number): void => {
    now += ms;
    click(on, 2);
  };

  it.each([["Send", true], ["Skip", false]] as const)("on %s answers once and does not stop the task; a later press does", (name, allow) => {
    settle(...started, question("c1"));
    click(button(name));
    show(state([...started, question("c1"), { type: "ui/answer", allow }]));
    again(button("Stop"), 450);
    expect(intents).toEqual([{ type: "answer", allow }]);
    settle(...started, question("c1"));
    click(button(name));
    show(state([...started, question("c1"), { type: "ui/answer", allow }]));
    again(button("Stop"), 451);
    expect(intents.at(-1)).toEqual({ type: "stop" });
  });

  it.each([100, 900])("on Stop stops once and takes neither its notice away nor the task up again, %d ms apart", (ms) => {
    settle(...started, step);
    click(button("Stop"));
    show(state([...started, step, { type: "ui/stop" }]));
    again(button("Dismiss"), ms);
    click(button("Resume"), 3);
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("on Collapse does not press the pill's Stop, and on Expand nothing in the panel", () => {
    settle(...started, step, inPanel);
    click(button("Collapse", "[data-part=panel]"));
    show(state([...started, step, inPanel, { type: "ui/close" }]));
    again(button("Stop"), 100);
    send("mousedown", root, 3);
    send("click", root.querySelector("[data-part=title]")!, 3);
    expect(intents).toEqual([{ type: "close" }]);
    now += 1000;
    click(button("Expand"));
    show(state([...started, step, inPanel]));
    again(button("Settings", "[data-part=panel]"), 100);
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
    click(button("Expand"));
    expect(intents).toEqual([{ type: "open" }]);
  });
});

describe("a button that takes no click yet", () => {
  const early = (within?: string): string[] => buttons(within).filter((each) => each.matches("[data-early] *, [data-early]") && !each.matches("[data-at-once], [hidden], [hidden] *")).map(nameOf);
  /** The clock of the bar and its timers go on together. */
  let waiting: { at: number; run: () => void }[];
  const pass = (ms: number): void => {
    now += ms;
    const due = waiting.filter(({ at }) => at <= now);
    waiting = waiting.filter(({ at }) => at > now);
    for (const { run } of due) run();
  };
  beforeEach(() => {
    waiting = [];
    root.replaceChildren();
    const after = (ms: number, run: () => void): void => void waiting.push({ at: now + ms, run });
    show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, async () => [], { ...PAGE_SEEING, now: () => now, after });
  });

  it("shows it, and shows when it does", () => {
    show(state([...started, step]));
    pass(1000);
    expect(early()).toEqual([]);
    show(state([...started, step, question("c1")]));
    expect(early()).toEqual(["Send"]);
    pass(499);
    expect(early()).toEqual(["Send"]);
    pass(1);
    expect(early()).toEqual([]);
    click(button("Send"));
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("is none that lets the agent do nothing, also once the panel takes the pill's place", () => {
    show(state([...started, step]));
    pass(1000);
    show(state([...started, step, inPanel]));
    expect(early("[data-part=panel]")).toEqual([]);
    click(button("Settings", "[data-part=panel]"));
    expect(intents).toEqual([{ type: "openPane", pane: "models" }]);
  });

  it("shows it again on the same button when its panel comes back", () => {
    const ask = "[data-part=ask-foot] .actions";
    const asked = [...started, step, inPanel, question("c1"), seen];
    show(state(asked));
    pass(1000);
    const allow = button("Send", ask);
    expect(early(ask)).toEqual([]);
    show(state([...asked, { type: "ui/close" }]));
    pass(1000);
    show(state(asked));
    expect(button("Send", ask)).toBe(allow);
    expect(early(ask)).toEqual(["Send"]);
    pass(500);
    expect(early(ask)).toEqual([]);
  });

  it.each<[string, OverlayInput[], Partial<OverlayState>, Intent]>([
    ["Run", [...started, step, done], { draft: "Now print it" }, { type: "submit", text: "Now print it" }],
    ["Stop current task and run this", [...started, step, paused(true)], { voiceNext: { count: 1, text: "Open Notes" } }, { type: "replacePaused", task: "t1", text: "Open Notes" }],
  ])("is %s in the panel that has just taken the pill's place", (name, inputs, more, pressed) => {
    const before = state(inputs);
    const now = { ...before, ...more, liveVoice: { ...before.liveVoice, on: true } };
    const start = (): HTMLButtonElement => root.querySelector<HTMLButtonElement>(name === "Run" ? "[data-part=run]" : "[data-part=replace-paused]")!;
    show({ ...now, view: "pill" });
    pass(1000);
    show({ ...now, view: "panel" });
    expect([start().hidden, start().dataset["early"]]).toEqual([false, "true"]);
    pass(449);
    click(start());
    expect(intents).toEqual([]);
    expect(start().dataset["missed"]).toBe("true");
    pass(1000);
    expect(start().dataset["early"]).toBeUndefined();
    click(start());
    expect(intents).toEqual([pressed]);
  });

  it("says for a moment that it took no click", () => {
    show(state([...started, step]));
    pass(1000);
    show(state([...started, step, question("c1")]));
    pass(200);
    click(button("Send"));
    expect(button("Send").dataset["missed"]).toBe("true");
    pass(1000);
    expect(button("Send").dataset["missed"]).toBeUndefined();
    click(button("Send"));
    expect(button("Send").dataset["missed"]).toBeUndefined();
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("says so for the second click of a double-click that opened the panel too", () => {
    show(state([...started, step]));
    pass(1000);
    click(button("Expand"));
    intents.length = 0;
    show(state([...started, step, inPanel]));
    click(button("Settings", "[data-part=panel]"), 2);
    expect(button("Settings", "[data-part=panel]").dataset["missed"]).toBe("true");
    expect(intents).toEqual([]);
  });

  it("starts over when it moves", () => {
    show(state([...started, step, question("c1")]));
    pass(300);
    const row = root.querySelector("[data-part=pill] .actions") as HTMLElement;
    row.getBoundingClientRect = () => new DOMRect(0, 40, 100, 32);
    show(state([...started, step, question("c1"), { type: "ui/tick", at: 1_000 }]));
    pass(300);
    expect(early()).toContain("Send");
    pass(200);
    expect(early()).toEqual([]);
  });
});
