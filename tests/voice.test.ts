import { textIn } from "../src/i18n";
import { alertText } from "../src/core/format";
import { describe, expect, it, vi } from "vitest";
import { initialState, reduce, takesDictation, type OverlayInput, type OverlayState, type Chosen } from "../src/core/overlayState";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { Controller } from "../src/ui/controller";
import { NativeSpeechSource, speechLocale, tooShortToRun, VoiceLink, type SpeechSource, type VoiceShell } from "../src/ui/voice";

class FakeSpeech implements SpeechSource {
  listening = false;
  starts = 0;
  onText: ((text: string, final: boolean) => void) | null = null;
  readonly available: boolean;
  constructor(available = true) {
    this.available = available;
  }
  start(onText: (text: string, final: boolean) => void): void {
    this.listening = true;
    this.starts++;
    this.onText = onText;
  }
  stop(): void {
    this.listening = false;
    this.onText = null;
  }
  say(text: string, final: boolean): void {
    this.onText?.(text, final);
  }
}

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const prompt = state([{ type: "ui/open" }]);
const promptMicOff = state([{ type: "ui/open" }, { type: "ui/toggleMic" }]);

function link(source = new FakeSpeech()) {
  const heard: string[] = [];
  const submitted: string[] = [];
  const held: string[] = [];
  const voice = new VoiceLink(source, {
    heard: (text) => heard.push(text),
    submit: (text) => submitted.push(text),
    held: (text) => held.push(text),
  });
  return { source, voice, heard, submitted, held };
}

