import { describe, expect, it, vi } from "vitest";
import type { AgentCommand, AgentEvent, VoiceProvider } from "../src/core/protocol";
import { takesDictation, type Preferences } from "../src/core/overlayState";
import { Controller } from "../src/ui/controller";
import { detectLanguage, localVoice, systemSpeaker, type AnswerSpeaker, type SpeechUtterance, type SpeechVoice } from "../src/ui/speak";
import { routeShortcut } from "../src/core/shortcutRouter";
import { windowEffects } from "../src/core/windowEffects";
import type { AgentTransport, EventListener } from "../src/transport/transport";

class RecordingTransport implements AgentTransport {
  sent: AgentCommand[] = [];
  private listener: EventListener = () => {};
  send(command: AgentCommand): void {
    this.sent.push(command);
  }
  onEvent(listener: EventListener): () => void {
    this.listener = listener;
    return () => {};
  }
  deliver(event: AgentEvent): void {
    this.listener(event);
  }
}

class RecordingSpeaker implements AnswerSpeaker {
  said: [string, string][] = [];
  stops = 0;
  private onEnd: (() => void) | null = null;
  speak(text: string, lang: string, onEnd: () => void): boolean {
    this.said.push([text, lang]);
    this.onEnd = onEnd;
    return true;
  }
  finish(): void {
    this.onEnd?.();
  }
  stop(): void {
    this.stops++;
  }
}

function bar(preferences: Preferences = {}, extra: { speakLanguage?: () => string | undefined; voiceOnOpen?: () => Promise<VoiceProvider | null> } = {}) {
  let now = 1_000;
  const transport = new RecordingTransport();
  const speaker = new RecordingSpeaker();
  const controller = new Controller({
    transport,
    render: () => {},
    clock: () => now,
    newTaskId: () => "t1",
    openPane: () => {},
    preferences,
    speaker,
    ...extra,
  });
  controller.handle({ type: "open" });
  controller.handle({ type: "submit", text: "Export this report" });
  return { transport, speaker, controller, setNow: (v: number) => { now = v; } };
}

const done: AgentEvent = { type: "done", task: "t1", summary: "Exported the report.", steps: 3 };
const question: AgentEvent = { type: "confirm", task: "t1", id: "c1", question: "Send the reply?", allow: "Send" };

