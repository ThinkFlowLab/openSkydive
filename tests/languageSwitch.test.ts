import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { shownRequest } from "../src/core/format";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import type { LocalModelStatus } from "../src/settings/api";
import { LOCALES, textIn, type UiLocale } from "../src/i18n";
import { createMascotView } from "../src/ui/mascotView";
import { createView } from "../src/ui/view";
import { VoiceLink, WebSpeechSource } from "../src/ui/voice";
import { createWelcomeView } from "../src/welcome/welcomeView";
import { FakeVoiceSetup } from "./fakeVoiceSetup";
import { FakeWelcomeApi } from "./fakeWelcomeApi";
import { visible } from "./screens";

const flush = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0));
const page = (): HTMLElement => {
  const root = document.createElement("main");
  document.body.replaceChildren(root);
  return root;
};
const PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==";
const sent: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "export it", at: 0 }];
const step: OverlayInput = { type: "step", task: "t1", n: 1, title: "s1", dry: true };
const voice: OverlayInput[] = [
  { type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_listening" },
];

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the bar that is open while the language changes", () => {
  const states: Record<string, OverlayInput[]> = {
    "the empty box": [{ type: "ui/open" }],
    "a task": [...sent, step],
    "a question with a picture": [...sent, step, { type: "confirm", task: "t1", id: "c1", question: "q", allow: "a", preview: PNG }],
    "a follow-up to a stopped task": [...sent, { type: "ui/stop" }, { type: "ui/open", followUp: true }],
    "a result and the star prompt": [...sent, { type: "task_model", task: "t1", model: "m1", brain: false }, { type: "done", task: "t1", summary: "ok", steps: 1 }],
    "cloud voice": [{ type: "ui/open" }, ...voice],
  };

  it.each(Object.entries(states))("says %s as if it had been opened in that language", async (_, inputs) => {
    const drawn = async (...locales: UiLocale[]): Promise<string[]> => {
      localStorage.setItem("openskydive.starPrompt", "2");
      const root = page();
      const show = createView(root, () => {}, () => NO_KEY_LABELS, true, async () => [], undefined, async () => {});
      let state: OverlayState = initialState({ uiLocale: locales[0]! });
      for (const input of inputs) show((state = { ...reduce(state, input), view: "panel" }));
      for (const uiLocale of locales) show({ ...state, uiLocale });
      await flush();
      expect(root.lang).toBe(locales.at(-1));
      return visible(root);
    };
    expect(await drawn("en", "zh-CN")).toEqual(await drawn("zh-CN"));
    expect(await drawn("zh-CN", "en")).toEqual(await drawn("en"));
  });

  it("tells the page's language on the mascot too", () => {
    const root = page();
    const show = createMascotView(root, { invoke: async () => undefined }, () => () => {});
    show(initialState({ uiLocale: "zh-CN" }));
    expect([root.lang, visible(root)]).toEqual(["zh-CN", [`aria-label: ${textIn("zh-CN").bar.mascot.ready}`]]);
  });
});

describe("the setup window that is open while the language changes", () => {
  const zh = textIn("zh-CN").onboarding;
  const CARD = { cloud: ".start-card:nth-of-type(1)", demo: ".start-card:nth-of-type(3)" };
  const NOT_NOW = ".actions button:not(.primary):not([hidden])";
  const heading = (root: HTMLElement): string => root.querySelector("h1")?.textContent ?? "";
  const press = async (root: HTMLElement, selector: string): Promise<void> => {
    root.querySelector<HTMLElement>(selector)!.click();
    await flush();
    await flush();
  };
  const opened = async (set: (api: FakeWelcomeApi) => void): Promise<{ root: HTMLElement; api: FakeWelcomeApi; polls: () => number }> => {
    const root = page();
    const api = new FakeWelcomeApi();
    set(api);
    let polls = 0;
    const every = (): (() => void) => {
      polls += 1;
      return () => void (polls -= 1);
    };
    await createWelcomeView(root, api, { every, after: () => {} });
    await flush();
    return { root, api, polls: () => polls };
  };
  const change = async (api: FakeWelcomeApi): Promise<void> => {
    api.uiLanguage = "zh-CN";
    api.settingsChanged();
    await flush();
  };
  const granted = (api: FakeWelcomeApi): void => void (api.granted = { accessibility: true, screen: true });

  it("is drawn again where nothing can be lost", async () => {
    const { root, api } = await opened(granted);
    await change(api);
    expect([root.lang, heading(root)]).toEqual(["zh-CN", zh.startTitle]);
  });

  it("asks for a permission only once at a time", async () => {
    const { root, api, polls } = await opened((fake) => (fake.keyFound = true));
    await change(api);
    expect([heading(root), polls()]).toEqual([zh.permissionsTitle, 1]);
  });

  it("keeps a form as it was filled in, and takes the language with the next page", async () => {
    const { root, api } = await opened(granted);
    await press(root, CARD.cloud);
    await press(root, "input[name=provider][value=custom]");
    const boxes = [...root.querySelectorAll<HTMLInputElement>("input[type=text]")];
    boxes.forEach((box, i) => (box.value = `typed ${i}`));
    await change(api);
    expect([root.lang, heading(root)]).toEqual(["en", textIn("en").onboarding.connectCloudTitle]);
    expect(boxes.map((box) => box.isConnected && box.value)).toEqual(boxes.map((_, i) => `typed ${i}`));
    await press(root, NOT_NOW);
    expect([root.lang, heading(root)]).toEqual(["zh-CN", zh.almostSetTitle]);
  });

  it("lets a connection test end", async () => {
    let answer = (_rows: LocalModelStatus[]): void => {};
    const { root, api } = await opened((fake) => {
      granted(fake);
      fake.keyFound = true;
      fake.platform = () => "windows";
      fake.checkSetup = () => new Promise((done) => (answer = done));
    });
    await press(root, CARD.cloud);
    await press(root, "form button[type=submit]");
    await change(api);
    answer([{ name: "model_reply", status: "ok", text: "fine", fix: null, tested: true }]);
    await flush();
    expect(root.querySelector("[data-part=verify-status]")?.textContent).toContain("Connection verified");
  });

  it("does not take away why Demo could not be turned on", async () => {
    const { root, api } = await opened(granted);
    api.failSave = true;
    await press(root, CARD.demo);
    await change(api);
    expect(root.textContent).toContain("The disk is full");
  });

  it("finishes turning Demo on before it takes the language", async () => {
    const { root, api } = await opened(granted);
    let saved = (): void => {};
    const save = api.saveModel;
    api.saveModel = async (model) => {
      await new Promise<void>((done) => (saved = done));
      await save(model);
    };
    await press(root, CARD.demo);
    await change(api);
    saved();
    await flush();
    await flush();
    expect([root.lang, heading(root)]).toEqual(["zh-CN", zh.readyTitle]);
  });
});

