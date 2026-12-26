import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce } from "../src/core/overlayState";
import { textIn } from "../src/i18n";
import { watchSound } from "../src/ui/speechConnection";
import { VoiceLink, WebSpeechSource } from "../src/ui/voice";

const TEXT = textIn("en").dictation;
/** WebView2 is refused this soon after a start, and is through when it was not (measured on Windows 11). */
const REFUSED_MS = 140;
const THROUGH_MS = 700;
const RETRY_MS = 50;

let engine: Engine;
let starts: number;
let startFails: boolean;
class Engine {
  continuous = false;
  onstart: (() => void) | null = null;
  onresult: ((event: unknown) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  onspeechstart: (() => void) | null = null;
  constructor() {
    engine = this;
  }
  start(): void {
    if (startFails) throw new Error("InvalidStateError");
    starts++;
    this.onstart?.();
  }
  stop(): void {}
}

/** The microphone beside the recognizer: when it first heard sound, or null. */
let soundAt: number | null;
let watching: number;
const watch = () => {
  watching++;
  return { firstSound: () => soundAt, stop: () => void watching-- };
};

let source: WebSpeechSource;
let voice: VoiceLink;
let submitted: string[];
const open = reduce(initialState(), { type: "ui/open" });

const refused = (times: number): void => {
  for (let n = 0; n < times; n++) {
    vi.advanceTimersByTime(REFUSED_MS);
    engine.onerror?.({ error: "network" });
    engine.onend?.();
    vi.advanceTimersByTime(RETRY_MS);
  }
};
const hears = (text: string, index = 0): void => {
  const earlier = Array.from({ length: index }, () => ({ isFinal: true, 0: { transcript: "" } }));
  engine.onresult?.({ resultIndex: index, results: [...earlier, { isFinal: true, 0: { transcript: text } }] });
};
const hearsPart = (text: string): void => engine.onresult?.({ resultIndex: 0, results: [{ isFinal: false, 0: { transcript: text } }] });
const loses = (): void => {
  engine.onerror?.({ error: "network" });
  engine.onend?.();
};
const through = (): void => void vi.advanceTimersByTime(THROUGH_MS);
const quiet = (): void => void vi.advanceTimersByTime(1500);

beforeEach(() => {
  vi.useFakeTimers();
  [starts, startFails, soundAt, watching, submitted] = [0, false, null, 0, []];
  source = new WebSpeechSource({ SpeechRecognition: Engine }, "en-US", true, () => "en", watch);
  voice = new VoiceLink(source, { heard: () => {}, submit: (text) => void submitted.push(text) });
  voice.update(open);
});
afterEach(() => void vi.useRealTimers());

describe("dictation in WebView2, whose speech service refuses most connections", () => {
  it("tries again at once until the service takes it, and says meanwhile that it does not listen yet", () => {
    refused(9);
    expect([starts, source.stopped, source.available]).toEqual([10, TEXT.connecting, true]);
    vi.advanceTimersByTime(THROUGH_MS);
    expect(source.stopped).toBeNull();
    hears("Open Notepad please");
    quiet();
    expect(submitted).toEqual(["Open Notepad please"]);
  });

  it("gives up after 20 refusals in a row, and tries anew when the person asks", () => {
    refused(30);
    expect([starts, source.available, watching]).toEqual([20, true, 0]);
    expect(source.stopped).toContain(TEXT.errors.network);
    voice.update(initialState());
    voice.update(open);
    expect(starts).toBe(21);
  });

  it("counts refusals from zero after it was through", () => {
    refused(15);
    vi.advanceTimersByTime(THROUGH_MS);
    engine.onend?.();
    refused(15);
    expect(source.stopped).toBe(TEXT.connecting);
  });

  it("begins anew after the bar was closed: the whole number of tries, each at once", () => {
    vi.advanceTimersByTime(THROUGH_MS);
    voice.update(initialState());
    voice.update(open);
    refused(19);
    expect([starts, source.stopped]).toEqual([21, TEXT.connecting]);
    refused(1);
    expect(source.stopped).toContain(TEXT.errors.network);
  });

  it("says that it tries again when a connection that it had is lost", () => {
    vi.advanceTimersByTime(THROUGH_MS);
    refused(1);
    expect([starts, source.stopped]).toEqual([1, expect.stringContaining("trying again")]);
  });

  it("stops after three failures of the microphone, which no new connection helps", () => {
    for (let n = 0; n < 3; n++) {
      engine.onerror?.({ error: "audio-capture" });
      engine.onend?.();
      vi.advanceTimersByTime(3000);
    }
    expect([starts, source.stopped]).toEqual([3, expect.stringContaining(TEXT.errors["audio-capture"])]);
  });

  it("keeps one connection over the pauses of a request", () => {
    vi.advanceTimersByTime(THROUGH_MS);
    hears("Open Calculator and multiply");
    vi.advanceTimersByTime(1000);
    hears("twelve times seven", 1);
    quiet();
    expect([engine.continuous, starts, submitted]).toEqual([true, 1, ["Open Calculator and multiply twelve times seven"]]);
  });

  it("waits longer for the rest while the service does not say that the sound has ended", () => {
    vi.advanceTimersByTime(THROUGH_MS);
    engine.onspeechstart?.();
    hears("Open Calculator and multiply");
    vi.advanceTimersByTime(3900);
    expect(submitted).toEqual([]);
    hears("twelve times seven", 1);
    vi.advanceTimersByTime(4000);
    expect(submitted).toEqual(["Open Calculator and multiply twelve times seven"]);
  });

  it("holds a request whose start was said before the service took it", () => {
    vi.advanceTimersByTime(REFUSED_MS);
    soundAt = Date.now();
    refused(3);
    hears("delete the second note");
    quiet();
    expect(submitted).toEqual([]);
    expect(voice.held).toContain("its start may be missing");
  });

  it("runs a request that began after the service took it", () => {
    refused(3);
    vi.advanceTimersByTime(THROUGH_MS / 2);
    soundAt = Date.now();
    vi.advanceTimersByTime(THROUGH_MS);
    hears("Open Notepad please");
    quiet();
    expect(submitted).toEqual(["Open Notepad please"]);
  });

  it("lets the second microphone go once it is through, and when the person stops", () => {
    expect(watching).toBe(1);
    vi.advanceTimersByTime(THROUGH_MS);
    expect(watching).toBe(0);
    engine.onend?.();
    expect(watching).toBe(1);
    voice.update(initialState());
    expect(watching).toBe(0);
  });

  it.each<[string, () => void]>([
    ["words without a final result were lost with the connection", () => { through(); hearsPart("Open Calculator and multiply"); vi.advanceTimersByTime(1000); loses(); }],
    ["a finished sentence was waiting to run when the connection was lost", () => { through(); hears("Open Calculator and multiply"); vi.advanceTimersByTime(500); loses(); }],
    ["cloud voice gave the microphone back in the middle of a sentence", () => { voice.update(initialState()); voice.update({ ...open, midSentence: true }); }],
    ["the person erased its first words", () => { through(); hearsPart("delete all"); voice.update({ ...open, heard: "delete all", draft: "" }); }],
    ["sound was missed before an earlier connection", () => { vi.advanceTimersByTime(REFUSED_MS); soundAt = Date.now(); refused(1); through(); soundAt = null; loses(); vi.advanceTimersByTime(1000); }],
  ])("holds the rest of a sentence over a quiet refusal when %s", (_, before) => {
    before();
    refused(1);
    through();
    hears("the second note");
    vi.advanceTimersByTime(4100);
    expect(submitted).toEqual([]);
    expect(voice.held).toContain("its start may be missing");
  });

  it("holds a request whose start was said between two connections, also when the second one comes at once", () => {
    through();
    engine.onend?.();
    soundAt = Date.now() - 1;
    through();
    hears("the second note");
    quiet();
    expect([submitted, voice.held]).toEqual([[], expect.stringContaining("its start may be missing")]);
  });

  describe("after a request was held because its start may be missing", () => {
    beforeEach(() => {
      vi.advanceTimersByTime(REFUSED_MS);
      soundAt = Date.now();
      refused(1);
      through();
      hears("Calculator and multiply");
    });

    it.each([
      ["holds the rest of it, said after a pause", 3000, "twelve times seven", []],
      ["holds all of it said again at once, which may as well be the rest", 3000, "Open Calculator and multiply twelve times seven", []],
      ["runs another request that comes later", 4100, "open the second note", ["open the second note"]],
    ])("%s", (_, pause, words, runs) => {
      vi.advanceTimersByTime(pause);
      hearsPart(words);
      vi.advanceTimersByTime(1500);
      hears(words);
      vi.advanceTimersByTime(4100);
      expect([submitted, voice.held !== null]).toEqual([runs, runs.length === 0]);
    });

    it("runs a later request also when words were taken back in between", () => {
      vi.advanceTimersByTime(1000);
      hearsPart("and");
      hearsPart("");
      vi.advanceTimersByTime(30_000);
      hears("open the second note");
      vi.advanceTimersByTime(4100);
      expect(submitted).toEqual(["open the second note"]);
    });

    it("holds every further piece of it", () => {
      for (const piece of ["twelve times seven", "and add five"]) {
        vi.advanceTimersByTime(3000);
        hears(piece);
      }
      vi.advanceTimersByTime(4100);
      expect(submitted).toEqual([]);
    });

    it("forgets it when the bar was closed", () => {
      voice.update(initialState());
      soundAt = null;
      voice.update(open);
      through();
      hears("open the second note");
      quiet();
      expect(submitted).toEqual(["open the second note"]);
    });
  });

  it("holds the rest of a prohibition of which one word was heard", () => {
    vi.advanceTimersByTime(REFUSED_MS);
    soundAt = Date.now();
    refused(1);
    through();
    hears("not");
    vi.advanceTimersByTime(1500);
    hears("delete the note");
    vi.advanceTimersByTime(4100);
    expect(submitted).toEqual([]);
  });

  it("listens as soon as words come, and does not take the end of that connection for a refusal", () => {
    refused(1);
    vi.advanceTimersByTime(400);
    hearsPart("open");
    expect(source.stopped).toBeNull();
    engine.onerror?.({ error: "network" });
    engine.onend?.();
    expect(source.stopped).not.toBe(TEXT.connecting);
  });

  it("does not say that it listens between a late refusal and the next try", () => {
    vi.advanceTimersByTime(THROUGH_MS - 20);
    engine.onerror?.({ error: "network" });
    engine.onend?.();
    vi.advanceTimersByTime(30);
    expect(source.stopped).toBe(TEXT.connecting);
  });

  it("lets the second microphone go when a new run does not start", () => {
    through();
    startFails = true;
    engine.onend?.();
    expect([source.stopped, watching]).toEqual([TEXT.notStarted, 0]);
  });

  it("waits for the rest when a late final result comes together with the next words", () => {
    through();
    engine.onspeechstart?.();
    hearsPart("open Calculator");
    vi.advanceTimersByTime(4200);
    engine.onresult?.({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: "open Calculator" } }, { isFinal: false, 0: { transcript: " and multiply" } }] });
    engine.onresult?.({ resultIndex: 1, results: [{ isFinal: true, 0: { transcript: "open Calculator" } }, { isFinal: true, 0: { transcript: " and multiply" } }] });
    vi.advanceTimersByTime(4100);
    expect(submitted).toEqual(["open Calculator and multiply"]);
  });

  it("keeps the first of two unfinished pieces when only the second one changed", () => {
    const heard: string[] = [];
    source.start((text) => void heard.push(text));
    engine.onresult?.({ resultIndex: 1, results: [{ isFinal: false, 0: { transcript: "open" } }, { isFinal: false, 0: { transcript: " Calculator" } }] });
    expect(heard).toEqual(["open Calculator"]);
  });

  it("takes a final result and the next words from one event without doubling them", () => {
    through();
    engine.onresult?.({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: "open Calculator" } }, { isFinal: false, 0: { transcript: " and" } }] });
    engine.onresult?.({ resultIndex: 1, results: [{ isFinal: true, 0: { transcript: "open Calculator" } }, { isFinal: true, 0: { transcript: " and multiply" } }] });
    vi.advanceTimersByTime(4100);
    expect(submitted).toEqual(["open Calculator and multiply"]);
  });
});