describe("VoiceLink", () => {
  it("starts listening over when My language changes, in the new language", () => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update(prompt);
    expect(source.starts).toBe(1);
    voice.relisten(prompt);
    expect([source.starts, source.listening]).toEqual([2, true]);
    voice.relisten(promptMicOff);
    expect([source.starts, source.listening]).toEqual([2, false]);
  });

  it("listens while the prompt is open and the mic is on", () => {
    const { source, voice } = link();
    voice.update(prompt);
    expect(source.listening).toBe(true);
  });

  it("releases local dictation while cloud voice owns the microphone", () => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update({ ...prompt, liveVoice: { ...prompt.liveVoice, on: true } });
    expect(source.listening).toBe(false);
    voice.update(prompt);
    expect(source.listening).toBe(true);
  });

  it("does not keep retrying a missing WebView2 speech service", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    class Missing {
      onerror?: (e: { error: string }) => void;
      onend?: () => void;
      start() { this.onerror?.({ error: "network" }); this.onend?.(); }
      stop() {}
    }
    const source = new WebSpeechSource({ webkitSpeechRecognition: Missing }, "en-US", true);
    const reasons: string[] = [];
    source.start(() => {}, (why) => reasons.push(why));
    expect(source.available).toBe(false);
    expect(reasons).toEqual(["Windows dictation service unavailable. Type or choose Cloud Voice in Settings."]);
  });

  it("stops local dictation before GPT-Live acknowledges the request and ignores late transcripts", () => {
    const { source, voice, submitted, heard } = link();
    voice.update(prompt);
    const delayed = source.onText!;
    const opening = reduce(prompt, { type: "ui/openingVoice", provider: "gpt-live" });
    voice.update(opening);
    delayed("Open Mail", true);
    expect(submitted).toEqual([]);
    expect(source.listening).toBe(false);
    voice.update(reduce(opening, { type: "ui/openingVoice", provider: null }));
    delayed("Old draft", false);
    delayed("Delete the draft", true);
    source.say("Open Notes", true);
    expect(heard).toEqual([]);
    expect(submitted).toEqual(["Open Notes"]);
  });

  it.each(["gemini", "qwen"] as const)("keeps local dictation until %s confirms", (provider) => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update(reduce(prompt, { type: "ui/openingVoice", provider }));
    expect(source.listening).toBe(true);
  });

  it("does not listen with the mic off", () => {
    const { source, voice } = link();
    voice.update(promptMicOff);
    expect(source.listening).toBe(false);
  });

  it("stops listening when the prompt closes", () => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update(initialState());
    expect(source.listening).toBe(false);
  });

  it("starts only once while the prompt stays open", () => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update(reduce(prompt, { type: "heard", task: "", text: "exp", final: false }));
    expect(source.starts).toBe(1);
  });

  it("shows words as they are heard", () => {
    const { source, voice, heard } = link();
    voice.update(prompt);
    source.say("export this", false);
    expect(heard).toEqual(["export this"]);
  });

  it("runs what was said once the sentence is finished", () => {
    const { source, voice, submitted } = link();
    voice.update(prompt);
    source.say("export this report", true);
    expect(submitted).toEqual(["export this report"]);
  });

  it("ignores a finished sentence that is only silence", () => {
    const { source, voice, submitted } = link();
    voice.update(prompt);
    source.say("   ", true);
    expect(submitted).toEqual([]);
  });

  it("does not run a new task that is a single word: it stays in the entry, with a note, to run or change", () => {
    // Seen on a Mac whose recognizer was Chinese: an English task sentence came out as "英语" and ran as the task.
    const { source, voice, submitted, heard, held } = link();
    voice.update(prompt);
    source.say("英语。", true);
    expect(submitted).toEqual([]);
    expect(heard).toEqual(["英语。"]);
    expect(held).toEqual(["英语。"]);
    expect(voice.held).toContain("\u201c英语。\u201d");
    // The note asks for more: what is said next joins the word, and the note goes.
    source.say("export this report", true);
    expect(submitted).toEqual(["英语。 export this report"]);
    expect(voice.held).toBeNull();
  });

  it("lets the note go when the prompt closes", () => {
    const { source, voice } = link();
    voice.update(prompt);
    source.say("Stop", true);
    expect(voice.held).not.toBeNull();
    voice.update(initialState());
    expect(voice.held).toBeNull();
  });

  const ended = { done: { type: "done", task: "t1", summary: "Saved", steps: 1 }, failed: { type: "failed", task: "t1", reason: "No", detail: "" } } as const;
  const running: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "export this", at: 0 }];

  it("only reopens dictation on success with a session invitation", () => {
    const start: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/toggleContinuous" }, ...running.slice(1)];
    const next = state([...start, ended.done]);
    expect(next.invited).toBe(true);
    expect(next.focused).toBe(false);
    const { source, voice, submitted } = link();
    voice.update(state(start));
    expect(source.listening).toBe(false);
    voice.update(next);
    source.say("open the calculator", true);
    expect(submitted).toEqual(["open the calculator"]);
    expect(next.view).toBe("pill");
    expect(state([...start, { type: "ui/micStopped" }, { type: "ui/micBack" }, ended.done]).invited).toBe(false);
  });

  const keep: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/toggleContinuous" }];
  const task = (n: number): OverlayInput => ({ type: "ui/submit", task: `t${n}`, text: "export this", at: 0 });
  const listens = (inputs: OverlayInput[]): boolean => {
    const { source, voice } = link();
    voice.update(state(inputs));
    return source.listening;
  };

  it.each<[string, OverlayInput[]]>([
    ["a task that failed", [...keep, task(1), ended.failed]],
    ["a task the person typed", [...keep, { type: "ui/typed", text: "export this" }, task(1), ended.done]],
    ["the panel was closed over the result", [...keep, task(1), ended.done, { type: "ui/open" }, { type: "ui/close" }]],
    ["a stop and a task after it", [...keep, task(1), { type: "ui/stop" }, { type: "ui/open" }, task(1), ended.done]],
  ])("keeps listening after %s, once told to", (_, inputs) => {
    expect(listens(inputs)).toBe(true);
    expect(state(inputs).view).toBe("pill");
  });

  it.each<[string, OverlayInput[]]>([
    ["it is turned off", [...keep, { type: "ui/toggleContinuous" }, task(1), ended.done]],
    ["the mic is turned off", [...keep, { type: "ui/toggleMic" }, task(1), ended.done]],
    ["the bar is closed", [...keep, task(1), ended.done, { type: "ui/dismiss" }]],
    ["another agent's task ends", [...keep, { type: "ui/submit", task: "t1", text: "export", at: 0, fromAgent: true }, ended.done]],
    ["a task runs", [...keep, task(1)]],
  ])("does not listen when %s", (_, inputs) => expect(listens(inputs)).toBe(false));

  describe("Keep listening", () => {
    const on = state(keep);
    const chosen = { sharing: { kind: "all" }, defaultView: "pill" } as unknown as Chosen;
    const kept = (from: OverlayState, action: OverlayInput): boolean => reduce(from, action).continuous;

    it("stays on when other settings change, and goes off with the microphone's switch", () => {
      expect(kept(on, { type: "ui/setPreferences", chosen })).toBe(true);
      expect(reduce({ ...on, micTaken: true }, { type: "ui/setPreferences", chosen: { ...chosen, micOn: false } })).toMatchObject({ continuous: false, micTaken: false });
      const muted = state([{ type: "ui/open" }, { type: "ui/setPreferences", chosen: { ...chosen, micOn: false } }]);
      expect(reduce(muted, { type: "ui/setPreferences", chosen: { ...chosen, micOn: true } })).toMatchObject({ micOn: true, continuous: false, invited: false });
    });

    it("stays on when the same voice is read again, and goes off with another", () => {
      const talk = { source: "dictation", ready: true, startsWithBar: false } as const;
      expect(kept(on, { type: "ui/talk", talk })).toBe(true);
      expect(kept(on, { type: "ui/talk", talk: { ...talk, source: "qwen" } })).toBe(false);
      expect(kept(state([{ type: "ui/open" }]), { type: "ui/talk", talk })).toBe(false);
    });

    it("can be turned on only in a panel where dictation listens, and off wherever it shows", () => {
      const open = state([{ type: "ui/open" }]);
      expect(kept(open, { type: "ui/toggleContinuous" })).toBe(true);
      const qwen = { source: "qwen", ready: true, startsWithBar: true } as const;
      for (const not of [{ view: "pill" }, { micAtOpen: false }, { micOn: false }, { talk: qwen }] as Partial<OverlayState>[]) {
        expect(kept({ ...open, ...not }, { type: "ui/toggleContinuous" })).toBe(false);
      }
      expect(kept({ ...on, view: "pill", micOn: false }, { type: "ui/toggleContinuous" })).toBe(false);
      const runs = state([...keep, task(1)]);
      expect(kept(runs, { type: "ui/toggleContinuous" })).toBe(true);
    });
  });

  it("does not begin to listen when the panel is collapsed over what nobody asked it to listen to", () => {
    const theirs = state([...keep, { type: "ui/submit", task: "t1", text: "export", at: 0, fromAgent: true }, ended.done]);
    const unread = state([...keep, { type: "ui/close" }, { type: "ui/open" }, { type: "ui/settingsUnread", detail: "Broken" }]);
    const unpicked = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "export", at: 0 }, { type: "ui/open" }].reduce(
      (from, input) => reduce(from, input as OverlayInput), { ...state(keep), sharing: { kind: "unpicked" } } as OverlayState);
    for (const over of [{ ...theirs, view: "panel" }, unread, unpicked] as OverlayState[]) {
      expect(over.continuous).toBe(true);
      expect(takesDictation(reduce({ ...over, view: "panel", focused: true }, { type: "ui/close" }))).toBe(false);
    }
  });

  it("goes off with the microphone when a past request is put back", () => {
    const over = { ...state([...keep, task(1), ended.done]), micTaken: true };
    expect(reduce(over, { type: "ui/reuse", text: "export that" })).toMatchObject({ micOn: false, continuous: false, micTaken: false });
  });

  it("leaves no half a sentence unseen when the microphone goes off on the pill, and keeps it in the panel's box", () => {
    const half = reduce(reduce(state([...running, ended.done]), { type: "ui/listen" }), { type: "heard", task: "", text: "now em", final: false });
    const off = reduce({ ...half, micTaken: true, midSentence: true, continuous: true }, { type: "ui/toggleMic" });
    expect(off).toMatchObject({ micOn: false, draft: "", micTaken: false, midSentence: false, continuous: false });
    expect(reduce({ ...half, view: "panel" }, { type: "ui/toggleMic" })).toMatchObject({ micOn: false, draft: "now em" });
  });

  it("drops Keep listening when leaving Private mode brings another voice back", () => {
    const talk = { source: "qwen", ready: true, startsWithBar: true } as const;
    const chosen = { sharing: { kind: "all" }, defaultView: "pill" } as unknown as Chosen;
    const mail = { ...state([{ type: "ui/open" }]), talk, sharing: { kind: "app", app: "Mail" } } as OverlayState;
    const on = reduce(mail, { type: "ui/toggleContinuous" });
    expect([on.continuous, reduce(on, { type: "ui/setPreferences", chosen }).continuous]).toEqual([true, false]);
  });

  it("keeps words in the box that are not half a sentence of dictation when it is put away", () => {
    const over = state([...running, ended.done, { type: "ui/open" }]);
    const put = (more: Partial<OverlayState>): string => reduce({ ...over, ...more }, { type: "ui/close" }).draft;
    expect(put({ draft: "from Cloud voice", heard: "" })).toBe("from Cloud voice");
    expect(put({ draft: "typed over", heard: "typed over", typed: true })).toBe("typed over");
    expect(put({ draft: "half a sen", heard: "half a sen" })).toBe("");
  });

  it("takes the whole first sentence said after its microphone was pressed", () => {
    const cut = { ...state([...running, ended.done]), midSentence: true, micOn: false, micTaken: true };
    expect(reduce(cut, { type: "ui/listen" })).toMatchObject({ midSentence: false, micOn: true, micTaken: false });
  });

  it("listens from a finished task's pill, and stops there too", () => {
    const over = state([...running, ended.done]);
    const listening = reduce(over, { type: "ui/listen" });
    const { source, voice, submitted } = link();
    voice.update(listening);
    expect([source.listening, listening.view]).toEqual([true, "pill"]);
    source.say("now email it", true);
    expect(submitted).toEqual(["now email it"]);
    const half = reduce({ ...listening, continuous: true }, { type: "heard", task: "", text: "now em", final: false });
    const off = reduce(half, { type: "ui/listen" });
    expect(off).toMatchObject({ invited: false, continuous: false, micOn: false, draft: "", heard: "" });
    expect(takesDictation(reduce(off, { type: "ui/open" }))).toBe(false);
    expect(takesDictation(reduce(off, { type: "ui/listen" }))).toBe(true);
    const runs = state(running);
    expect(reduce(runs, { type: "ui/listen" })).toBe(runs);
  });

  it("opens the panel on words that wait to be run, without taking the keyboard", () => {
    const listening = reduce(state([...running, ended.done]), { type: "ui/listen" });
    expect(reduce(listening, { type: "ui/heldWords" })).toMatchObject({ view: "panel", focused: false, invited: true });
  });

  it("distinguishes captured but unapplied words from missing audio", () => {
    expect(alertText("没听清，请再说一遍: “改成汇编”")).toContain("已听到“改成汇编”");
    expect(alertText("没听清，任务已暂停，请再说一遍: “改成汇编”")).toContain("任务已暂停");
    expect(alertText("没听清，请再说一遍")).toBe("没听清，请再说一遍");
  });

  it.each(["done", "failed"] as const)("listens for a follow-up once the person opens the panel of a %s task", (how) => {
    const { source, voice, submitted } = link();
    const over = state([...running, ended[how]]);
    voice.update(over);
    expect(source.listening).toBe(false);
    voice.update(reduce(over, { type: "ui/open" }));
    source.say("now email it", true);
    expect(submitted).toEqual(["now email it"]);
  });

  it("does not listen on its own when a task ends in a panel nobody opened", () => {
    const { source, voice } = link();
    voice.update([...running, ended.done].reduce(reduce, initialState({ defaultView: "panel" })));
    expect(source.listening).toBe(false);
  });

  it("waits for the person to open the panel or click the mic after the end, though the panel was open before it", () => {
    const { source, voice } = link();
    const over = state([...running, { type: "ui/open" }, ended.done]);
    voice.update(over);
    expect([over.focused, source.listening]).toEqual([true, false]);
    voice.update(reduce(over, { type: "ui/open" }));
    expect(source.listening).toBe(true);
  });

  it.each([[prompt], [state([...running, ended.done, { type: "ui/open" }])]])("leaves text the person typed alone, and listens once the box is empty", (open) => {
    const { source, voice } = link();
    voice.update(open);
    const typing = reduce(open, { type: "ui/typed", text: "in colour" });
    voice.update(typing);
    expect(source.listening).toBe(false);
    expect(reduce(typing, { type: "heard", task: "", text: "so anyway", final: false }).draft).toBe("in colour");
    voice.update(reduce(typing, { type: "ui/typed", text: "" }));
    expect(source.listening).toBe(true);
  });

  it("does not listen while a task runs, with the panel open", () => {
    const { source, voice } = link();
    voice.update(state([...running, { type: "ui/open" }]));
    expect(source.listening).toBe(false);
  });

  it("stops listening for a follow-up when the panel goes back to the pill or the mic goes off", () => {
    const open = state([...running, ended.done, { type: "ui/open" }]);
    for (const action of [{ type: "ui/close" }, { type: "ui/toggleMic" }] as const) {
      const { source, voice } = link();
      voice.update(open);
      expect(source.listening).toBe(true);
      voice.update(reduce(open, action));
      expect(source.listening).toBe(false);
    }
  });

  it("does nothing when speech is not available", () => {
    const { source, voice } = link(new FakeSpeech(false));
    voice.update(prompt);
    expect(source.listening).toBe(false);
    expect(voice.available).toBe(false);
  });
});

