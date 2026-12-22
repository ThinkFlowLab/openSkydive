import { expect, it } from "vitest";
import { initialState, type Preferences } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { routeRemote } from "../src/core/remoteRouter";
import { routeShortcut } from "../src/core/shortcutRouter";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { Controller } from "../src/ui/controller";
import { createView } from "../src/ui/view";
import { VoiceLink } from "../src/ui/voice";

/** The bar as `main.ts` wires it, with a fake agent and fake speech. */
function bar(preferences: Preferences = {}) {
  const root = document.createElement("div");
  document.body.replaceChildren(root);
  const sent: AgentCommand[] = [];
  let agent: (event: AgentEvent) => void = () => {};
  let hears: ((text: string, final: boolean) => void) | null = null;
  let tasks = 0;
  const show = createView(root, (intent) => controller.handle(intent), () => NO_KEY_LABELS, true);
  const voice = new VoiceLink(
    { available: true, start: (onText) => { hears = onText; }, stop: () => { hears = null; } },
    { heard: (text) => controller.hear(text), submit: (text) => controller.handle({ type: "submit", text }) },
  );
  const controller: Controller = new Controller({
    transport: { send: (command) => { sent.push(command); }, onEvent: (handler) => { agent = handler; return () => {}; } },
    render: (state) => { voice.update(state); show(state); },
    clock: () => 0,
    newTaskId: () => `t${++tasks}`,
    openPane: () => {},
    preferences,
  });
  const box = (): HTMLInputElement => root.querySelector<HTMLInputElement>("[data-part=input]")!;
  const press = (key: string): void => void box().dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  const type = (text: string): void => {
    box().value = text;
    box().dispatchEvent(new Event("input", { bubbles: true }));
  };
  return {
    controller, sent, box, type,
    agent: (event: AgentEvent) => agent(event),
    say: (text: string) => hears?.(text, false),
    listening: () => hears !== null,
    note: () => root.querySelector("[data-part=voice-note]")?.textContent,
    toggle: () => controller.toggle(),
    run: (text: string) => { type(text); press("Enter"); },
    click: (label: string) =>
      [...root.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === label || b.textContent?.startsWith(label))!.click(),
  };
}

const done = (task: string): AgentEvent => ({ type: "done", task, summary: "Saved", steps: 1 });
const running = (preferences?: Preferences) => {
  const it = bar(preferences);
  it.toggle();
  it.run("Export");
  return it;
};

it("keeps a half-typed follow-up through a retry on the pill", () => {
  const { agent, box, click, listening, say, toggle, type } = running();
  agent({ type: "failed", task: "t1", reason: "No", detail: "" });
  toggle();
  type("use the red one");
  click("Retry");
  agent(done("t2"));
  toggle();
  say("so anyway");
  expect([box().value, listening()]).toEqual(["use the red one", false]);
});

it("keeps a half-typed task while another agent's task runs", () => {
  const { agent, box, controller, listening, toggle, type } = bar();
  toggle();
  type("my long draft");
  for (const intent of routeRemote({ type: "run_task", text: "remote", mode: "act" }, controller.current)) controller.handle(intent);
  agent(done("t1"));
  toggle();
  expect([box().value, listening()]).toEqual(["my long draft", false]);
});

it("empties the box of a request that ran on the pill, and listens", () => {
  const { agent, box, listening, toggle } = running();
  agent(done("t1"));
  toggle();
  expect([box().value, listening()]).toEqual(["", true]);
});

it("keeps a change given back on the pill, after the result was dismissed", () => {
  const { agent, box, click, listening, note, run, toggle, type } = running();
  toggle();
  run("as a PDF");
  agent({ type: "steer", task: "t1", state: "taken" });
  toggle();
  agent(done("t1"));
  click("Dismiss");
  toggle();
  expect([box().value, listening(), note()]).toEqual(["as a PDF", false, "Not listening while the box has text you typed."]);
  type("");
  expect(listening()).toBe(true);
});

it("gives back a change that was not taken, after words typed since, though the task is stopped on the pill", () => {
  const { agent, box, controller, listening, run, toggle, type } = running();
  toggle();
  run("as a PDF");
  type("in colour");
  toggle();
  agent({ type: "steer", task: "t1", state: "not_taken" });
  controller.handle({ type: "stop" });
  toggle();
  expect([box().value, listening()]).toEqual(["in colour as a PDF", false]);
});

it("starts dictation with the one click that turns the mic on under an answer", () => {
  const { agent, click, controller, listening, toggle } = bar({ micOn: false });
  toggle();
  controller.handle({ type: "submit", text: "Export" });
  toggle();
  agent(done("t1"));
  expect(listening()).toBe(false);
  click("Microphone");
  expect(listening()).toBe(true);
});

it("leaves the mic alone while a task runs, by key as by click", () => {
  const { controller, toggle } = running();
  toggle();
  expect(routeShortcut("mic", controller.current)).toBeNull();
  expect(routeShortcut("mic", initialState())).toEqual({ type: "toggleMic" });
});
