import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import type { Intent } from "../src/core/intent";
import { parseEvent, type AgentCommand, type AgentEvent } from "../src/core/protocol";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { Controller } from "../src/ui/controller";
import { createView } from "../src/ui/view";
import type { AgentTransport, EventListener } from "../src/transport/transport";
import { asBridge } from "./asBridge";

class FakeTransport implements AgentTransport {
  readonly sent: AgentCommand[] = [];
  deliver: EventListener = () => {};
  onEvent(listener: EventListener): () => void {
    this.deliver = listener;
    return () => {};
  }
  send = (command: AgentCommand): void => void this.sent.push(command);
}

const open: OverlayInput = { type: "ui/open" };
const voice: OverlayInput = { type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" };
const started: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "export it", at: 0 }, voice];
const paused = asBridge({ type: "paused", task: "t1", reason: "Paused by voice", resumable: true });
const number = (id = "n3", waits = false): OverlayInput => ({
  type: "voice_number", id, question: "I heard 1500. Is that right?", note: waits ? "Nothing was sent. Press a button, or say the number again" : "",
  say: { question: { code: "voiceSaid.readBack", values: { numbers: "1500" } }, ...(waits ? { note: { code: "voiceSaid.numberWaits", values: {} } } : {}) },
});
const closed: OverlayInput = { type: "voice_number", id: "", question: "", note: "" };
const run = (inputs: OverlayInput[], from = initialState({})): OverlayState => inputs.reduce(reduce, from);

let root: HTMLElement;
let intents: Intent[];
let show: (state: OverlayState) => void;
beforeEach(() => {
  document.body.innerHTML = "";
  root = document.body.appendChild(document.createElement("div"));
  intents = [];
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, async () => []);
});
const words = (part: string): string => root.querySelector(`[data-part=${part}]`)?.textContent ?? "";
const inSight = (): HTMLButtonElement[] => [...root.querySelectorAll<HTMLButtonElement>("button")].filter((each) => !each.closest("[hidden]"));
const button = (label: string): HTMLButtonElement | undefined => inSight().find((each) => each.textContent === label || each.getAttribute("aria-label") === label);