describe("dictation through the bar", () => {
  it("sends a second spoken sentence as a follow-up of the finished task", () => {
    const sent: AgentCommand[] = [];
    let agent: (event: AgentEvent) => void = () => {};
    const source = new FakeSpeech();
    const voice = new VoiceLink(source, {
      heard: (text) => bar.hear(text),
      submit: (text) => bar.handle({ type: "submit", text }),
    });
    const bar: Controller = new Controller({
      transport: { send: (command) => void sent.push(command), onEvent: (handler) => { agent = handler; return () => {}; } },
      render: (shown) => voice.update(shown),
      clock: () => 0,
      newTaskId: () => "t1",
      openPane: () => {},
    });
    bar.toggle();
    source.say("open the calculator", true);
    agent({ type: "done", task: "t1", summary: "It is open", steps: 1 });
    bar.toggle();
    source.say("now multiply twelve by seven", true);
    bar.dispose();
    expect(sent).toMatchObject([
      { type: "start", task: "t1", text: "open the calculator" },
      { type: "set_mode", mode: "act" },
      { type: "follow_up", task: "t1", text: "now multiply twelve by seven" },
    ]);
  });
});

describe("tooShortToRun", () => {
  it("holds one word, or two characters or fewer of Chinese, Japanese or Korean", () => {
    for (const text of ["英语", "英语。", "Stop", "  export. ", "关机", "はい", "네"]) expect([text, tooShortToRun(text)]).toEqual([text, true]);
  });

  it("runs two words or more, or three characters or more", () => {
    for (const text of ["Open Safari", "下一步", "打开QQ", "打开备忘录。", "open notes", "メールを開く"]) {
      expect([text, tooShortToRun(text)]).toEqual([text, false]);
    }
  });
});

