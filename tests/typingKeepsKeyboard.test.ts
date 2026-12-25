import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { View } from "../src/core/overlayState";
import { parseEvent, type AgentCommand } from "../src/core/protocol";
import { routeRemote } from "../src/core/remoteRouter";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import type { AgentTransport, EventListener } from "../src/transport/transport";
import { Controller } from "../src/ui/controller";
import { createShellSync } from "../src/ui/shellSync";
import { createView } from "../src/ui/view";

const PIXEL = "data:image/png;base64,iVBORw0KGgo=";
const HOLDING = { type: "paused", task: "t1", reason: "Holding…", resumable: true, say: { reason: { code: "paused.speaking", values: {} } } };
const RESUMED = { type: "resumed", task: "t1" };
const ASKED = { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" };
const GIVEN_UP = { type: "thinking", task: "t1" };
const SPOKEN_YES = { type: "voice_answer", task: "t1", id: "c1", allow: true };

let bridge: EventListener;
let sent: AgentCommand[];
let calls: string[];
let controller: Controller;

/** One line of the bridge, read by the product's own parser. */
function say(line: Record<string, unknown>): void {
  const event = parseEvent(JSON.stringify({ dir: "event", ...line }));
  if (event === null) throw new Error(`not a bridge line: ${JSON.stringify(line)}`);
  bridge(event);
}

/** The overlay with its view and shell calls, as `src/main.ts` joins them. */
function overlay(defaultView: View): void {
  document.body.innerHTML = '<div id="root"></div>';
  sent = [];
  calls = [];
  const transport: AgentTransport = { send: (command) => void sent.push(command), onEvent: (listener) => ((bridge = listener), () => {}) };
  const sync = createShellSync({ invoke: async (command) => void calls.push(command) });
  const show = createView(document.getElementById("root")!, (intent) => controller.handle(intent), () => NO_KEY_LABELS, true, async () => []);
  let id = 0;
  controller = new Controller({
    transport,
    render: (state) => (show(state), sync(state)),
    clock: () => 0,
    newTaskId: () => `t${++id}`,
    openPane: () => {},
    preferences: { defaultView },
  });
  say({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
}

const box = (): HTMLTextAreaElement => document.querySelector<HTMLTextAreaElement>("[data-part=input]")!;

function type(words: string): void {
  box().value = words;
  box().dispatchEvent(new Event("input", { bubbles: true }));
}

const press = (label: string): void =>
  [...document.querySelectorAll("button")].find((button) => (button.getAttribute("aria-label") ?? button.firstChild?.textContent) === label)!.click();

/** The whole question has been in view, as the view reports it once it has a layout. */
const seeQuestion = (): void => controller.handle({ type: "seen", id: "c1", part: "question" });
const answers = (): AgentCommand[] => sent.filter((command) => command.type === "answer");

/** A task runs, and the person opened its panel. */
function watching(): void {
  controller.handle({ type: "open" });
  controller.handle({ type: "submit", text: "Export this report" });
  controller.handle({ type: "open" });
}

/** The shell calls that move the keyboard while `what` happens. */
function moves(what: () => void): string[] {
  calls = [];
  what();
  return calls.filter((call) => call === "take_focus" || call === "return_focus");
}

beforeEach(() => {
  vi.useFakeTimers();
  overlay("pill");
});
afterEach(() => {
  controller.dispose();
  vi.useRealTimers();
});

describe("while the person types a change in the panel", () => {
  beforeEach(watching);

  it("keeps the keyboard when a voice hold ends", () => {
    say(HOLDING);
    type("not Word but");
    expect(moves(() => say(RESUMED))).toEqual([]);
    expect(document.activeElement).toBe(box());
    expect(box().value).toBe("not Word but");
  });

  it("keeps it for words begun before the hold", () => {
    type("not Word but");
    expect(moves(() => (say(HOLDING), say(RESUMED)))).toEqual([]);
  });

  it.each([["given up", GIVEN_UP, []], ["answered by voice", SPOKEN_YES, [{ type: "answer", task: "t1", id: "c1", allow: true }]]])(
    "keeps the keyboard when a question is %s",
    (_, line, answered) => {
      say(ASKED);
      seeQuestion();
      type("not Word but");
      expect(moves(() => say(line))).toEqual([]);
      expect([controller.current.phase, answers()]).toEqual(["thinking", answered]);
      expect(document.activeElement).toBe(box());
    },
  );

  it("keeps it when Allow is refused because the question was not seen, and the question then ends", () => {
    say(ASKED);
    type("not Word but");
    controller.handle({ type: "answer", allow: true });
    expect(answers()).toEqual([]);
    expect(moves(() => say(GIVEN_UP))).toEqual([]);
  });

  it("keeps it when a spoken yes comes before the question was seen, and when the question then ends", () => {
    say(ASKED);
    type("not Word but");
    expect(moves(() => say(SPOKEN_YES))).toEqual([]);
    expect(controller.current.voiceAlert).toContain("Not allowed yet");
    expect(moves(() => say(GIVEN_UP))).toEqual([]);
    expect(answers()).toEqual([]);
  });

  it.each([["given up", GIVEN_UP], ["answered by voice", { ...SPOKEN_YES, allow: false }]])(
    "keeps the panel opened for a picture question when it is %s",
    (_, line) => {
      controller.handle({ type: "close" });
      say({ ...ASKED, preview: PIXEL });
    controller.handle({ type: "open" });
      type("not Word but");
      expect(moves(() => say(line))).toEqual([]);
      expect(controller.current.phase).toBe("thinking");
      expect(document.contains(box())).toBe(true);
    },
  );

  it("gives it back on Esc after the picture question the panel was opened for is gone", () => {
    controller.handle({ type: "close" });
    say({ ...ASKED, preview: PIXEL });
    controller.handle({ type: "open" });
    type("not Word but");
    say(GIVEN_UP);
    const esc = new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true });
    expect(moves(() => box().dispatchEvent(esc))).toEqual(["return_focus"]);
    expect(document.contains(document.querySelector("[data-part=input]"))).toBe(false);
  });

  it("moves neither the keyboard nor the cursor at the first words in a panel opened for a question", () => {
    controller.handle({ type: "close" });
    say({ ...ASKED, preview: PIXEL });
    controller.handle({ type: "open" });
    box().focus();
    box().value = "but not Word";
    box().setSelectionRange(4, 4);
    expect(moves(() => box().dispatchEvent(new Event("input", { bubbles: true })))).toEqual([]);
    expect([box().selectionStart, box().selectionEnd]).toEqual([4, 4]);
  });

  it("keeps it when the change just sent withdraws the question and the next one is begun", () => {
    say(ASKED);
    type("PDF, not Word");
    press("Change");
    type("and email");
    expect(moves(() => say({ type: "steer", task: "t1", state: "taken" }))).toEqual([]);
  });
});

it("keeps the keyboard of a person typing in the box when a spoken request starts in the panel", () => {
  overlay("panel");
  controller.handle({ type: "open" });
  type("and then");
  expect(moves(() => say({ type: "voice_request", text: "Export this report", heard: "Export this report", submit: true }))).toEqual([]);
  expect(sent.at(-1)).toMatchObject({ type: "start", text: "Export this report" });
  expect(document.activeElement).toBe(box());
  controller.handle({ type: "stop" });
  controller.handle({ type: "open" });
  expect(box().value).toBe("and then");
});

it("listens for no request in a bar closed again after the task ended", () => {
  watching();
  say({ type: "done", task: "t1", summary: "Saved it", steps: 1 });
  controller.handle({ type: "open" });
  expect(controller.current.invited).toBe(true);
  controller.handle({ type: "close" });
  expect(controller.current.invited).toBe(false);
});

describe("the panel opened again takes the keyboard, with words left in the box", () => {
  const SPOKEN = { type: "voice_request", text: "Export this report", heard: "Export this report", submit: true };
  const opened = (): string[] => moves(() => controller.handle({ type: "open" }));

  it("after a spoken request started a task on the pill", () => {
    controller.handle({ type: "open" });
    type("and then");
    say(SPOKEN);
    expect(opened()).toEqual(["take_focus"]);
    expect(box().value).toBe("and then");
  });

  it("after a spoken follow-up to a finished task", () => {
    watching();
    say({ type: "done", task: "t1", summary: "Saved it", steps: 1 });
    type("and then");
    say(SPOKEN);
    expect(opened()).toEqual(["take_focus"]);
  });

  it("after the bar let the agent's clicks through", () => {
    watching();
    type("not Word but");
    say({ type: "hands", task: "t1", state: "busy", agreement: "a1" });
    say({ type: "hands", task: "t1", state: "free", agreement: "a1" });
    expect(opened()).toEqual(["take_focus"]);
  });
});

describe("the keyboard goes back", () => {
  beforeEach(watching);

  it("when a hold or a question ends and nothing was typed", () => {
    expect(moves(() => (say(HOLDING), say(RESUMED)))).toEqual(["return_focus"]);
    expect(moves(() => (say(ASKED), say(GIVEN_UP)))).toEqual(["return_focus"]);
  });

  it("when the box was emptied again", () => {
    say(HOLDING);
    type("not Word");
    type("");
    expect(moves(() => say(RESUMED))).toEqual(["return_focus"]);
  });

  it("when the words are from an earlier opening of the panel", () => {
    type("not Word but");
    controller.handle({ type: "close" });
    controller.handle({ type: "open" });
    expect(box().value).toBe("not Word but");
    expect(moves(() => (say(HOLDING), say(RESUMED)))).toEqual(["return_focus"]);
  });

  it("when the change was sent", () => {
    say(ASKED);
    type("PDF, not Word");
    press("Change");
    expect(moves(() => say({ type: "steer", task: "t1", state: "taken" }))).toEqual(["return_focus"]);
  });

  it("when the change was sent and given back unread", () => {
    say(ASKED);
    type("PDF, not Word");
    press("Change");
    say({ type: "steer", task: "t1", state: "not_taken" });
    expect(box().value).toBe("PDF, not Word");
    expect(moves(() => say(GIVEN_UP))).toEqual(["return_focus"]);
  });

  it("when cloud voice put its own words in the box and the person started them by voice", () => {
    overlay("panel");
    controller.handle({ type: "open" });
    type("and then");
    type("");
    say({ type: "voice_request", text: "Export this", heard: "Export this", submit: false });
    expect(moves(() => say({ type: "voice_request", text: "Export this report", heard: "Export this report", submit: true }))).toEqual(["return_focus"]);
  });

  it.each(["Send", "Skip"])("when the person presses %s with words in the box", (label) => {
    say(ASKED);
    seeQuestion();
    type("not Word but");
    expect(moves(() => press(label))).toEqual(["return_focus"]);
  });

  it("when the person presses Resume with words in the box", () => {
    say(HOLDING);
    type("not Word but");
    press("Resume");
    expect(moves(() => say(RESUMED))).toEqual(["return_focus"]);
  });

  it("when the panel gives way to the pill", () => {
    controller.handle({ type: "close" });
    say({ ...ASKED, preview: PIXEL });
    controller.handle({ type: "open" });
    type("not Word but");
    expect(moves(() => press("Skip"))).toEqual(["return_focus"]);
    expect(document.contains(document.querySelector("[data-part=input]"))).toBe(false);
  });
});

it.each(["pill", "panel"] as const)("a follow-up tried again on the %s gives the keyboard back, also with words in the box", (view) => {
  overlay(view);
  watching();
  say({ type: "done", task: "t1", summary: "Found it", steps: 1 });
  controller.handle({ type: "submit", text: "now delete it" });
  controller.handle({ type: "open" });
  type("and the copy");
  say({ type: "failed", task: "t1", reason: "Timed out", detail: "" });
  expect(moves(() => controller.handle({ type: "retry" })).at(-1)).toBe("return_focus");
  expect(sent.at(-1)).toMatchObject({ type: "follow_up", task: "t1", text: "now delete it" });
  expect(moves(() => controller.handle({ type: "open" }))).toEqual(["take_focus"]);
  expect(box().value).toBe("and the copy");
});

it("another agent's task leaves the keyboard to the app the person is in, also with words in the box", () => {
  overlay("panel");
  controller.handle({ type: "open" });
  type("delete the old");
  const request = { type: "run_task", text: "Export the ledger", mode: "act" } as const;
  expect(moves(() => routeRemote(request, controller.current, false).forEach((intent) => controller.handle(intent))).at(-1)).toBe("return_focus");
});