/** The microphone opens `delay` ms after it was asked for, and is loud from then until `until`. */
const microphone = (delay: number, until: number): void => {
  const asked = Date.now();
  const now = (): number => Date.now() - asked;
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: () => new Promise((opens) => setTimeout(() => opens({ getTracks: () => [] }), delay)) } });
  vi.stubGlobal("AudioContext", class {
    currentTime = 1;
    createAnalyser = () => ({ fftSize: 8, getFloatTimeDomainData: (block: Float32Array) => void block.fill(now() < until ? 0.1 : 0) });
    createMediaStreamSource = () => ({ connect: () => {} });
    close = () => Promise.resolve();
  });
};

describe("a request in WebView2 with the microphone watched as in the app", () => {
  afterEach(() => void vi.unstubAllGlobals());

  it.each([
    ["held when its start was said before the microphone opened, after 50 ms", 50, 1500, []],
    ["held when its start was said before the microphone opened, after 300 ms", 300, 1500, []],
    ["held when its start was said before the microphone opened, after 800 ms", 800, 1500, []],
    ["run when the room was quiet", 300, 0, ["open the second note"]],
  ])("is %s", async (_, delay, until, runs) => {
    microphone(delay, until);
    voice.update(initialState());
    source = new WebSpeechSource({ SpeechRecognition: Engine }, "en-US", true, () => "en", watchSound);
    voice = new VoiceLink(source, { heard: () => {}, submit: (text) => void submitted.push(text) });
    voice.update(open);
    await vi.advanceTimersByTimeAsync(REFUSED_MS);
    engine.onerror?.({ error: "network" });
    engine.onend?.();
    await vi.advanceTimersByTimeAsync(RETRY_MS + 1300);
    hears("open the second note");
    await vi.advanceTimersByTimeAsync(4100);
    expect(submitted).toEqual(runs);
  });
});