describe("speechLocale", () => {
  it("listens in the system's locale on Automatic, as before", () => {
    expect(speechLocale("auto", "zh-TW")).toBe("zh-TW");
    expect(speechLocale(undefined, "en-GB")).toBe("en-GB");
  });

  it("listens in the picked language, with the system's region when the system speaks it", () => {
    expect(speechLocale("en", "en-GB")).toBe("en-GB");
    expect(speechLocale("en", "zh-CN")).toBe("en-US");
    expect(speechLocale("fr", "fr-CA")).toBe("fr-CA");
    expect(speechLocale("ja", "en-US")).toBe("ja-JP");
  });

  it("listens for Simplified Chinese when it is picked, whatever the system's Chinese", () => {
    expect(speechLocale("zh-CN", "zh-TW")).toBe("zh-CN");
    expect(speechLocale("zh-CN", "en-US")).toBe("zh-CN");
  });
});

describe("WebSpeechSource", () => {
  it("listens in the locale given when it starts, not when it was made", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    const made: { lang: string }[] = [];
    class Recognition {
      lang = "";
      continuous = true;
      interimResults = false;
      onresult = null;
      onend = null;
      constructor() {
        made.push(this);
      }
      start() {}
      stop() {}
    }
    let locale = "en-US";
    const source = new WebSpeechSource({ webkitSpeechRecognition: Recognition }, () => locale);
    locale = "zh-CN";
    source.start(() => {});
    expect(made[0]?.lang).toBe("zh-CN");
  });


  it("tells what the recognizer hears before it has words, and that it is deaf after an error", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    type Events = Record<"onaudiostart" | "onsoundstart" | "onsoundend" | "onspeechstart" | "onspeechend", () => void> & { onerror: (event: { error: string }) => void };
    const made: Events[] = [];
    class Recognition {
      constructor() {
        made.push(this as unknown as Events);
      }
      start(): void {}
      stop(): void {}
    }
    const heard: (boolean | null)[] = [];
    new WebSpeechSource({ webkitSpeechRecognition: Recognition }).start(() => {}, undefined, (on) => heard.push(on));
    const recognizer = made[0] as Events;
    for (const event of ["onaudiostart", "onsoundstart", "onsoundend", "onspeechstart", "onspeechend"] as const) recognizer[event]();
    recognizer.onerror({ error: "no-speech" });
    expect(heard.at(-1)).toBe(false);
    recognizer.onerror({ error: "network" });
    expect(heard).toEqual([false, true, false, true, false, null]);
  });

  it("is unavailable where the web view has no speech recognition", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    expect(new WebSpeechSource({}).available).toBe(false);
  });

  it("joins the results into one line and reports when it is final", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    let instance: { onresult: (e: unknown) => void } | null = null;
    class Recognition {
      continuous = true;
      interimResults = false;
      lang = "";
      onresult: ((e: unknown) => void) | null = null;
      onend = null;
      constructor() {
        instance = this as never;
      }
      start() {}
      stop() {}
    }
    const source = new WebSpeechSource({ webkitSpeechRecognition: Recognition });
    const seen: [string, boolean][] = [];
    source.start((text, final) => seen.push([text, final]));
    const results = [{ isFinal: false, 0: { transcript: "export " } }, { isFinal: true, 0: { transcript: "this" } }];
    (instance as unknown as { onresult: (e: unknown) => void }).onresult({ resultIndex: 0, results });
    expect(seen).toEqual([["export this", true]]);
    results.push({ isFinal: false, 0: { transcript: "next" } });
    (instance as unknown as { onresult: (e: unknown) => void }).onresult({ resultIndex: 2, results });
    expect(seen.at(-1)).toEqual(["next", false]);
    source.stop();
    (instance as unknown as { onresult: (e: unknown) => void }).onresult({ resultIndex: 0, results });
    expect(seen).toEqual([["export this", true], ["next", false]]);
  });
});