describe("dictation", () => {
  class Recognition {
    static last: Recognition;
    onerror: ((event: { error: string }) => void) | null = null;
    onresult: ((event: object) => void) | null = null;
    onend: (() => void) | null = null;
    constructor() {
      Recognition.last = this;
    }
    start(): void {}
    stop(): void {}
  }
  const listening = (locale: UiLocale): { link: VoiceLink; source: WebSpeechSource } => {
    const source = new WebSpeechSource({ SpeechRecognition: Recognition }, "en-US", false, () => locale);
    const link = new VoiceLink(source, { heard: () => {}, submit: () => {} });
    link.update(reduce(initialState({ uiLocale: locale }), { type: "ui/open" }));
    return { link, source };
  };

  it.each(LOCALES)("says why it stopped in the interface's language (%s)", (locale) => {
    const text = textIn(locale).dictation;
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    for (const [error, reason] of Object.entries(text.errors)) {
      const { source } = listening(locale);
      Recognition.last.onerror!({ error });
      if (error in { network: 1, "audio-capture": 1 }) Recognition.last.onend!();
      expect(source.stopped).toContain(reason);
    }
  });

  it.each(LOCALES)("says in the interface's language that Windows is not connected yet (%s)", (locale) => {
    const source = new WebSpeechSource({ SpeechRecognition: Recognition }, "en-US", true, () => locale);
    source.start(() => {});
    Recognition.last.onerror!({ error: "network" });
    Recognition.last.onend!();
    expect(source.stopped).toBe(textIn(locale).dictation.connecting);
    source.stop();
  });

  it.each(LOCALES)("says why a short sentence did not run in the interface's language (%s)", (locale) => {
    const { link } = listening(locale);
    Recognition.last.onresult!({ resultIndex: 0, results: [Object.assign([{ transcript: "hi" }], { isFinal: true })] });
    expect(link.held).toBe(textIn(locale).dictation.held.replace("{words}", "hi"));
  });

  const said = (words: string, isFinal: boolean): void => Recognition.last.onresult!({ resultIndex: 0, results: [Object.assign([{ transcript: words }], { isFinal })] });
  it.each(LOCALES)("says what a request waits for in the interface's language (%s)", (locale) => {
    vi.useFakeTimers();
    const { waits, doubt, stopped, paused } = textIn(locale).dictation;
    const { link } = listening(locale);
    said("open the notes", true);
    expect(link.held).toBe(waits);
    said("today", false);
    Recognition.last.onend!();
    expect(link.held).toBe(doubt.replace("{words}", "open the notes today"));

    const { link: ended } = listening(locale);
    said("open the notes", true);
    Recognition.last.onerror!({ error: "service-not-allowed" });
    expect(ended.held).toBe(stopped.replace("{words}", "open the notes"));

    const { link: long } = listening(locale);
    said("open the", false);
    Recognition.last.onend!();
    vi.advanceTimersByTime(5000);
    said("notes", true);
    expect(long.held).toBe(paused.replace("{words}", "open the notes"));
    vi.useRealTimers();
  });
});

it("introduces a change to a request in the interface's language, and leaves what the model gets", () => {
  const request = "export it\n\nChanged while it ran: as a pdf";
  expect(shownRequest(request, "en")).toBe(request);
  expect(shownRequest(request, "zh-CN")).toBe("export it\n\n执行期间的修改：as a pdf");
});

describe("the bar's answer to a yes that came too early", () => {
  const asked = [...sent, ...voice, { type: "confirm", task: "t1", id: "c1", question: "q", allow: "a", whole: true }, { type: "ui/unseenYes" }] as OverlayInput[];
  const after = (...more: OverlayInput[]): string => [...asked, ...more].reduce(reduce, initialState({ uiLocale: "zh-CN" })).voiceAlert;

  it("stays while its question is asked, and goes with it, in every language", () => {
    expect(after()).toBe(textIn("zh-CN").bar.ask.earlyYes.replace("{allow}", "a"));
    expect(after({ type: "ui/answer", allow: false }, { type: "thinking", task: "t1" })).toBe("");
    expect(after({ type: "ui/stop" })).toBe("");
  });

  it.each<[string, OverlayInput]>([
    ["voice", { type: "voice_alert", text: "say it again" }],
    ["the helper", { type: "helper_ended", reason: "say it again" }],
  ])("does not take a later alert of %s with it", (_, alert) => {
    expect(after(alert, { type: "ui/answer", allow: false }, { type: "thinking", task: "t1" })).toBe("say it again");
  });
});