describe("speaking answers aloud (#72)", () => {
  it("reads the final answer and each question when the setting is on", () => {
    const { transport, speaker } = bar({ speakAnswers: true });
    transport.deliver(question);
    expect(speaker.said).toEqual([["Send the reply?", "en"]]);
    transport.deliver(done);
    expect(speaker.said).toEqual([
      ["Send the reply?", "en"],
      ["Exported the report.", "en"],
    ]);
  });

  it("says nothing with the setting off, which is the default", () => {
    const { transport, speaker } = bar();
    transport.deliver(question);
    transport.deliver(done);
    expect(speaker.said).toEqual([]);
  });

  it("says nothing in Private mode", () => {
    const { transport, speaker } = bar({ speakAnswers: true, sharing: { kind: "app", app: "Mail" } });
    transport.deliver(question);
    transport.deliver(done);
    expect(speaker.said).toEqual([]);
  });

  it("does not read over Cloud voice, which says them itself", () => {
    const { transport, speaker } = bar({ speakAnswers: true });
    transport.deliver({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
    transport.deliver(done);
    expect(speaker.said).toEqual([]);
  });

  it("ignores a stale task's ending", () => {
    const { transport, speaker } = bar({ speakAnswers: true });
    transport.deliver({ ...done, task: "old" });
    expect(speaker.said).toEqual([]);
  });

  it("stops reading on Stop, on closing the bar, when the question is answered, and on dismiss", () => {
    const stopped = bar({ speakAnswers: true });
    stopped.transport.deliver(done);
    stopped.controller.handle({ type: "stop" });
    expect(stopped.speaker.stops).toBe(1);

    const closed = bar({ speakAnswers: true });
    closed.transport.deliver(done);
    closed.controller.handle({ type: "close" }); // Esc in the panel
    expect(closed.speaker.stops).toBe(1);

    const answered = bar({ speakAnswers: true });
    answered.transport.deliver(question);
    answered.controller.handle({ type: "answer", allow: false });
    expect(answered.speaker.stops).toBe(1);

    const dismissed = bar({ speakAnswers: true });
    dismissed.transport.deliver(done);
    expect(dismissed.controller.current.speaking).toBe(true);
    dismissed.controller.handle({ type: "dismiss" });
    expect(dismissed.speaker.stops).toBe(1);
    expect(dismissed.controller.current.speaking).toBe(false);
  });

  it("the stop shortcut stops the final answer's reading after the task, and the answer stays", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    transport.deliver(done);
    expect(controller.current.phase).toBe("done");
    expect(controller.current.speaking).toBe(true);
    const intent = routeShortcut("stop", controller.current);
    expect(intent).toEqual({ type: "stop" });
    if (intent !== null) controller.handle(intent);
    expect(speaker.stops).toBe(1);
    expect(controller.current.speaking).toBe(false);
    expect(controller.current.phase).toBe("done"); // stopped reading, not dismissed
    expect(routeShortcut("stop", controller.current)).toBeNull();
  });

  it("Esc stays held while the answer is read, and is let go when the reading ends", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    const running = controller.current;
    transport.deliver(done);
    const reading = controller.current;
    expect(windowEffects(running, reading)).not.toContainEqual({ type: "escape", on: false });
    speaker.finish();
    expect(controller.current.speaking).toBe(false);
    expect(windowEffects(reading, controller.current)).toContainEqual({ type: "escape", on: false });
  });

  it("a new request is not read over", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    transport.deliver(done);
    controller.handle({ type: "submit", text: "Now the next one" });
    expect(speaker.stops).toBe(1);
    expect(controller.current.speaking).toBe(false);
  });

  it("stops reading when the setting is turned off", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    transport.deliver(done);
    controller.handle({ type: "setPreferences", chosen: { sharing: { kind: "all" }, speakAnswers: false } });
    expect(speaker.stops).toBe(1);
  });
});

  it("takes no dictation while reading, nor for half a second after, with dictation on", () => {
    const { transport, speaker, controller, setNow } = bar({ speakAnswers: true, keepListening: true, micOn: true });
    transport.deliver(done);
    expect(controller.current.speaking).toBe(true);
    expect(takesDictation(controller.current)).toBe(false);
    controller.hear("Exported the report.");
    expect(controller.current.draft).not.toContain("Exported");
    speaker.finish();
    controller.hear("Exported the report.");
    expect(controller.current.draft).not.toContain("Exported");
    setNow(1_600);
    controller.hear("Next please");
    expect(controller.current.draft).toContain("Next please");
  });

  it("does not read aloud while Cloud voice is on, even with its sound off", () => {
    const { transport, speaker } = bar({ speakAnswers: true, voiceSound: false });
    transport.deliver({ type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" });
    transport.deliver(done);
    expect(speaker.said).toEqual([]);
  });

  it("stops the audio when a new task resets speaking, and one Esc silences only the reading", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    transport.deliver(question);
    expect(controller.current.speaking).toBe(true);
    controller.handle({ type: "stopReading" });
    expect(speaker.stops).toBeGreaterThan(0);
    expect(controller.current.speaking).toBe(false);
    expect(controller.current.phase).toBe("confirm"); // task not stopped
    transport.deliver(done);
    const before = speaker.stops;
    controller.handle({ type: "newTask" });
    expect(controller.current.speaking).toBe(false);
    expect(speaker.stops).toBeGreaterThan(before);
  });

  it("an empty summary clears speaking", () => {
    const { transport, controller } = bar({ speakAnswers: true });
    transport.deliver(question);
    expect(controller.current.speaking).toBe(true);
    transport.deliver({ type: "done", task: "t1", summary: "", steps: 1 });
    expect(controller.current.speaking).toBe(false);
  });

  it("follows My language, else the language of the text", () => {
    const mine = bar({ speakAnswers: true }, { speakLanguage: () => "de" });
    mine.transport.deliver(done);
    expect(mine.speaker.said).toEqual([["Exported the report.", "de"]]);
    const auto = bar({ speakAnswers: true });
    auto.transport.deliver({ type: "done", task: "t1", summary: "Der Bericht ist fertig und die Datei wurde gespeichert.", steps: 1 });
    expect(auto.speaker.said[0]?.[1]).toBe("de");
    expect(detectLanguage("报告已经导出。", "en")).toBe("zh-CN");
  });

describe("the system speaker", () => {
  const voice = (lang: string, localService: boolean, isDefault = false): SpeechVoice => ({ lang, localService, default: isDefault });
  const utterance = (text: string): SpeechUtterance => ({ text, lang: "", voice: null, onend: null, onerror: null });

  it("reads only with a local voice for the language, never a network one", () => {
    const calls: string[] = [];
    const speaker = systemSpeaker(
      {
        speak: (said) => calls.push(`speak ${said.lang} ${said.voice?.lang} local=${said.voice?.localService} ${said.text}`),
        cancel: () => calls.push("cancel"),
        getVoices: () => [voice("zh-CN", false, true), voice("en-US", true), voice("zh-TW", true)],
      },
      utterance,
    );
    expect(speaker.speak("  完成。  ", "zh-CN", () => {})).toBe(true);
    speaker.stop();
    expect(calls).toEqual(["cancel", "speak zh-CN zh-TW local=true 完成。", "cancel"]);
  });

  it("stays silent when no local voice matches, however many network voices there are", () => {
    const calls: string[] = [];
    const speaker = systemSpeaker(
      {
        speak: () => calls.push("speak"),
        cancel: () => calls.push("cancel"),
        getVoices: () => [voice("zh-CN", false), voice("en-US", true)],
      },
      utterance,
    );
    expect(speaker.speak("完成。", "zh-CN", () => {})).toBe(false);
    expect(calls).toEqual([]);
  });

  it("picks an exact local tag over the same language, and the default among equals", () => {
    const voices = [voice("en-GB", true, true), voice("en_US", true), voice("en-US", true, true)];
    expect(localVoice(voices, "en-US")).toBe(voices[2]);
    expect(localVoice([voice("fr-FR", false)], "fr")).toBeNull();
    expect(localVoice([], "en")).toBeNull();
  });

  it("waits for voiceschanged when the first getVoices is empty (macOS)", () => {
    const calls: string[] = [];
    let voices: SpeechVoice[] = [];
    let listener: (() => void) | null = null;
    const speaker = systemSpeaker({
      speak: (said) => calls.push(`speak ${said.voice?.lang}`),
      cancel: () => calls.push("cancel"),
      getVoices: () => voices,
      addEventListener: (_t, l) => { listener = l; },
      removeEventListener: () => {},
    }, utterance);
    let ended = false;
    expect(speaker.speak("Done.", "en", () => { ended = true; })).toBe(true);
    expect(calls).toEqual([]);
    voices = [voice("en-US", true)];
    (listener as (() => void) | null)?.();
    expect(calls).toEqual(["cancel", "speak en-US"]);
    expect(ended).toBe(false);
  });

  it("does nothing where the webview has no speech synthesis, or for empty text", () => {
    const speaker = systemSpeaker(undefined, utterance);
    expect(speaker.speak("Done.", "en", () => {})).toBe(false);
    expect(() => speaker.stop()).not.toThrow();
    const calls: string[] = [];
    const empty = systemSpeaker(
      { speak: () => calls.push("speak"), cancel: () => calls.push("cancel"), getVoices: () => [voice("en", true)] },
      utterance,
    );
    expect(empty.speak("  ", "en", () => {})).toBe(false);
    expect(calls).toEqual([]);
  });

  it("gives up after about 2 s when voices never arrive, ending once and removing its listener", () => {
    vi.useFakeTimers();
    try {
      let listener: (() => void) | null = null;
      let removed = 0;
      const speaker = systemSpeaker({
        speak: () => {},
        cancel: () => {},
        getVoices: () => [],
        addEventListener: (_t, l) => { listener = l; },
        removeEventListener: () => { removed++; },
      }, utterance);
      let ended = 0;
      expect(speaker.speak("Done.", "en", () => { ended++; })).toBe(true);
      expect(listener).not.toBeNull();
      vi.advanceTimersByTime(2000);
      expect(ended).toBe(1);
      expect(removed).toBe(1);
      (listener as (() => void) | null)?.();
      expect(ended).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops an earlier wait when a second speak starts, so only the second text can be read", () => {
    const calls: string[] = [];
    let voices: SpeechVoice[] = [];
    const listeners = new Set<() => void>();
    const speaker = systemSpeaker({
      speak: (said) => calls.push(`speak ${said.text}`),
      cancel: () => calls.push("cancel"),
      getVoices: () => voices,
      addEventListener: (_t, l) => { listeners.add(l); },
      removeEventListener: (_t, l) => { listeners.delete(l); },
    }, utterance);
    let firstEnded = 0;
    let secondEnded = 0;
    expect(speaker.speak("First.", "en", () => { firstEnded++; })).toBe(true);
    expect(speaker.speak("Second.", "en", () => { secondEnded++; })).toBe(true);
    expect(firstEnded).toBe(1);
    expect(listeners.size).toBe(2);
    speaker.stop();
    expect(secondEnded).toBe(1);
    expect(listeners.size).toBe(1);
    voices = [voice("en-US", true)];
    for (const listener of listeners) listener();
    expect(calls.filter((call) => call.startsWith("speak"))).toEqual([]);
  });

  it("stops an earlier reading when asked to speak empty text", () => {
    const calls: string[] = [];
    let said: SpeechUtterance | null = null;
    const speaker = systemSpeaker(
      {
        speak: (utterance) => { said = utterance; calls.push(`speak ${utterance.text}`); },
        cancel: () => calls.push("cancel"),
        getVoices: () => [voice("en", true)],
      },
      utterance,
    );
    let ended = 0;
    expect(speaker.speak("First.", "en", () => { ended++; })).toBe(true);
    expect(said).not.toBeNull();
    expect(speaker.speak("   ", "en", () => {})).toBe(false);
    expect(calls).toEqual(["cancel", "speak First.", "cancel"]);
    expect(ended).toBe(1);
  });
});

describe("language detection for speak answers", () => {
  it("reads an English answer with 'as a' as English, also when the app is in Chinese", () => {
    expect(detectLanguage("Saved the report as a PDF", "en")).toBe("en");
    expect(detectLanguage("Saved the report as a PDF", "zh-CN")).toBe("en");
    expect(detectLanguage("as a", "en")).toBe("en");
  });

  it("still detects Portuguese without the short words", () => {
    expect(detectLanguage("O relatório foi concluído", "en")).toBe("pt");
  });

  it("reads short English answers as English under a Chinese interface", () => {
    expect(detectLanguage("Saved the report", "zh-CN")).toBe("en");
    expect(detectLanguage("Done.", "zh-CN")).toBe("en");
  });
});

describe("speak answers with Cloud voice", () => {
  it("stops a reading when Cloud voice is turned on", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    transport.deliver(done);
    expect(controller.current.speaking).toBe(true);
    controller.handle({ type: "toggleLiveVoice", provider: "gemini" });
    expect(speaker.stops).toBe(1);
    expect(controller.current.speaking).toBe(false);
  });

  it("does not read an answer while Cloud voice is opening", () => {
    const { transport, speaker, controller } = bar({ speakAnswers: true });
    transport.deliver(done);
    expect(speaker.said.length).toBe(1);
    controller.handle({ type: "toggleLiveVoice", provider: "gemini" });
    expect(controller.current.liveVoice.opening).toBe("gemini");
    transport.deliver(done);
    expect(speaker.said.length).toBe(1);
  });

  it("stops a reading and starts the bar's Cloud voice when the panel opens during it", async () => {
    let starts = 0;
    const { transport, speaker, controller } = bar(
      { speakAnswers: true, talkRead: true },
      { voiceOnOpen: async () => (starts++ === 0 ? null : "gemini") },
    );
    await Promise.resolve();
    transport.deliver(done);
    expect(controller.current.speaking).toBe(true);
    controller.handle({ type: "open" });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(speaker.stops).toBe(1);
    expect(controller.current.speaking).toBe(false);
    expect(controller.current.liveVoice.opening).toBe("gemini");
  });
});