class FakeShell {
  calls: [string, Record<string, unknown> | undefined][] = [];
  handlers = new Map<string, (payload: unknown) => void>();
  status: unknown = { available: true, reason: null };
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown> {
    this.calls.push([command, args]);
    return Promise.resolve(command === "voice_status" ? this.status : null);
  }
  listen(event: string, handler: (payload: unknown) => void): () => void {
    this.handlers.set(event, handler);
    return () => this.handlers.delete(event);
  }
  emit(event: string, payload: unknown): void {
    this.handlers.get(event)?.(payload);
  }
}

describe("NativeSpeechSource", () => {
  it("says so when the app cannot start listening, unless it was stopped meanwhile", async () => {
    const refusing: VoiceShell = { invoke: async (command) => { if (command === "voice_start") throw new Error("no"); }, listen: () => () => {} };
    const source = new NativeSpeechSource(refusing, { available: true, reason: null }, "en-US");
    const ended: string[] = [];
    source.start(() => {}, (reason) => ended.push(reason));
    source.stop();
    await new Promise((done) => setTimeout(done, 0));
    expect([ended, source.stopped]).toEqual([[], null]);
    source.start(() => {}, (reason) => ended.push(reason));
    await new Promise((done) => setTimeout(done, 0));
    expect(ended).toEqual(["Dictation did not start. Turn the mic off and on to try again. You can type instead."]);
    expect([source.stopped, source.available]).toEqual([ended[0], true]);
    source.start(() => {});
    await new Promise((done) => setTimeout(done, 0));
    expect(source.stopped).toBe(ended[0]);
  });

  it("asks the app to listen in the bar's language and passes on what it hears", async () => {
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "zh-CN");
    const seen: [string, boolean][] = [];
    source.start((text, final) => seen.push([text, final]));
    shell.emit("voice-text", { text: "打开备忘录", final: false });
    shell.emit("voice-text", { text: "打开备忘录。", final: true });
    expect(shell.calls).toEqual([["voice_start", { locale: "zh-CN" }]]);
    expect(seen).toEqual([["打开备忘录", false], ["打开备忘录。", true]]);
  });

  it("listens in My language as it is when listening starts", async () => {
    const { NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    let locale = "en-US";
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, () => locale);
    locale = "zh-CN";
    source.start(() => {});
    expect(shell.calls).toEqual([["voice_start", { locale: "zh-CN" }]]);
  });

  it("says when the app refuses to listen in My language, and asks again once the language changes", async () => {
    const { NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    const refused = "macOS has no speech recognition for xx-XX. Type instead.";
    shell.invoke = (command: string, args?: Record<string, unknown>) => {
      shell.calls.push([command, args]);
      if (command === "voice_start" && args?.["locale"] === "xx-XX") return Promise.reject(refused);
      return Promise.resolve(command === "voice_status" ? { available: true, reason: null } : null);
    };
    let locale = "xx-XX";
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, () => locale);
    const ended: string[] = [];
    source.start(() => {}, (reason) => ended.push(reason));
    await new Promise((resolve) => setTimeout(resolve, 0));
    const notStarted = "Dictation did not start. Turn the mic off and on to try again. You can type instead.";
    expect(ended).toEqual([notStarted]);
    expect(source.stopped).toBe(notStarted);
    locale = "en-US";
    await source.refresh();
    expect([source.available, source.stopped]).toEqual([true, null]);
    expect(shell.calls.at(-1)).toEqual(["voice_status", { locale: "en-US" }]);
  });

  it("stops the app listening and hears nothing after", async () => {
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "en-US");
    const seen: string[] = [];
    source.start((text) => seen.push(text));
    source.stop();
    shell.emit("voice-text", { text: "late", final: true });
    expect(shell.calls.map(([command]) => command)).toEqual(["voice_start", "voice_stop"]);
    expect(seen).toEqual([]);
    source.stop();
    expect(shell.calls).toHaveLength(2);
  });

  it("after a lasting stop, turns voice off, says why and tells the bar", async () => {
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "zh-CN");
    const ended: string[] = [];
    const voice = new VoiceLink(source, { heard: () => {}, submit: () => {}, ended: (why) => ended.push(why) });
    voice.update(prompt);
    const why = "Dictation is off on this Mac. Turn it on in System Settings → Keyboard → Dictation, then reopen openSkydive. You can type instead.";
    shell.emit("voice-ended", { reason: why, kind: "lasting" });
    expect(ended).toEqual([why]);
    expect([source.available, source.reason, source.stopped]).toEqual([false, why, why]);
    expect(shell.calls.map(([command]) => command)).toEqual(["voice_start", "voice_stop"]);
    voice.update(promptMicOff);
    voice.update(prompt);
    expect(shell.calls.map(([command]) => command)).toEqual(["voice_start", "voice_stop"]);
  });

  it("passes on what the microphone hears, until it is stopped", async () => {
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "en-US");
    const heard: (boolean | null)[] = [];
    source.start(() => {}, undefined, (on) => heard.push(on));
    for (const on of [false, true, false]) shell.emit("voice-sound", on);
    source.stop();
    shell.emit("voice-sound", true);
    expect(heard).toEqual([false, true, false]);
  });

  it("after a passing stop, keeps the mic, says why, and tries again only when asked", async () => {
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "en-US");
    const ended: string[] = [];
    const voice = new VoiceLink(source, { heard: () => {}, submit: () => {}, ended: (why) => ended.push(why) });
    const commands = (): string[] => shell.calls.map(([command]) => command);
    voice.update(prompt);
    const why = "No microphone was found. Turn the mic off and on, or reopen the bar, to try again. You can type instead.";
    shell.emit("voice-ended", { reason: why, kind: "passing" });
    expect(ended).toEqual([why]);
    expect([source.available, source.reason, source.stopped]).toEqual([true, null, why]);
    // Redrawing the same prompt does not start again by itself.
    voice.update(prompt);
    expect(commands()).toEqual(["voice_start", "voice_stop"]);
    // Turning the mic off and on asks the app again, which checks the microphone afresh.
    voice.update(promptMicOff);
    voice.update(prompt);
    expect(commands()).toEqual(["voice_start", "voice_stop", "voice_start"]);
    expect(source.stopped).toBeNull();
    const heard: string[] = [];
    source.start((text) => heard.push(text));
    shell.emit("voice-text", { text: "open notes", final: true });
    expect(heard).toEqual(["open notes"]);
  });

  it("takes a stop without a known kind as lasting", async () => {
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "en-US");
    source.start(() => {});
    shell.emit("voice-ended", { reason: "Something else." });
    expect([source.available, source.reason]).toEqual([false, "Something else."]);
  });

  it("finishes a spoken sentence into the task entry through VoiceLink", async () => {
    const shell = new FakeShell();
    const { voice, submitted } = link(new NativeSpeechSource(shell, { available: true, reason: null }, "en-US") as never);
    voice.update(prompt);
    shell.emit("voice-text", { text: "open notes", final: true });
    expect(submitted).toEqual(["open notes"]);
  });
});

