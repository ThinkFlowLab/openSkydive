import { defaultBindings, keyLabels } from "../src/core/shortcuts";
import { initialState, type OverlayInput, type OverlayState, type Preferences } from "../src/core/overlayState";
import { parseEvent, type AgentCommand, type AgentEvent } from "../src/core/protocol";
import type { Intent } from "../src/core/intent";
import { windowEffects } from "../src/core/windowEffects";
import { Controller, type ControllerDeps } from "../src/ui/controller";
import { createView } from "../src/ui/view";
import type { VoiceInfo } from "../src/ui/voice";

/** The bar with its own controller and view, and a bridge and a clock that the test plays. */
export class WholeBar {
  readonly root = document.createElement("div");
  readonly sent: AgentCommand[] = [];
  /** What the desktop shell was asked to do, in order. */
  readonly windows: string[] = [];
  now = 0;
  private hear: (event: AgentEvent) => void = () => {};
  private last: OverlayState = initialState();
  private tasks = 0;
  readonly controller: Controller;

  constructor(preferences: Preferences = {}, more: Partial<ControllerDeps> = {}, voice: VoiceInfo = { available: true, name: "Dictation" }, first = false) {
    document.body.replaceChildren(this.root);
    if (!first) localStorage.setItem("openskydive.taskDone", "true");
    const labels = keyLabels(defaultBindings("mac"), "mac");
    const show = createView(this.root, (intent) => this.controller.handle(intent), () => labels, voice, async () => []);
    this.controller = new Controller({
      transport: { send: (command) => void this.sent.push(command), onEvent: (hear) => { this.hear = hear; return () => {}; } },
      render: (state) => {
        this.windows.push(...windowEffects(this.last, state).map(({ type }) => type));
        this.last = state;
        show(state);
      },
      clock: () => this.now,
      newTaskId: () => `t${++this.tasks}`,
      openPane: () => {},
      preferences: { talkRead: true, ...preferences },
      ...more,
    });
  }

  get state(): OverlayState {
    return this.controller.current;
  }

  do(...intents: Intent[]): void {
    for (const intent of intents) this.controller.handle(intent);
  }

  /** One line of the bridge, read as the app reads it. */
  says(line: object): void {
    const event = parseEvent(JSON.stringify({ dir: "event", ...line }));
    if (event === null) throw new Error(`The page would not take ${JSON.stringify(line)}`);
    this.hear(event);
  }

  /** What only the clock or the core tells. */
  apply(input: OverlayInput): void {
    (this.controller as unknown as { apply(input: OverlayInput): void }).apply(input);
  }

  tick(at: number): void {
    this.now = at;
    this.apply({ type: "ui/tick", at });
  }

  /** Asks for a task, which takes its first step. */
  run(request = "Export"): void {
    this.do({ type: "open" }, { type: "submit", text: request });
    this.says({ type: "step", task: this.state.task, n: 1, title: "Reading", dry: this.state.mode === "dry" });
  }

  done(): void {
    this.says({ type: "done", task: this.state.task, summary: "ok", steps: 1 });
  }

  fail(): void {
    this.says({ type: "failed", task: this.state.task, reason: "no", detail: "" });
  }

  pause(): void {
    this.says({ type: "paused", task: this.state.task, reason: "Paused", resumable: true, say: { reason: { code: "paused.byButton" } } });
  }

  cloudVoice(): void {
    this.says({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
    this.says({ type: "voice_listening" });
  }

  hears(text: string): void {
    this.says({ type: "voice_activity", state: "hearing", text, resumes: false });
  }

  part<Node extends HTMLElement = HTMLElement>(selector: string): Node | null {
    return [...this.root.querySelectorAll<Node>(selector)].find((node) => node.closest("[hidden]") === null) ?? null;
  }

  get box(): HTMLTextAreaElement {
    return this.root.querySelector("textarea") as HTMLTextAreaElement;
  }
}