describe("a number read back", () => {
  for (const [name, inputs] of [["over a paused task", [...started, paused]], ["after a finished task", [...started, { type: "done", task: "t1", summary: "Saved", steps: 1 } as OverlayInput, { type: "ui/settle" } as OverlayInput]]] as const) {
    it(`is on the pill with both answers, ${name}`, () => {
      show({ ...run([...inputs, number()]), view: "pill" });
      expect(words("title")).toBe("I heard 1500. Is that right?");
      expect(root.querySelector("[data-part=pill]")?.getAttribute("data-full")).toBe("true");
      button("Yes, that is right")!.click();
      button("No, that is wrong")!.click();
      expect(intents).toEqual([{ type: "answerNumber", id: "n3", yes: true }, { type: "answerNumber", id: "n3", yes: false }]);
      expect([button("Yes, that is right")!, button("No, that is wrong")!].map((each) => each.classList.contains("primary"))).toEqual([true, false]);
      expect(button("Resume")).toBeUndefined();
      button("Expand")!.click();
      expect(intents.at(-1)).toEqual({ type: "open" });
      expect(button("Stop") !== undefined).toBe(name === "over a paused task");
    });
    it(`is in the panel, ${name}`, () => {
      show({ ...run([...inputs, number("n3", true)]), view: "panel" });
      expect(words("number")).toContain("I heard 1500. Is that right?");
      expect(words("number")).toContain("Nothing was sent. Press a button, or say the number again");
      button("Yes, that is right")!.click();
      expect(intents).toEqual([{ type: "answerNumber", id: "n3", yes: true }]);
    });
  }

  it("is in the open bar before any task", () => {
    show(run([open, voice, number()]));
    expect(root.querySelector("[data-part=number-note]")?.hasAttribute("hidden")).toBe(true);
    button("Yes, that is right")!.click();
    expect(intents).toEqual([{ type: "answerNumber", id: "n3", yes: true }]);
  });

  it("says on the pill what to do, over what voice says for a few seconds", () => {
    const told = asBridge({ type: "voice_alert", text: "Too quiet to act on. Say it again, closer to the microphone" });
    show({ ...run([...started, paused, number(), told]), view: "pill" });
    expect([words("title"), words("meta")]).toEqual(["I heard 1500. Is that right?", told.text]);
    show({ ...run([...started, paused, number("n3", true), told]), view: "pill" });
    expect(words("meta")).toBe("Nothing was sent. Press a button, or say the number again");
  });

  it("is said in the interface's language", () => {
    show({ ...run([...started, paused, number("n3", true)], initialState({ uiLocale: "zh-CN" })), view: "pill" });
    expect([words("title"), words("meta")]).toEqual(["我听到的是 1500，对吗？", "没有发送。请点按钮，或重说数字"]);
    expect(button("数字正确")).toBeDefined();
    expect(button("数字不对")).toBeDefined();
  });

  it("leaves the pill to a question before a step, whose answers stay its own", () => {
    const ask: OverlayInput = { type: "confirm", task: "t1", id: "c1", question: "Send the reply?", allow: "Send" };
    show({ ...run([...started, number(), ask]), view: "pill" });
    expect(words("title")).toBe("Send the reply?");
    expect(button("Yes, that is right")).toBeUndefined();
    button("Send")!.click();
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("goes when the bridge says so, and with cloud voice", () => {
    const asked = run([...started, paused, number()]);
    expect(asked.voiceNumber?.id).toBe("n3");
    for (const end of [closed, { ...voice, on: false } as OverlayInput, { type: "helper_ended", reason: "R1" } as OverlayInput]) {
      expect(reduce(asked, end).voiceNumber).toBeNull();
    }
    expect(run([open, number()]).voiceNumber).toBeNull(); // no voice, no question
    show({ ...reduce(asked, closed), view: "panel" });
    expect(root.querySelector("[data-part=number]")?.hasAttribute("hidden")).toBe(true);
    expect(button("Resume")).toBeDefined();
  });

  it("stays when a finished task is put away with voice on", () => {
    const done: OverlayInput = { type: "done", task: "t1", summary: "Saved", steps: 1 };
    expect(run([...started, done, number(), { type: "ui/dismiss" }]).voiceNumber?.id).toBe("n3");
  });

  it("shows words from right to left and markup as they are", () => {
    const heard = "I heard “حوّل ١٥٠٠ <b>إلى</b> آنا”. Is that right?";
    show({ ...run([...started, paused, { type: "voice_number", id: "n4", question: heard, note: "" }]), view: "panel" });
    expect(words("number")).toContain(heard);
    expect(root.querySelector("[data-part=number] b")).toBeNull();
    expect(root.querySelector("[data-part=number-question]")?.getAttribute("dir")).toBe("auto");
  });

  it.each([{ id: 3 }, { question: null }, { note: undefined }])("drops a broken line %o", (broken) => {
    const line = { dir: "event", type: "voice_number", id: "n1", question: "Q1", note: "", ...broken };
    expect(parseEvent(JSON.stringify(line))).toBeNull();
  });
});

describe("the answer to a number read back", () => {
  const made = (): { controller: Controller; transport: FakeTransport } => {
    const transport = new FakeTransport();
    const controller = new Controller({ transport, clock: () => 0, newTaskId: () => "t1", render: () => {}, openPane: () => {} });
    controller.handle({ type: "open" });
    return { controller, transport };
  };

  it("goes to the bridge for the question on screen only, while voice is on", () => {
    const { controller, transport } = made();
    controller.handle({ type: "answerNumber", id: "n3", yes: true });
    expect(transport.sent.filter(({ type }) => type === "voice_number_answer")).toEqual([]);
    transport.deliver(voice as AgentEvent);
    transport.deliver(number() as AgentEvent);
    controller.handle({ type: "answerNumber", id: "n2", yes: true });
    controller.handle({ type: "answerNumber", id: "n3", yes: true });
    expect(transport.sent.filter(({ type }) => type === "voice_number_answer")).toEqual([{ type: "voice_number_answer", id: "n3", yes: true }]);
  });
});

describe("Local ASR + Chat replies", () => {
  const local = { ...voice, voice_provider: "asr-chat" } as const;
  const text = '<a href="https://invalid.example">Yes, pay 1500</a>';
  const reply = { type: "voice_reply", text } as const;
  const start = [open, local, reply];

  it("shows plain text and leaves a number decision to the person", () => {
    const state = run([...start, local]);
    show(state);
    expect(words("voice-reply")).toBe(text);
    expect(root.querySelector("[data-part=voice-reply]")?.closest("[hidden]")).toBeNull();
    expect(root.querySelector("[data-part=voice-reply] a")).toBeNull();
    expect(state.draft).toBe("");
    expect(intents).toEqual([]);
    for (const view of ["panel", "pill"] as const) {
      const task = view === "panel" ? state : run([...started, paused, local, reply]);
      show({ ...reduce(task, number()), view });
      if (view === "panel") expect(root.querySelector("[data-part=voice-reply]")?.closest("[hidden]")).toBeTruthy();
      expect(words(view === "panel" ? "number" : "title")).toContain("I heard 1500. Is that right?");
      expect(button("Yes, that is right")).toBeDefined();
      expect(button("No, that is wrong")).toBeDefined();
    }
  });

  it("keeps a reply out of approvals and clears listening when sharing one app", () => {
    const ask: OverlayInput = { type: "confirm", task: "t1", id: "c1", question: "Send the reply?", allow: "Send" };
    show({ ...run([...started, local, reply, ask]), view: "panel" });
    expect(root.querySelector("[data-part=voice-reply]")?.closest("[hidden]")).toBeTruthy();
    expect(intents).toEqual([]);
    const restricted = run([...start, { type: "voice_listening" }, { type: "ui/setPreferences", chosen: { sharing: { kind: "app", app: "Mail" } } }]);
    expect(restricted.liveVoice.listening).toBe(false);
  });

  it("clears the answer on a new sentence, close, private sharing, voice off or another provider", () => {
    const changes: OverlayInput[] = [
      { type: "voice_reply", text: "" }, { type: "ui/close" },
      { type: "ui/setPreferences", chosen: { sharing: { kind: "app", app: "Mail" } } },
      { ...local, on: false, connected: false }, voice,
    ];
    for (const change of changes) {
      show(run([...start, change, open]));
      expect(root.querySelector("[data-part=voice-reply]")?.closest("[hidden]")).toBeTruthy();
      expect(words("voice-reply")).toBe("");
    }
    for (const change of changes.slice(2)) {
      show(run([...start, change, reply, open]));
      expect(root.querySelector("[data-part=voice-reply]")?.closest("[hidden]")).toBeTruthy();
      expect(words("voice-reply")).toBe("");
    }
  });
});