describe("speechSourceFor", () => {
  it("uses the app's own listener on macOS and says why it is off", async () => {
    const { speechSourceFor, NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    shell.status = { available: false, reason: "Speech recognition for xx does not run on this Mac." };
    const source = await speechSourceFor("mac", shell, "xx", () => textIn("en").dictation);
    expect(source).toBeInstanceOf(NativeSpeechSource);
    expect(source.available).toBe(false);
    expect(source.reason).toBe("Speech recognition for xx does not run on this Mac.");
    expect(shell.calls).toEqual([["voice_status", { locale: "xx" }]]);
  });

  it("says that dictation is off when macOS does not answer", async () => {
    const { speechSourceFor } = await import("../src/ui/voice");
    const silent: VoiceShell = { invoke: async () => { throw new Error("no answer"); }, listen: () => () => {} };
    const source = await speechSourceFor("mac", silent, "en-US", () => textIn("en").dictation);
    expect([source.available, source.reason]).toEqual([false, "Error: no answer"]);
  });

  it.each([["windows", false], ["linux", true]])("offers dictation again after a network error, but not in WebView2 (%s)", async (platform, offers) => {
    const { speechSourceFor } = await import("../src/ui/voice");
    let made: { onerror?: (event: { error: string }) => void } = {};
    vi.stubGlobal("window", { webkitSpeechRecognition: class { onerror?: (event: { error: string }) => void; constructor() { made = this; } start(): void {} stop(): void {} } });
    const source = await speechSourceFor(platform, new FakeShell(), "en-US", () => textIn("en").dictation);
    source.start(() => {}, () => {});
    made.onerror?.({ error: "network" });
    source.stop();
    vi.unstubAllGlobals();
    expect(source.available).toBe(offers);
  });

  it("keeps the webview's recognition on Windows and Linux", async () => {
    const { speechSourceFor, WebSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    expect(await speechSourceFor("windows", shell, "en-US", () => textIn("en").dictation)).toBeInstanceOf(WebSpeechSource);
    expect(await speechSourceFor("linux", shell, "en-US", () => textIn("en").dictation)).toBeInstanceOf(WebSpeechSource);
    expect(shell.calls).toEqual([]);
  });
});

it("offers an unapplied spoken edit for review without resuming or replacing typed words", () => {
  const paused = state([
    { type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" },
    { type: "ui/open" }, { type: "ui/submit", task: "t1", text: "写一段程序", at: 0 },
    { type: "paused", task: "t1", reason: "Holding…", resumable: true },
  ]);
  const lost = { type: "voice_intent", intent: "pause", done: true, heard: "改成汇编", text: "", note: "没听清，任务已暂停，请再说一遍" } as const;
  const notified = reduce(paused, { type: "voice_alert", text: `${lost.note}: “${lost.heard}”` });
  expect(reduce(paused, lost).draft).toBe("");
  expect(reduce(notified, lost)).toMatchObject({ phase: "paused", draft: "改成汇编", typed: true });
  expect(reduce({ ...notified, draft: "改成 Java", typed: true }, lost).draft).toBe("改成 Java");
  expect(reduce(paused, { ...lost, note: "" }).draft).toBe("");
  expect(reduce({ ...notified, phase: "done" }, lost).draft).toBe("");
  expect(reduce({ ...notified, fromAgent: true }, lost).draft).toBe("");
  expect(reduce({ ...notified, steering: { text: "pending", state: "sending", after: null } }, lost).draft).toBe("");
  expect(reduce(notified, { ...lost, heard: "别的指令" }).draft).toBe("");
});

it.each([
  "已识别，但连接中断，未执行。请核对或重说。",
  "已识别，但指令解析超时，未执行。请核对或重说。",
  "Speech recognized but connection lost. Nothing ran. Review or repeat the instruction.",
  "Speech recognized but intent timed out. Nothing ran. Review or repeat the instruction.",
])("uses the existing pause draft once for Qwen recovery (%s)", (note) => {
  const paused = state([
    { type: "live_voice", voice_provider: "qwen", on: true, connected: false, spent_usd: 0, reason: "" },
    { type: "ui/open" }, { type: "ui/submit", task: "t1", text: "写一段程序", at: 0 },
    { type: "paused", task: "t1", reason: "Holding…", resumable: true },
    { type: "voice_alert", text: `${note}: “改成汇编”` },
  ]);
  const lost = { type: "voice_intent", intent: "pause", done: true, heard: "改成汇编", text: "", note } as const;
  expect(reduce(reduce(paused, lost), lost)).toMatchObject({ phase: "paused", draft: "改成汇编", typed: true });
  expect(reduce({ ...paused, draft: "已有文字", typed: true }, lost).draft).toBe("已有文字");
  expect(reduce(paused, { ...lost, heard: "另一条指令" }).draft).toBe("");
  expect(reduce({ ...paused, phase: "done" }, lost).draft).toBe("");
});
