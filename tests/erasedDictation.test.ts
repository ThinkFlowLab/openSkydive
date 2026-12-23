import { afterEach, beforeEach, expect, it } from "vitest";
import type { AgentCommand } from "../src/core/protocol";
import { Controller } from "../src/ui/controller";
import { NativeSpeechSource, VoiceLink, type VoiceShell } from "../src/ui/voice";

/** The app's listener on a Mac: it reports to whoever listens to its events, and says what the bar asked of it. */
class MacListener implements VoiceShell {
  readonly called: string[] = [];
  private readonly handlers = new Map<string, (payload: unknown) => void>();
  async invoke(command: string): Promise<unknown> {
    this.called.push(command);
    return null;
  }
  listen(event: string, handler: (payload: unknown) => void): () => void {
    this.handlers.set(event, handler);
    return () => void (this.handlers.get(event) === handler && this.handlers.delete(event));
  }
  hears(text: string, final = false): void {
    this.handlers.get("voice-text")?.({ text, final });
  }
  stops(): void {
    this.handlers.get("voice-ended")?.({ reason: "No microphone was found.", kind: "passing" });
  }
  /** The recogniser's callback for the sentence it has now, which may come late. */
  sentence(): (text: string, final: boolean) => void {
    const handler = this.handlers.get("voice-text");
    return (text, final) => handler?.({ text, final });
  }
}

let sent: AgentCommand[];
let mac: MacListener;
let voice: VoiceLink;
let bar: Controller;

const ran = (): string[] => sent.flatMap((line) => (line.type === "start" ? [line.text] : []));
const types = (text: string): void => bar.handle({ type: "typed", text });

beforeEach(() => {
  sent = [];
  mac = new MacListener();
  voice = new VoiceLink(new NativeSpeechSource(mac, { available: true, reason: null }, "en-US"), {
    heard: (text) => bar.hear(text),
    submit: (text) => bar.handle({ type: "submit", text }),
  });
  bar = new Controller({
    transport: { send: (command) => void sent.push(command), onEvent: () => () => {} },
    render: (state) => voice.update(state), clock: () => 0, newTaskId: () => "t1", openPane: () => {},
  });
  bar.handle({ type: "open" });
});
afterEach(() => bar.dispose());

it("words the person erases do not run when their sentence ends", () => {
  mac.hears("delete the backup folder");
  const late = mac.sentence();
  types("");
  late("delete the backup folder", true);
  expect([ran(), bar.current.draft]).toEqual([[], ""]);
});

it("erased words do not come back with the next piece of their sentence", () => {
  mac.hears("delete the");
  const late = mac.sentence();
  types("");
  late("delete the backup folder", false);
  expect(bar.current.draft).toBe("");
  expect(mac.called).toEqual(["voice_start", "voice_stop", "voice_start"]);
});

it("what is heard next waits in the box, as it may be the rest of the erased sentence, and the one after it runs", () => {
  mac.hears("do not");
  types("");
  mac.hears("delete the second note");
  mac.hears("delete the second note", true);
  expect([ran(), bar.current.draft]).toEqual([[], "delete the second note"]);
  expect(voice.held).toContain("“delete the second note”");
  expect(voice.held).toContain("erased");
  mac.hears("open the first note", true);
  expect([ran(), voice.held]).toEqual([["open the first note"], null]);
});

it("a sentence erased twice waits as well", () => {
  mac.hears("do not");
  types("");
  mac.hears("delete the");
  types(" ");
  mac.hears("second note please", true);
  expect(ran()).toEqual([]);
});

it("a short word that was kept back and is then erased takes its note with it, and the next sentence runs", () => {
  mac.hears("Calculator", true);
  expect(voice.held).toContain("Calculator");
  types("");
  expect([voice.held, mac.called]).toEqual([null, ["voice_start"]]);
  mac.hears("open the calculator", true);
  expect(ran()).toEqual(["open the calculator"]);
});

it("turning the mic off and on after erasing begins afresh", () => {
  mac.hears("do not");
  types("");
  bar.handle({ type: "toggleMic" });
  bar.handle({ type: "toggleMic" });
  mac.hears("open the first note", true);
  expect(ran()).toEqual(["open the first note"]);
});

it("erasing after dictation stopped by itself does not start it again", () => {
  mac.hears("open the");
  mac.stops();
  const { length } = mac.called;
  types("");
  expect(mac.called.length).toBe(length);
});

it("words the person leaves in the box run as ever", () => {
  mac.hears("open the");
  mac.hears("open the first note", true);
  expect([ran(), mac.called]).toEqual([["open the first note"], ["voice_start", "voice_stop"]]);
});
