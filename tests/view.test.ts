import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HANDS_BUSY, initialState, reduce, takesDictation, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { defaultBindings, keyLabels, NO_KEY_LABELS, type KeyLabels } from "../src/core/shortcuts";
import { routeKey, routeShortcut } from "../src/core/shortcutRouter";
import type { VoiceProvider, VoiceSource } from "../src/core/protocol";
import type { HistoryItem } from "../src/settings/api";
import { LOCALES, textIn } from "../src/i18n";
import { asBridge } from "./asBridge";
import { createView, LOOK_AGAIN_MS, PAGE_SEEING, SEEN_AFTER_MS, type Intent, type Seeing } from "../src/ui/view";

let root: HTMLElement;
let intents: Intent[];
let show: (state: OverlayState) => void;

const MIC_OFF = "Type what to do (mic is off, click the mic to turn it on)";
new Date(0).toLocaleString(); // The first call loads the locale's data: on a slow Windows runner that is longer than a test may take.

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started: OverlayInput[] = [
  { type: "ui/open" },
  { type: "ui/submit", task: "t1", text: "Export this report", at: 0 },
];
const text = (selector: string): string => root.querySelector(selector)?.textContent?.trim() ?? "";
const noHistory = async (): Promise<HistoryItem[]> => [];
const button = (name: string): HTMLButtonElement => {
  const found = [...root.querySelectorAll("button")].find(
    (b) => b.textContent?.trim() === name || b.getAttribute("aria-label") === name,
  );
  if (found === undefined) throw new Error(`no button named ${name}`);
  return found;
};

beforeEach(() => {
  localStorage.clear();
  document.body.innerHTML = '<div id="root"></div>';
  root = document.getElementById("root") as HTMLElement;
  intents = [];
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, noHistory);
});

describe("idle", () => {
  it("draws nothing but marks the phase", () => {
    show(initialState());
    expect(root.dataset["phase"]).toBe("idle");
    expect(root.querySelector("[data-part]")).toBeNull();
  });
});

describe("the mode row during another agent's task", () => {
  it("shows the mode that runs, and then the person's own again", () => {
    const theirs = state([
      { type: "ui/open" },
      { type: "ui/setMode", mode: "dry" },
      { type: "ui/submit", task: "t1", text: "Export the ledger", at: 0, fromAgent: true, agentsMode: "act" },
      { type: "ui/open" },
    ]);
    const isPressed = (name: string): string | null => button(name).getAttribute("aria-pressed");
    show(theirs);
    expect([isPressed("Act"), isPressed("Dry run"), button("Act").disabled]).toEqual(["true", "false", true]);
    show(reduce(theirs, { type: "done", task: "t1", summary: "ok", steps: 0 }));
    expect([isPressed("Act"), isPressed("Dry run"), button("Act").disabled]).toEqual(["false", "true", false]);
  });
});

describe("prompt", () => {
  beforeEach(() => show(state([{ type: "ui/open" }])));

  it("invites speech or typing while the mic is on", () => {
    expect(root.querySelector("textarea")?.placeholder).toBe("Listening… say or type what to do");
  });

  it("says the mic is off when it is", () => {
    show(state([{ type: "ui/open" }, { type: "ui/toggleMic" }]));
    expect(root.querySelector("textarea")?.placeholder).toBe(MIC_OFF);
  });

  it("says the mic is off in the same words whatever the mic shortcut is", () => {
    const rebound = keyLabels({ ...defaultBindings("windows"), mic: "Ctrl+Shift+M" }, "windows");
    createView(root, () => {}, () => rebound, true, noHistory)(state([{ type: "ui/open" }, { type: "ui/toggleMic" }]));
    expect(root.querySelector("textarea")?.placeholder).toBe(MIC_OFF);
  });

  it.each([{ isComposing: true }, { keyCode: 229 }])("leaves Enter to the input method while it composes: %o", (composing) => {
    show(state([{ type: "ui/open" }]));
    const enter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true, ...composing });
    root.querySelector("[data-part=input]")!.dispatchEvent(enter);
    expect(intents).toEqual([]);
    expect(enter.defaultPrevented).toBe(false);
  });

  it("submits the typed text on Enter", () => {
    const input = root.querySelector("textarea") as HTMLTextAreaElement;
    input.value = "Export this report";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(intents).toEqual([{ type: "submit", text: "Export this report" }]);
  });

  it("submits the typed text from the Run button", () => {
    show(state([{ type: "ui/open" }, { type: "ui/typed", text: "Sort it" }]));
    button("Run").click();
    expect(intents).toEqual([{ type: "submit", text: "Sort it" }]);
  });

  it("closes on Escape", () => {
    root.querySelector("textarea")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(intents).toEqual([{ type: "close" }]);
  });

  it("toggles the mic from its button and reports whether it is on", () => {
    expect(button("Microphone").getAttribute("aria-pressed")).toBe("true");
    expect(button("Microphone").disabled).toBe(false);
    expect(button("Microphone").title).toBe("Stop listening");
    button("Microphone").click();
    expect(intents).toEqual([{ type: "toggleMic" }]);
  });

  it("marks the current mode and offers the others", () => {
    expect(button("Act").getAttribute("aria-pressed")).toBe("true");
    button("Guide").click();
    button("Background").click();
    expect(intents).toEqual([{ type: "setMode", mode: "guide" }, { type: "setMode", mode: "background" }]);
  });

  it("offers the modes in order: Act, Background, Dry run, Guide", () => {
    const modes = root.querySelectorAll("[aria-label=Mode] button");
    expect([...modes].map((b) => b.firstChild?.textContent?.trim())).toEqual(["Act", "Background", "Dry run", "Guide"]);
  });

  it.each([
    ["act", "It clicks and types for you, with the app in front."],
    ["background", "It clicks and types for you, without bringing the app to the front."],
    ["dry", "It plans every step and shows them, but touches nothing."],
    ["guide", "It points at where to click, and you do the clicking."],
  ] as const)("explains %s mode on its button and on Run", (mode, hint) => {
    show(state([{ type: "ui/open" }, { type: "ui/setMode", mode }]));
    expect(root.querySelector<HTMLElement>(".segment[aria-pressed=true]")?.title).toContain(hint);
    expect(root.querySelector<HTMLElement>("[data-part=run]")?.title).toBe(hint);
  });

  it("shows heard words in the input", () => {
    show(state([{ type: "ui/open" }, { type: "heard", task: "", text: "export this", final: false }]));
    expect((root.querySelector("textarea") as HTMLTextAreaElement).value).toBe("export this");
  });

  it("keeps what was typed when an unrelated update arrives", () => {
    show(state([{ type: "ui/open" }, { type: "ui/typed", text: "half typed" }, { type: "ui/toggleMic" }]));
    expect((root.querySelector("textarea") as HTMLTextAreaElement).value).toBe("half typed");
  });
});

describe("running", () => {
  it("shows what it was asked while it thinks, with a way to stop", () => {
    show(state(started));
    expect(text("[data-part=title]")).toBe("Thinking: Export this report");
    button("Stop").click();
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("shows the step, and leaves its number and the time to the panel", () => {
    show(
      state([
        ...started,
        { type: "step", task: "t1", n: 2, title: "Clicking Export", dry: false },
        { type: "ui/tick", at: 3_000 },
      ]),
    );
    expect(text("[data-part=title]")).toBe("Clicking Export");
    expect(root.querySelector("[data-part=meta]")).toBeNull();
  });

  describe("Pause", () => {
    const names = (): string[] => [...root.querySelectorAll("button")].filter((b) => b.closest("[hidden]") === null).map((b) => b.getAttribute("aria-label") ?? b.firstChild?.textContent ?? "");
    const working = (more: Partial<OverlayState> = {}): OverlayState =>
      ({ ...state([...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }]), ...more });
    afterEach(() => void delete document.documentElement.dataset["platform"]);

    it("is not there in Act, where your mouse pauses the task before you reach it", () => {
      for (const view of ["pill", "panel"] as const) {
        show(working({ view }));
        expect(names()).not.toContain("Pause");
        expect(names()).toContain("Stop");
      }
    });

    it.each<[string, Partial<OverlayState>, string]>([
      ["Background", { mode: "background" }, "mac"],
      ["Dry run", { mode: "dry" }, "mac"],
      ["Guide", { mode: "guide" }, "windows"],
      ["Act that your mouse does not pause", { inputPauses: false }, "mac"],
      ["the demo, which has no hands to pause for", { demo: true }, "mac"],
      ["Act on Linux, which may not tell of your mouse", {}, "linux"],
    ])("is there in %s", (_, more, platform) => {
      document.documentElement.dataset["platform"] = platform;
      for (const view of ["pill", "panel"] as const) {
        show(working({ ...more, view }));
        button("Pause").click();
        expect(intents.pop()).toEqual({ type: "pause" });
      }
    });

    it("keeps its place, greyed out, while the task is paused", () => {
      show(reduce(working({ mode: "background" }), asBridge({ type: "paused", task: "t1", reason: "Paused", resumable: true })));
      expect(names()).toEqual(["Resume", "Show steps", "Pause", "Stop"]);
      expect(button("Pause").disabled).toBe(true);
    });
  });

  it("tags a dry-run step", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Would click Export", dry: true }]));
    expect(text("[data-part=tag]")).toBe("Dry run");
  });

  it("has no dry-run tag on a real step", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }]));
    expect(root.querySelector("[data-part=tag]")).toBeNull();
  });

  it("shows a title as text, never as markup", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "<img src=x onerror=alert(1)>", dry: false }]));
    expect(root.querySelector("img")).toBeNull();
    expect(text("[data-part=title]")).toBe("<img src=x onerror=alert(1)>");
  });

  it("never lists the steps in the pill", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Reading the window", dry: false }]));
    expect(root.querySelector("[data-part=steps]")).toBeNull();
  });

  it("opens the panel from its Show steps button", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Reading the window", dry: false }]));
    button("Show steps").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("keeps the full title for hovering when it is cut short", () => {
    const long = "Opening the Export dialog in the Ledger app, then choosing PDF and the Q3 range";
    show(state([...started, { type: "step", task: "t1", n: 1, title: long, dry: false }]));
    expect(root.querySelector("[data-part=title]")?.getAttribute("title")).toBe(long);
  });
});

describe("a steady pill, so it does not flicker", () => {
  const step = (n: number, title: string): OverlayInput => ({ type: "step", task: "t1", n, title, dry: false });

  it("keeps the same pill while the clock ticks", () => {
    show(state([...started, step(1, "Reading the window")]));
    const pill = root.querySelector("[data-part=pill]");
    const title = root.querySelector("[data-part=title]");
    show(state([...started, step(1, "Reading the window"), { type: "ui/tick", at: 1_000 }]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
    expect(root.querySelector("[data-part=title]")).toBe(title);
  });

  it("keeps the same pill from thinking to working to done", () => {
    show(state(started));
    const pill = root.querySelector("[data-part=pill]");
    show(state([...started, step(1, "Reading the window")]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
    show(state([...started, step(1, "Reading the window"), { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
  });

  it("changes nothing when the clock ticks", () => {
    show(state([...started, step(1, "Reading the window")]));
    const watcher = new MutationObserver(() => {});
    watcher.observe(root, { subtree: true, childList: true, characterData: true, attributes: true });
    show(state([...started, step(1, "Reading the window"), { type: "ui/tick", at: 1_000 }]));
    expect(watcher.takeRecords()).toEqual([]);
    watcher.disconnect();
  });

  it("shows the first line of a long answer in the pill", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved the report.\nIt is on the Desktop.", steps: 1 }]));
    expect(text("[data-part=title]")).toBe("Saved the report.");
  });
});

describe("the panel", () => {
  const step = (n: number, title: string): OverlayInput => ({ type: "step", task: "t1", n, title, dry: false });
  const opened = (inputs: OverlayInput[]): OverlayState => state([...inputs, { type: "ui/open" }]);
  const rows = (): string[] => [...root.querySelectorAll("[data-part=steps] li")].map((li) => li.textContent?.trim() ?? "");

  it("lists every step so far and marks the current one", () => {
    show(opened([...started, step(1, "Reading the window"), step(2, "Clicking Export")]));
    expect(rows()).toEqual(["Reading the window", "Clicking Export"]);
    expect(root.querySelector("[data-part=steps] li:last-child")?.getAttribute("aria-current")).toBe("step");
  });

  it("adds a row for a new step without redrawing the earlier ones", () => {
    show(opened([...started, step(1, "Reading the window")]));
    const first = root.querySelector("[data-part=steps] li");
    show(opened([...started, step(1, "Reading the window"), step(2, "Clicking Export")]));
    expect(root.querySelector("[data-part=steps] li")).toBe(first);
  });

  it("names what was asked, with the time and a way to stop", () => {
    show(opened([...started, step(1, "Reading the window"), { type: "ui/tick", at: 65_000 }]));
    expect(text("[data-part=request]")).toBe("Export this report");
    expect(text("[data-part=elapsed]")).toBe("1:05");
    button("Stop").click();
    expect(intents).toContainEqual({ type: "stop" });
  });

  it("shows the whole answer, every line of it", () => {
    show(opened([...started, { type: "done", task: "t1", summary: "Saved the report.\nIt is on the Desktop.", steps: 1 }]));
    expect(root.querySelector("[data-part=answer]")?.textContent).toBe("Saved the report.\nIt is on the Desktop.");
  });

  it("sends a follow-up typed under the answer", () => {
    show(opened([...started, { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    const input = root.querySelector("textarea") as HTMLTextAreaElement;
    expect(input.placeholder).toBe("Listening… say or type a follow-up");
    input.value = "Now email it";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(intents).toEqual([{ type: "submit", text: "Now email it" }]);
  });

  it("keeps the input, and what was typed in it, while the task runs on", () => {
    show(opened([...started, step(1, "Reading the window")]));
    const input = root.querySelector("textarea") as HTMLTextAreaElement;
    show(opened([...started, step(1, "Reading the window"), step(2, "Clicking Export")]));
    expect(root.querySelector("textarea")).toBe(input);
  });

  it("takes a new instruction, not a new request, while a task runs; none while the bar lets clicks through", () => {
    show(opened([...started, step(1, "Reading the window")]));
    expect((root.querySelector("textarea") as HTMLTextAreaElement).disabled).toBe(false);
    // Only the pill shows then, and it takes no typing.
    show(state([...started, step(1, "Reading the window"), { type: "hands", task: "t1", state: "busy", agreement: "a1" }]));
    const input = root.querySelector<HTMLTextAreaElement>("textarea");
    expect(input === null || input.disabled || input.closest("[hidden]") !== null).toBe(true);
  });

  it("shows the earlier turns of the conversation", () => {
    const followed: OverlayInput[] = [
      ...started,
      { type: "done", task: "t1", summary: "Saved it", steps: 1 },
      { type: "ui/open" },
      { type: "ui/submit", task: "t2", text: "Now email it", at: 1 },
    ];
    show(opened(followed));
    const turns = [...root.querySelectorAll("[data-part=turns] li")].map((li) => li.textContent);
    expect(turns).toEqual(["Export this reportSaved it"]);
    expect(text("[data-part=request]")).toBe("Now email it");
  });

  it("asks a question with the action's name on its button", () => {
    const asked = opened([...started, { type: "confirm", task: "t1", id: "c1", question: "Send this reply to Mara?", allow: "Send" }]);
    show(asked);
    expect(text("[data-part=question]")).toBe("Send this reply to Mara?");
    expect(button("Send").disabled).toBe(true);
    show(reduce(asked, { type: "ui/partSeen", id: "c1", part: "question" }));
    button("Send").click();
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("offers only Dismiss once the task is done", () => {
    show(opened([...started, { type: "done", task: "t1", summary: "Saved it", steps: 1 }]));
    const result = [...root.querySelectorAll("[data-part=ask-foot] button")].map((b) => b.getAttribute("aria-label") ?? b.textContent);
    expect(result).toEqual(["Dismiss"]);
  });

  it("makes the allow button the primary one", () => {
    show(opened([...started, { type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" }]));
    expect(button("Send").classList.contains("primary")).toBe(true);
    expect(button("Skip").classList.contains("primary")).toBe(false);
  });

  it("shows a failure in full with Retry", () => {
    show(opened([...started, { type: "failed", task: "t1", reason: "Couldn't find Export", detail: "nothing changed" }]));
    expect(text("[data-part=answer]")).toBe("Couldn't find Export");
    expect(text("[data-part=detail]")).toBe("nothing changed");
    button("Retry").click();
    expect(intents).toEqual([{ type: "retry" }]);
  });

  it("collapses to the pill from its button and on Escape", () => {
    show(opened([...started, step(1, "Reading the window")]));
    button("Collapse").click();
    root.querySelector("textarea")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(intents).toEqual([{ type: "close" }, { type: "close" }]);
  });

  it("goes back to the very same pill when collapsed", () => {
    show(state([...started, step(1, "Reading the window")]));
    const pill = root.querySelector("[data-part=pill]");
    show(opened([...started, step(1, "Reading the window")]));
    expect(root.querySelector("[data-part=pill]")).toBeNull();
    show(state([...started, step(1, "Reading the window"), { type: "ui/open" }, { type: "ui/close" }]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
  });
});

describe("your move", () => {
  const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Typing the reply", dry: false }];

  it("shows why it paused, with Resume and Stop", () => {
    show(state([...working, asBridge({ type: "paused", task: "t1", reason: "You are using the window the agent needs", resumable: true })]));
    expect(text("[data-part=title]")).toBe("You are using the window the agent needs");
    button("Resume").click();
    button("Stop").click();
    expect(intents).toEqual([{ type: "resume" }, { type: "stop" }]);
  });

  it.each(["mac", "windows", "linux"] as const)("opens from its Show steps button while paused, with no key on it, on %s", (platform) => {
    const keys = keyLabels(defaultBindings(platform), platform);
    createView(root, (intent) => intents.push(intent), () => keys, true, noHistory)(
      state([...working, asBridge({ type: "paused", task: "t1", reason: "Paused", resumable: true })]),
    );
    const names = [...root.querySelectorAll("[data-part=pill] button")].map((b) => b.getAttribute("aria-label") ?? b.firstChild?.textContent);
    expect(names).toEqual(["Resume", "Show steps", "Stop"]);
    expect(button("Show steps").querySelector("kbd")).toBeNull();
    button("Show steps").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("offers no Resume while the agent waits for you to let go of the mouse, since it could not end that wait", () => {
    const waiting: OverlayInput = asBridge({ type: "paused", task: "t1", reason: "Waiting until you stop using the mouse and keyboard", resumable: false });
    show(state([...working, waiting]));
    expect(text("[data-part=title]")).toBe("Waiting until you stop using the mouse and keyboard");
    expect(() => button("Resume")).toThrow();
    show(state([...working, waiting, { type: "ui/open" }]));
    expect(() => button("Resume")).toThrow();
    expect(() => button("Stop")).not.toThrow();
  });

  it("asks the question and names the action on its button", () => {
    show(state([...working, { type: "confirm", task: "t1", id: "c1", question: "Send this reply to Mara?", allow: "Send" }]));
    expect(text("[data-part=title]")).toBe("Send this reply to Mara?");
    button("Send").click();
    button("Skip").click();
    expect(intents).toEqual([
      { type: "answer", allow: true },
      { type: "answer", allow: false },
    ]);
  });

  it("says what was undone", () => {
    show(state([...working, { type: "undone", task: "t1", summary: "Moved 3 files back to Downloads" }]));
    expect(text("[data-part=title]")).toBe("Moved 3 files back to Downloads");
  });
});

describe("guide", () => {
  const mark = (n: number, title: string): OverlayInput => ({
    type: "guide", task: "t1", n, total: 2, title, shape: "circle", x: 1088, y: 295, w: 116, h: 56, label: `${n} · Click here`,
  });
  const guiding: OverlayInput[] = [...started, mark(1, "Click Export, top right"), mark(2, "Then choose PDF")];

  it("names the pointer and where it is in the sequence", () => {
    show(state(guiding));
    expect(text("[data-part=title]")).toBe("Click Export, top right");
    expect(text("[data-part=meta]")).toBe("Guide · 1 of 2");
  });

  it("counts a single pointer too", () => {
    show(state([...started, { ...mark(1, "Click Export, top right"), total: 1 } as OverlayInput]));
    expect(text("[data-part=meta]")).toBe("Guide · 1 of 1");
  });

  it("offers Next, then Done on the last pointer", () => {
    show(state(guiding));
    expect(button("Next").classList.contains("primary")).toBe(true);
    button("Next").click();
    show(state([...guiding, { type: "ui/guideNext" }]));
    button("Done").click();
    expect(intents).toEqual([{ type: "guideNext" }, { type: "guideNext" }]);
  });
});

it("says the whole note beside the title on hover, where the pill has to cut it", () => {
  show({ ...state([...started, { type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "" }, { type: "paused", task: "t1", reason: "Paused", resumable: true }, { type: "voice_queue", text: "next one", count: 1 }]), view: "pill" });
  const note = root.querySelector<HTMLElement>("[data-part=meta]");
  expect(note?.textContent).toBe("Request queued. Open the panel for options.");
  expect(note?.title).toBe(note?.textContent);
});

describe("guide steps from a live agent, whose count is not known", () => {
  const live = (n: number, title: string): OverlayInput => ({
    type: "guide", task: "t1", n, total: 0, title, shape: "none", x: 0, y: 0, w: 0, h: 0, label: title,
  });

  it("numbers the step without a total", () => {
    show(state([...started, live(1, "Click Export, top right")]));
    expect(text("[data-part=meta]")).toBe("Guide · step 1");
  });

  it("offers Next while the agent may add more steps", () => {
    show(state([...started, live(1, "Click Export")]));
    expect(() => button("Next")).not.toThrow();
  });

  it("offers Done on the last step once the agent has finished", () => {
    show(state([...started, live(1, "Click Export"), { type: "done", task: "t1", summary: "That's it", steps: 0 }]));
    expect(() => button("Done")).not.toThrow();
  });
});

describe("finished", () => {
  it("shows the result with Follow up and a way to dismiss", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved Q3-revenue.pdf to Desktop", steps: 4 }]));
    expect(text("[data-part=title]")).toBe("Saved Q3-revenue.pdf to Desktop");
    button("Follow up").click();
    button("Dismiss").click();
    expect(intents).toEqual([{ type: "open" }, { type: "dismiss" }]);
  });

  it.each(["pill", "panel"] as const)("says in the %s that the settings could not be read, with nothing to run again", (view) => {
    show({ ...state([{ type: "ui/settingsUnread", detail: "Private mode is on." }]), view });
    const shown = root.querySelector(`[data-part=${view}]`) as HTMLElement;
    expect(shown.textContent).toContain("Your settings could not be read");
    expect(shown.textContent).toContain("Private mode is on.");
    expect(shown.textContent).not.toContain("Retry");
    expect(shown.textContent).not.toContain("0:00");
    expect(shown.querySelector("[data-part=answer]")?.closest("[hidden]") ?? null).toBeNull();
    button("Dismiss").click();
    expect(intents).toEqual([{ type: "dismiss" }]);
  });

  it("shows why it failed and what state things are in", () => {
    show(state([...started, { type: "failed", task: "t1", reason: "Couldn't find Export in Ledger", detail: "nothing changed" }]));
    expect(text("[data-part=title]")).toBe("Couldn't find Export in Ledger");
    expect(text("[data-part=meta]")).toBe("nothing changed");
    button("Retry").click();
    expect(intents).toEqual([{ type: "retry" }]);
  });
});

describe("shortcut hints", () => {
  const MAC = keyLabels(defaultBindings("mac"), "mac");
  let labels: KeyLabels;
  const step: OverlayInput = { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false };
  const working = state([...started, step]);
  const opened = (inputs: OverlayInput[]): OverlayState => state([...inputs, { type: "ui/open" }]);
  /** The key cap on the button whose visible label (or accessible name) is `name`. */
  const hint = (name: string): string => {
    const found = [...root.querySelectorAll("button")].find(
      (b) => b.firstChild?.textContent?.trim() === name || b.getAttribute("aria-label") === name,
    );
    if (found === undefined) throw new Error(`no button named ${name}`);
    return found.querySelector("kbd")?.textContent ?? "";
  };

  beforeEach(() => {
    labels = MAC;
    show = createView(root, (intent) => intents.push(intent), () => labels, true, noHistory);
  });

  it("shows only the keys that work from any app on the pill, which never has the keyboard", () => {
    show(working);
    expect(hint("Stop")).toBe("Esc Esc");
    show({ ...working, mode: "background" });
    expect(hint("Pause")).toBe("");
    show(state([...started, { type: "done", task: "t1", summary: "ok", steps: 1 }, { type: "ui/settle" }]));
    expect(hint("Expand")).toBe("⌥Space");
  });

  it("shows every key on the focused panel", () => {
    show({ ...opened([...started, step]), mode: "background" });
    expect(hint("Pause")).toBe("⌘P");
    expect(hint("Stop")).toBe("Esc Esc");
    expect(hint("Collapse")).toBe("⌥Space");
  });

  it("shows the mode and microphone keys while the panel takes a request", () => {
    show(state([{ type: "ui/open" }]));
    expect([hint("Act"), hint("Background"), hint("Dry run"), hint("Guide")]).toEqual(["⌘1", "⌘2", "⌘3", "⌘4"]);
    expect(hint("Microphone")).toBe("⌘D");
  });

  it("shows the keys that answer a question", () => {
    show(opened([...started, { type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" }]));
    expect(hint("Send")).toBe("⌘↩");
    expect(hint("Skip")).toBe("⌘⌫");
  });

  it("shows the run-again key after a failure", () => {
    show(opened([...started, { type: "failed", task: "t1", reason: "no", detail: "" }]));
    expect(hint("Retry")).toBe("⌘R");
  });

  it("opens History and Settings by icons that show their keys and say what they do", () => {
    show(state([{ type: "ui/open" }]));
    expect(hint("History")).toBe("⌘Y");
    expect(hint("Settings")).toBe("⌘,");
    expect(button("History").title).toBe("History: Your finished tasks. Open one to see it or run it again.");
    expect(button("Settings").title).toBe("Settings: Models, voice, privacy and shortcuts.");
    for (const name of ["History", "Settings"]) button(name).click();
    expect(intents).toEqual([
      { type: "toggleDrawer", drawer: "history" },
      { type: "openPane", pane: "models" },
    ]);
  });

  it("draws no key caps when hints are switched off", () => {
    labels = NO_KEY_LABELS;
    show(opened([...started, step]));
    expect(root.querySelector("kbd")).toBeNull();
  });

  it("redraws the key caps when the bindings change", () => {
    show({ ...opened([...started, step]), mode: "background" });
    labels = { ...MAC, pause: "⌘K" };
    show({ ...opened([...started, step, { type: "ui/tick", at: 1_000 }]), mode: "background" });
    expect(hint("Pause")).toBe("⌘K");
  });

  it("keeps a key cap out of the button's accessible name", () => {
    show(opened([...started, step]));
    expect(root.querySelector("kbd")?.getAttribute("aria-hidden")).toBe("true");
  });
});

describe("icon buttons", () => {
  /** What the button draws: whether it has an icon, any text a font would place, and the square icon shape. */
  const drawn = (name: string): [boolean, string, boolean] => [
    button(name).querySelector("svg") !== null,
    button(name).textContent ?? "",
    button(name).classList.contains("icon"),
  ];

  it("draws Show steps on the pill as an icon, not a font character", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }]));
    expect(drawn("Show steps")).toEqual([true, "", true]);
  });

  it("draws Collapse and Microphone on the panel as icons", () => {
    show(state([{ type: "ui/open" }]));
    expect(drawn("Collapse")).toEqual([true, "", true]);
    expect(drawn("Microphone")).toEqual([true, "", true]);
    expect(button("Run").classList.contains("icon")).toBe(false);
  });

  it("draws Dismiss as an icon once the task is done", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved", steps: 0 }]));
    expect(drawn("Dismiss")).toEqual([true, "", true]);
  });
});

describe("the model label", () => {
  const label = () => root.querySelector<HTMLElement>("[data-part=task-model]");

  it("names the Qwen brain in the panel while the task runs", () => {
    show(state([...started, { type: "task_model", task: "t1", model: "qwen3.8-omni-flash-realtime", brain: true }, { type: "ui/open" }]));
    expect(label()?.hidden).toBe(false);
    expect(label()?.textContent).toBe("Qwen Omni · realtime");
    expect(label()?.getAttribute("data-brain")).toBe("true");
    expect(label()?.title).toContain("qwen3.8-omni-flash-realtime");
  });

  it("names Streaming, and any other realtime model by its own name, never as Qwen Omni", () => {
    show(state([...started, { type: "task_model", task: "t1", model: "gemini-4-live", brain: true }, { type: "ui/open" }]));
    expect(label()?.textContent).toBe("Streaming · Gemini Live");
    expect(label()?.title).toContain("gemini-4-live");
    show(state([...started, { type: "task_model", task: "t1", model: "qwen4", brain: true }, { type: "ui/open" }]));
    expect(label()?.textContent).toBe("qwen4");
  });

  it("names the configured model by its own name, with provider and maker on hover", () => {
    show(state([...started, { type: "task_model", task: "t1", model: "openrouter/anthropic/claude-haiku-5.5", brain: false }, { type: "ui/open" }]));
    expect(label()?.textContent).toBe("claude-haiku-5.5");
    expect(label()?.title).toBe("openrouter/anthropic/claude-haiku-5.5");
    expect(label()?.getAttribute("data-brain")).toBe("false");
  });

  it("shows nothing until the bridge says", () => {
    show(state([...started, { type: "ui/open" }]));
    expect(label()?.hidden).toBe(true);
  });
});

describe("private mode", () => {
  const sharingMail: OverlayInput[] = [
    { type: "ui/setPreferences", chosen: { defaultView: "pill", sharing: { kind: "app", app: "Mail" } } },
    ...started,
  ];

  it("shows the shared app in the pill while the task runs", () => {
    show(state([...sharingMail, { type: "step", task: "t1", n: 1, title: "Reading the inbox", dry: false }]));
    expect(text("[data-part=pill] [data-part=tag]")).toBe("Sharing: Mail");
  });

  it("shows the shared app in the panel while the task runs", () => {
    show(state([...sharingMail, { type: "ui/open" }]));
    expect(text("[data-part=sharing]")).toBe("Sharing: Mail");
    expect(root.querySelector<HTMLElement>("[data-part=sharing]")?.hidden).toBe(false);
  });

  it("shows no sharing label when every app is shared", () => {
    show(state(started));
    expect(root.querySelector("[data-part=pill] [data-part=tag]")).toBeNull();
    show(state([...started, { type: "ui/open" }]));
    expect(root.querySelector<HTMLElement>("[data-part=sharing]")?.hidden).toBe(true);
  });
});

describe("when listening stops on its own", () => {
  const WHY = "Dictation is off on this Mac. Turn it on in System Settings → Keyboard → Dictation, then reopen openSkydive.";
  const prompt = state([{ type: "ui/open" }]);
  const note = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=voice-note]") as HTMLElement;

  it("greys out the mic and shows why under the input on the next draw", () => {
    const voice: { available: boolean; reason: string | null; stopped: string | null } = { available: true, reason: null, stopped: null };
    show = createView(root, () => {}, () => keyLabels(defaultBindings("mac"), "mac"), voice, noHistory);
    show(prompt);
    expect([button("Microphone").disabled, note().textContent]).toEqual([false, ""]);
    expect(button("Microphone").querySelector("kbd")).not.toBeNull();
    Object.assign(voice, { available: false, reason: WHY, stopped: WHY });
    show(prompt);
    const mic = button("Microphone");
    expect([mic.disabled, mic.title, mic.getAttribute("aria-pressed"), mic.querySelector("kbd")]).toEqual([true, WHY, "false", null]);
    expect([note().hidden, note().textContent]).toEqual([false, WHY]);
    expect((root.querySelector("textarea") as HTMLTextAreaElement).placeholder).toBe("Type what to do (voice is not available here)");
  });

  it("after a passing stop keeps the mic usable and shows why under the input", () => {
    const why = "No microphone was found. Turn the mic off and on, or reopen the bar, to try again. You can type instead.";
    show = createView(root, () => {}, () => NO_KEY_LABELS, { available: true, reason: null, stopped: why }, noHistory);
    show(prompt);
    expect([button("Microphone").disabled, button("Microphone").title]).toEqual([false, "Start listening"]);
    expect([note().hidden, note().textContent]).toEqual([false, why]);
  });

  it("shows the note for a spoken task kept in the entry because it is short", () => {
    const held = "Heard \u201c英语\u201d. That is short for a task: press Run to run it, or say or type more.";
    show = createView(root, () => {}, () => NO_KEY_LABELS, { available: true, reason: null, stopped: null, held }, noHistory);
    show(prompt);
    expect([button("Microphone").disabled, note().hidden, note().textContent]).toEqual([false, false, held]);
  });

  it("shows no note when voice was never there", () => {
    show = createView(root, () => {}, () => NO_KEY_LABELS, false, noHistory);
    show(prompt);
    expect(note().hidden).toBe(true);
  });
});

describe("who is listening", () => {
  const mac = { available: true, name: "Mac dictation" };
  const done: OverlayInput[] = [...started, { type: "done", task: "t1", summary: "Saved", steps: 1 }];
  const note = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=voice-note]") as HTMLElement;
  const input = (): HTMLTextAreaElement => root.querySelector("textarea") as HTMLTextAreaElement;
  const pressed = (): string | null => button("Microphone").getAttribute("aria-pressed");
  const inPanel = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState({ defaultView: "panel" }));

  beforeEach(() => {
    show = createView(root, (intent) => intents.push(intent), () => keyLabels(defaultBindings("mac"), "mac"), mac, noHistory);
  });

  it("says in the box that it listens, and names dictation on the microphone", () => {
    show(state([{ type: "ui/open" }]));
    expect([pressed(), note().hidden, note().textContent]).toEqual(["true", true, ""]);
    expect(input().placeholder).toBe("Listening… say or type what to do");
    expect(button("Microphone").title).toBe("Stop listening (Mac dictation)");
  });

  it("asks for a spoken or typed follow-up under the answer", () => {
    show(state([...done, { type: "ui/open" }]));
    expect([pressed(), note().textContent]).toEqual(["true", ""]);
    expect(input().placeholder).toBe("Listening… say or type a follow-up");
  });

  it("shows the mic off, and how to talk, in a panel nobody opened; its mic opens it", () => {
    show(inPanel(done));
    expect([pressed(), note().textContent]).toEqual(["false", "Not listening. Click the mic or press ⌥Space to talk."]);
    expect(input().placeholder).toBe("Follow up");
    button("Microphone").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("asks for a click when the panel was open before the task ended", () => {
    show(state([...started, { type: "ui/open" }, { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    expect([pressed(), note().textContent]).toEqual(["false", "Not listening. Click the mic or press ⌘D to talk."]);
    button("Microphone").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("tells of typed text, and says why it does not listen", () => {
    show(state([{ type: "ui/open" }]));
    for (const text of ["use the red one", ""]) {
      input().value = text;
      input().dispatchEvent(new Event("input", { bubbles: true }));
    }
    expect(intents).toEqual([{ type: "typed", text: "use the red one" }, { type: "typed", text: "" }]);
    show(state([{ type: "ui/open" }, { type: "ui/typed", text: "in colour" }]));
    expect([pressed(), note().textContent]).toEqual(["false", "Not listening while the box has text you typed."]);
  });

  it("shows the mic unlit after listening stopped on its own", () => {
    show = createView(root, () => {}, () => NO_KEY_LABELS, { available: true, stopped: "No microphone was found." }, noHistory);
    show(state([{ type: "ui/open" }]));
    expect([pressed(), input().placeholder]).toEqual(["false", "Type what to do"]);
  });

  it("says the mic is off, and turns it on with a click", () => {
    show(state([...done, { type: "ui/open" }, { type: "ui/toggleMic" }]));
    expect([pressed(), note().textContent]).toEqual(["false", "Not listening. The mic is off."]);
    button("Microphone").click();
    expect(intents).toEqual([{ type: "toggleMic" }]);
  });

  it("shows no live mic while a task runs", () => {
    show(state([...started, { type: "ui/open" }]));
    const mic = button("Microphone");
    expect([pressed(), mic.disabled, mic.title, note().hidden]).toEqual(["false", true, "Dictation waits until the task ends", false]);
    expect(note().textContent).toBe("Not listening while the task runs.");
  });

  it("says nothing of listening during a task when dictation could not have listened", () => {
    const running: OverlayInput[] = [...started, { type: "ui/open" }];
    show(state([{ type: "ui/toggleMic" }, ...running]));
    expect(note().hidden).toBe(true);
    const cloud = state(running);
    show({ ...cloud, liveVoice: { ...cloud.liveVoice, on: true } });
    expect(note().hidden).toBe(true);
    show = createView(root, () => {}, () => NO_KEY_LABELS, { available: false }, noHistory);
    show(state(running));
    expect(note().hidden).toBe(true);
  });

  it("says it does not listen while a task runs, whatever stopped it before", () => {
    show = createView(root, () => {}, () => NO_KEY_LABELS, { available: true, stopped: "No microphone was found." }, noHistory);
    show(state([...started, { type: "ui/open" }]));
    expect(note().textContent).toBe("Not listening while the task runs.");
  });

  it("says on the pill and in the panel why the helper ended, with cloud voice off", () => {
    const reason = "The last task did not end, so openSkydive ended its helper";
    const pill = state([...started, { type: "helper_ended", reason } as OverlayInput]);
    show(pill);
    expect(root.querySelector("[data-part=pill] [data-part=title]")?.textContent).toBe(reason);
    show({ ...pill, view: "panel" });
    expect(root.querySelector("[data-part=panel]")?.textContent).toContain(reason);
  });

  it("says in the panel what voice lost", () => {
    const lost = "Didn't catch that request: say it again";
    const running = state(started);
    const listening = { ...running, liveVoice: { ...running.liveVoice, on: true, listening: true } };
    const open = { ...state([{ type: "ui/open" }]), liveVoice: listening.liveVoice };
    const alerted = reduce(open, { type: "voice_alert", text: lost });
    show(alerted);
    const line = () => root.querySelector('[data-part="cloud-status"]')?.textContent ?? "";
    expect(line().startsWith(`${lost}. Cloud voice on:`)).toBe(true);
    show(reduce(alerted, { type: "ui/voiceAlertExpired", text: lost }));
    expect(line().startsWith("Cloud voice on:")).toBe(true);
    show(reduce(listening, { type: "voice_alert", text: "Not sent: “OPEN MY NOTES”" }));
    expect(root.querySelector("[data-part=pill] [data-part=title]")?.textContent).toBe("Not sent: “Open my notes”");
  });

  it("leaves the line to Cloud voice while that has the microphone", () => {
    const open = state([{ type: "ui/open" }]);
    show({ ...open, liveVoice: { ...open.liveVoice, on: true } });
    expect(note().hidden).toBe(true);
  });

  it("goes without the key when none is set", () => {
    show = createView(root, () => {}, () => NO_KEY_LABELS, { available: true }, noHistory);
    show(inPanel(done));
    expect(note().textContent).toBe("Not listening. Click the mic to talk.");
    show(state([{ type: "ui/open" }]));
    expect(note().textContent).toBe("");
  });
});

describe("without voice", () => {
  const NO_VOICE = "Type what to do (voice is not available here)";
  const prompt = state([{ type: "ui/open" }]);
  const micOff = state([{ type: "ui/open" }, { type: "ui/toggleMic" }]);
  const opened = (inputs: OverlayInput[]): OverlayState => state([...inputs, { type: "ui/open" }]);
  const placeholder = (): string => (root.querySelector("textarea") as HTMLTextAreaElement).placeholder;

  beforeEach(() => {
    show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, false, noHistory);
  });

  it("asks for typing only, whether the mic is on or off", () => {
    show(prompt);
    expect(placeholder()).toBe(NO_VOICE);
    show(micOff);
    expect(placeholder()).toBe(NO_VOICE);
  });

  it("greys out the mic, says why, and never shows it pressed", () => {
    for (const shown of [prompt, micOff]) {
      show(shown);
      const mic = button("Microphone");
      expect([mic.disabled, mic.title, mic.getAttribute("aria-pressed")]).toEqual([
        true,
        "Voice is not available here",
        "false",
      ]);
    }
  });

  it("puts no key cap on the mic, though other buttons keep theirs", () => {
    show = createView(root, () => {}, () => keyLabels(defaultBindings("mac"), "mac"), false, noHistory);
    show(prompt);
    expect(button("Microphone").querySelector("kbd")).toBeNull();
    const act = [...root.querySelectorAll("button")].find((b) => b.firstChild?.textContent === "Act");
    expect(act?.querySelector("kbd")?.textContent).toBe("⌘1");
  });

  it("keeps the running and follow-up placeholders", () => {
    show(opened(started));
    expect(placeholder()).toBe("Change course: type and press Enter");
    show(opened([...started, { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    expect(placeholder()).toBe("Follow up");
  });
});

describe("a question's picture", () => {
  const PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
  const MISSING = "No picture of the area could be shown, so this cannot be allowed.";
  const QUESTION = "Allow clicks in this area of Ledger, again and again until the time limit, as long as the cell is lit?";
  const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Watching the window", dry: false }];
  const ask = (preview?: unknown, extra: Record<string, unknown> = {}): OverlayInput =>
    ({ type: "confirm", task: "t1", id: "c1", question: QUESTION, allow: "Allow", preview, ...extra }) as OverlayInput;
  const images = (): HTMLImageElement[] => [...root.querySelectorAll("img")];
  /** The question's own buttons, in the panel or the pill. */
  const buttons = (): string[] =>
    [...root.querySelectorAll("[data-part=ask-foot] .actions button, [data-part=pill] button")].map(
      (b) => b.textContent?.trim() || (b.getAttribute("aria-label") ?? ""),
    );
  const missing = (): HTMLElement | null => root.querySelector<HTMLElement>("[data-part=picture-missing]");

  /**
   * Where things are in the panel, as the test lays them out: every element has no height until placed, as in
   * jsdom. `later` waits for `look()`, as the page waits for its next frame.
   */
  const sight = (() => {
    let boxes = new Map<Element, { top: number; bottom: number }>();
    let queued: (() => void)[] = [];
    let hidden = false;
    let shown: (() => void)[] = [];
    let hiding: (() => void)[] = [];
    // A clock of its own: time passes only through `wait`, and runs the timers that fall due.
    let clock = 0;
    let timers: { at: number; run: () => void }[] = [];
    const seeing: Seeing = {
      edges: (node) => boxes.get(node) ?? { top: 0, bottom: 0 },
      later: (run) => void queued.push(run),
      hidden: () => hidden,
      onShown: (run) => void shown.push(run),
      onHidden: (run) => void hiding.push(run),
      now: () => clock,
      after: (ms, run) => void timers.push({ at: clock + ms, run }),
    };
    return {
      seeing,
      reset(): void {
        boxes = new Map();
        queued = [];
        hidden = false;
        shown = [];
        hiding = [];
        clock = 0;
        timers = [];
      },
      /** The page stops being visible (its window covered or minimised), or becomes visible again. */
      setHidden(now: boolean): void {
        hidden = now;
        if (now) hiding.forEach((run) => run());
        else shown.forEach((run) => run());
      },
      /** Lets `ms` pass, running each timer as it falls due. */
      wait(ms: number): void {
        const end = clock + ms;
        for (;;) {
          const next = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
          if (next === undefined) break;
          timers = timers.filter((t) => t !== next);
          clock = Math.max(clock, next.at);
          next.run();
        }
        clock = end;
      },
      /** Lets `ms` pass without running any timer, as a page whose timers run late (WebKit offscreen, a busy page). */
      late(ms: number): void {
        clock += ms;
      },
      /** Lets a part that is in view stay there long enough to count as seen. */
      dwell(): void {
        this.wait(SEEN_AFTER_MS);
      },
      /** Places each part, by selector, at [top, bottom]; the panel's scroll area is `body`, the question's pinned footer `actions`. */
      place(parts: Record<string, [number, number]>): void {
        const selectors: Record<string, string> = {
          body: "[data-part=panel-body]",
          actions: "[data-part=ask-foot]",
          question: "[data-part=question]",
          picture: "[data-part=ask] img",
          screenText: "[data-part=screen-text]",
        };
        for (const [name, [top, bottom]] of Object.entries(parts)) {
          const node = root.querySelector(selectors[name] ?? name);
          if (node === null) throw new Error(`nothing to place for ${name}`);
          boxes.set(node, { top, bottom });
        }
      },
      /** Runs what waited for the page to be laid out. */
      look(): void {
        const now = queued;
        queued = [];
        for (const run of now) run();
      },
      /** The person scrolls the panel's body. */
      scroll(): void {
        root.querySelector("[data-part=panel-body]")?.dispatchEvent(new Event("scroll"));
      },
    };
  })();

  /** Everything in plain view: a tall scroll area with the question, the picture and the text in it. */
  const allInView = (): void => {
    sight.place({ body: [0, 1000], actions: [960, 1000], question: [10, 100], picture: [110, 400] });
    if (root.querySelector("[data-part=screen-text]:not([hidden])") !== null) sight.place({ screenText: [410, 500] });
    sight.look();
    sight.dwell();
  };

  /** The view and the reducer together, as the controller joins them: the view's reports reach the state. */
  function live(inputs: OverlayInput[]): { current: () => OverlayState; handle: (input: OverlayInput) => void } {
    sight.reset();
    let current = state(inputs);
    const handle = (input: OverlayInput): void => {
      current = reduce(current, input);
      draw(current);
    };
    const draw = createView(
      root,
      (intent) => {
        intents.push(intent);
        if (intent.type === "picture") handle({ type: intent.shown ? "ui/pictureShown" : "ui/pictureFailed", id: intent.id });
        if (intent.type === "seen") handle({ type: "ui/partSeen", id: intent.id, part: intent.part });
        if (intent.type === "close" || intent.type === "open") handle({ type: `ui/${intent.type}` });
      },
      () => NO_KEY_LABELS,
      true,
      noHistory,
      sight.seeing,
    );
    root.replaceChildren();
    draw(current);
    return { current: () => current, handle };
  }

  const load = (image: HTMLImageElement | undefined, width: number, height: number): void => {
    Object.defineProperty(image, "naturalWidth", { value: width, configurable: true });
    Object.defineProperty(image, "naturalHeight", { value: height, configurable: true });
    image?.dispatchEvent(new Event("load"));
  };

  it("opens the panel, with the whole question, the picture and the buttons, and offers Allow only once it is shown", () => {
    const view = live([...working, ask(PNG)]);
    expect(root.querySelector("[data-part=panel]")).not.toBeNull();
    expect(text("[data-part=question]")).toBe(QUESTION);
    const [image] = images();
    expect(image?.getAttribute("src")).toBe(PNG);
    expect(image?.getAttribute("alt")).toBe("The area the clicks are limited to");
    // Before the picture is drawn there is nothing to allow.
    expect(buttons()).toContain("Skip");
    expect(buttons()).not.toContain("Allow");
    expect(routeShortcut("allow", view.current())).toBeNull();
    load(image, 480, 300);
    expect(view.current().confirm?.picture).toBe("shown");
    // Drawn, but not yet looked at in the panel.
    expect(buttons()).not.toContain("Allow");
    allInView();
    expect(view.current().confirm?.seen).toEqual(["picture", "question"]);
    expect(routeShortcut("allow", view.current())).toEqual({ type: "answer", allow: true });
    expect(() => button("Allow")).not.toThrow();
    expect(missing()?.hidden).toBe(true);
    const question = root.querySelector("[data-part=question]") as Node;
    expect(question.compareDocumentPosition(image as Node)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect((image as Node).compareDocumentPosition(button("Allow"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    button("Allow").click();
    expect(intents.at(-1)).toEqual({ type: "answer", allow: true });
  });

  it.each([
    ["a wrong prefix", "data:image/gif;base64,R0lGODlhAQABAAAAACw="],
    ["a javascript: URL", "javascript:alert(1)"],
    ["a remote URL", "https://example.com/a.png"],
    ["an SVG", "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="],
    ["characters that are not base64", 'data:image/png;base64,x" onerror="alert(1)'],
    ["one over the length limit", `data:image/png;base64,${"A".repeat(98_304)}`],
    ["a number", 7],
    ["the parser's mark for one that may not be shown", ""],
  ])("for %s, says no picture could be shown and offers no Allow", (_name, preview) => {
    const view = live([...working, ask(preview)]);
    expect(routeShortcut("allow", view.current())).toBeNull();
    expect(images()).toEqual([]);
    expect(text("[data-part=question]")).toBe(QUESTION);
    expect(missing()?.hidden).toBe(false);
    expect(missing()?.textContent).toBe(MISSING);
    expect(buttons()).toEqual(["Skip"]);
  });

  it.each<[string, (image: HTMLImageElement | undefined) => void]>([
    ["fails to load", (image) => image?.dispatchEvent(new Event("error"))],
    ["is wider than 1024 px", (image) => load(image, 1025, 300)],
    ["is taller than 1024 px", (image) => load(image, 300, 1025)],
    ["decodes to nothing", (image) => load(image, 0, 0)],
  ])("when the picture %s, says no picture could be shown and offers no Allow", (_name, happen) => {
    const view = live([...working, ask(PNG)]);
    happen(images()[0]);
    expect(view.current().confirm?.picture).toBe("missing");
    expect(routeShortcut("allow", view.current())).toBeNull();
    expect(routeShortcut("skip", view.current())).toEqual({ type: "answer", allow: false });
    expect(images()).toEqual([]);
    expect(missing()?.hidden).toBe(false);
    expect(missing()?.textContent).toBe(MISSING);
    expect(buttons()).toEqual(["Skip"]);
  });

  describe("a command to be read whole", () => {
    const command: OverlayInput = {
      type: "confirm", task: "t1", id: "c1", question: `Run in Terminal: "${"ls ".repeat(400)}; rm x"?`, allow: "Run", whole: true,
    };

    const run = (): HTMLButtonElement | undefined =>
      [...root.querySelectorAll<HTMLButtonElement>("[data-part=ask-foot] .actions button")].find((b) => b.textContent === "Run");

    it("offers Run only once all of a long command was scrolled through", () => {
      live([...working, command]);
      sight.place({ body: [0, 300], actions: [240, 300], question: [10, 900] });
      sight.look();
      sight.dwell();
      expect(root.querySelector("[data-part=question]")?.textContent).toContain('; rm x"?');
      expect(buttons()).toContain("Skip");
      expect(run()?.disabled).toBe(true);
      expect(root.querySelector("[data-part=ask-foot]")?.textContent).toContain("Show the rest");
      const at = (scrolled: number): void => {
        sight.place({ question: [10 - scrolled, 900 - scrolled] });
        sight.scroll();
        sight.dwell();
      };
      at(710); // a jump to its end: what is between was not in view
      expect(run()?.disabled).toBe(true);
      at(470);
      expect(run()?.disabled).toBe(true);
      at(230);
      expect(run()?.disabled).toBe(false);
    });

    it("offers no Run in the pill", () => {
      const { handle } = live([...working, command]);
      handle({ type: "ui/close" });
      expect(buttons()).not.toContain("Run");
      expect(root.textContent).toContain("Open the panel to review");
    });
  });

  describe("below the fold", () => {
    const SCREEN = ["Invoices", "Row 3 · Paid"];
    /** A scroll area 300 px tall whose bottom 40 px the question's buttons cover; `by` is how far it is scrolled. */
    const layout = (by: number): void => {
      sight.place({
        body: [0, 300],
        actions: [260, 300],
        question: [10 - by, 120 - by],
        picture: [130 - by, 430 - by],
        screenText: [440 - by, 500 - by],
      });
    };

    it("offers Allow only once the picture, the question and the window's text have each been in view", () => {
      const view = live([...working, ask(PNG, { screen_text: SCREEN })]);
      load(images()[0], 480, 600);
      layout(0);
      sight.look();
      sight.dwell();
      // The question is in view, the top of the picture too, but not its bottom, nor the window's text.
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(routeKey({ place: "Cmd+Enter", letter: "Cmd+Enter", typed: true }, defaultBindings("mac"), "mac", view.current())).toBeNull();
      // Scrolled so the window's text sits under the buttons: the picture's bottom is now in view, the text is not.
      layout(205);
      sight.scroll();
      sight.dwell();
      expect(view.current().confirm?.seen).toEqual(["question", "picture"]);
      expect(buttons()).toEqual(["Skip"]);
      // Scrolled further: the text is above the buttons.
      layout(250);
      sight.scroll();
      sight.dwell();
      expect(view.current().confirm?.seen).toEqual(["question", "picture", "screenText"]);
      expect(buttons()).toEqual(["Allow", "Skip"]);
      expect(routeKey({ place: "Cmd+Enter", letter: "Cmd+Enter", typed: true }, defaultBindings("mac"), "mac", view.current())).toEqual({ type: "answer", allow: true });
    });

    it("never offers Allow while nothing has any height, as when the panel is not laid out", () => {
      const view = live([...working, ask(PNG, { screen_text: SCREEN })]);
      load(images()[0], 480, 300);
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      expect(buttons()).toEqual(["Skip"]);
    });

    it("counts nothing seen before the picture is drawn", () => {
      const view = live([...working, ask(PNG)]);
      layout(0);
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
    });
  });

  it("counts nothing seen while the page is hidden, and looks again once it can be seen", () => {
    const view = live([...working, ask(PNG)]);
    load(images()[0], 480, 300);
    sight.setHidden(true);
    allInView();
    sight.scroll();
    expect(view.current().confirm?.seen).toEqual([]);
    expect(buttons()).toEqual(["Skip"]);
    sight.setHidden(false);
    sight.dwell();
    expect(view.current().confirm?.seen).toEqual(["picture", "question"]);
    expect(buttons()).toEqual(["Allow", "Skip"]);
  });

  it("must be drawn and seen again after the panel is collapsed and opened, and Cmd+Enter does nothing meanwhile", () => {
    const view = live([...working, ask(PNG)]);
    load(images()[0], 480, 300);
    allInView();
    expect(buttons()).toContain("Allow");
    const first = images()[0];
    button("Collapse").click();
    expect(view.current().view).toBe("pill");
    expect(view.current().confirm).toMatchObject({ picture: "pending", seen: [] });
    expect(routeKey({ place: "Cmd+Enter", letter: "Cmd+Enter", typed: true }, defaultBindings("mac"), "mac", view.current())).toBeNull();
    expect(routeShortcut("allow", view.current())).toBeNull();
    // A late load of the picture let go of says nothing.
    load(first, 480, 300);
    expect(view.current().confirm?.picture).toBe("pending");
    button("Expand").click();
    const second = images()[0];
    expect(second).not.toBe(first);
    expect(buttons()).toEqual(["Skip"]);
    load(second, 480, 300);
    expect(buttons()).toEqual(["Skip"]);
    allInView();
    expect(buttons()).toEqual(["Allow", "Skip"]);
  });

  it("is drawn at a picture of exactly 1024 px each way", () => {
    const view = live([...working, ask(PNG)]);
    load(images()[0], 1024, 1024);
    expect(view.current().confirm?.picture).toBe("shown");
  });

  it("is never drawn from a state that holds a bad one", () => {
    const asked = { ...state([...working, ask(PNG)]) };
    show({ ...asked, confirm: { ...(asked.confirm as NonNullable<OverlayState["confirm"]>), preview: "javascript:alert(1)" } });
    expect(images()).toEqual([]);
  });

  it.each<[string, unknown]>([
    ["a valid one", PNG],
    ["an invalid one", "javascript:alert(1)"],
  ])("with %s, is never in the pill, which shows neither it nor Allow", (_name, preview) => {
    show(state([...working, ask(preview), { type: "ui/close" }]));
    expect(root.querySelector("[data-part=pill]")).not.toBeNull();
    expect(root.querySelector("[data-part=pill] img")).toBeNull();
    expect(text("[data-part=title]")).toBe("Open the panel to review");
    expect(buttons()).not.toContain("Allow");
    expect(root.innerHTML).not.toContain("base64");
    button("Expand").click();
    expect(intents.at(-1)).toEqual({ type: "open" });
  });

  it("leaves a question without a picture as it was, in the pill, with Allow", () => {
    show(state([...working, ask()]));
    expect(root.querySelector("[data-part=pill]")).not.toBeNull();
    expect(text("[data-part=title]")).toBe(QUESTION);
    expect(() => button("Allow")).not.toThrow();
    show(state([...working, ask(), { type: "ui/open" }]));
    expect(missing()?.hidden).toBe(true);
    expect(() => button("Allow")).not.toThrow();
  });

  it("shows the bridge's question, the text in the area and the assistant's words in their own labelled blocks, as text", () => {
    const screen_text = ["<b>Row 3</b>", '<img src=x onerror="alert(1)">'];
    const target = "the <script>alert(1)</script> cell";
    live([...working, ask(PNG, { screen_text, target })]);
    const block = (part: string): HTMLElement => root.querySelector(`[data-part=${part}]`) as HTMLElement;
    expect(block("question-block").querySelector(".ask-label")?.textContent).toBe("openSkydive");
    expect(block("screen-text").querySelector(".ask-label")?.textContent).toBe("Text in the area, as read from your window");
    expect(block("target").querySelector(".ask-label")?.textContent).toBe("The assistant describes it as");
    expect([...block("screen-text").querySelectorAll("li")].map((li) => li.textContent)).toEqual(screen_text);
    expect(block("target").querySelector(".target-text")?.textContent).toBe(`“${target}”`);
    // Rendered literally: no element came from the text.
    expect(root.querySelector("[data-part=ask] b, [data-part=ask] script")).toBeNull();
    expect(root.querySelectorAll("img")).toHaveLength(1);
    // Three separate blocks, not one inside another.
    for (const [a, b] of [["question-block", "screen-text"], ["screen-text", "target"], ["question-block", "target"]] as const) {
      expect(block(a).contains(block(b))).toBe(false);
      expect(block(b).contains(block(a))).toBe(false);
    }
  });

  it("shows neither block when the screen text or the target broke their limits, and cannot be allowed", () => {
    const view = live([...working, ask(PNG, { screen_text: ["x".repeat(81)], target: "y".repeat(201) })]);
    expect(missing()?.hidden).toBe(false);
    expect(images()).toEqual([]);
    expect(buttons()).toEqual(["Skip"]);
    expect(routeShortcut("allow", view.current())).toBeNull();
    expect(root.querySelector<HTMLElement>("[data-part=screen-text]")?.hidden).toBe(true);
    expect(root.querySelector<HTMLElement>("[data-part=target]")?.hidden).toBe(true);
    expect(root.textContent).not.toContain("x".repeat(81));
  });

  it.each<[string, OverlayInput]>([
    ["the question is answered", { type: "ui/answer", allow: false }],
    ["the task is stopped", { type: "stopped", task: "t1" }],
    ["the task is done", { type: "done", task: "t1", summary: "Clicked it", steps: 2 }],
  ])("goes when %s", (_name, input) => {
    show(state([...working, ask(PNG)]));
    expect(images()).toHaveLength(1);
    show(state([...working, ask(PNG), input]));
    expect(root.querySelector("img")).toBeNull();
    expect(root.innerHTML).not.toContain("base64");
  });

  it("is let go when the panel gives way to the pill", () => {
    show(state([...working, ask(PNG)]));
    const inPanel = images()[0];
    show(state([...working, ask(PNG), { type: "ui/close" }]));
    expect(inPanel?.isConnected).toBe(false);
    expect(inPanel?.hasAttribute("src")).toBe(false);
  });

  describe("taller than the panel: the scroll hint and Show the rest", () => {
    const SCREEN = ["Invoices", "Row 3 · Paid"];
    const HINT = "Scroll down to see the whole question; Take over appears once you have.";
    const takeOver = (extra: Record<string, unknown> = {}): OverlayInput =>
      ask(PNG, { allow: "Take over", screen_text: SCREEN, ...extra });
    const hint = (): HTMLElement | null => root.querySelector<HTMLElement>("[data-part=scroll-hint]");
    const showRest = (): HTMLButtonElement | null => root.querySelector<HTMLButtonElement>("[data-part=show-rest]");
    const seenIntents = (): Intent[] => intents.filter((intent) => intent.type === "seen");

    /**
     * The panel body as a scroll area 300 px tall over `height` px of content, its footer (hint and buttons) pinned
     * over its bottom 60 px. Setting `scrollTop` clamps as a browser does, and moves nothing until `follow()`.
     */
    function scrollArea(height: number): { body: HTMLElement; follow: (parts: Record<string, [number, number]>) => void } {
      const body = root.querySelector("[data-part=panel-body]") as HTMLElement;
      let top = 0;
      Object.defineProperty(body, "clientHeight", { value: 300, configurable: true });
      Object.defineProperty(body, "scrollHeight", { value: height, configurable: true });
      Object.defineProperty(body, "scrollTop", {
        configurable: true,
        get: () => top,
        set: (to: number) => void (top = Math.max(0, Math.min(height - 300, to))),
      });
      Object.defineProperty(root.querySelector("[data-part=ask-foot]"), "offsetHeight", { value: 60, configurable: true });
      return {
        body,
        /**
         * Lays the parts out at the current scroll position, then the browser's scroll event comes, and the person
         * stays there for SEEN_AFTER_MS.
         */
        follow(parts) {
          const moved = Object.fromEntries(Object.entries(parts).map(([name, [a, b]]) => [name, [a - top, b - top]]));
          sight.place({ body: [0, 300], actions: [240, 300], ...moved } as Record<string, [number, number]>);
          sight.scroll();
          sight.dwell();
        },
      };
    }
    const PARTS: Record<string, [number, number]> = { question: [10, 120], picture: [130, 430], screenText: [440, 500] };

    /** A question whose picture is drawn and looked at once, at the top: only the question is seen. */
    function tall(height = 560, extra: Record<string, unknown> = {}): ReturnType<typeof live> & ReturnType<typeof scrollArea> {
      const view = live([...working, takeOver(extra)]);
      load(images()[0], 480, 600);
      const area = scrollArea(height);
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.look();
      sight.dwell();
      return { ...view, ...area };
    }

    it("says to scroll while Allow is withheld for parts not yet in view, and offers Show the rest", () => {
      const view = tall();
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain(HINT);
      expect(showRest()?.textContent).toBe("Show the rest");
      expect(showRest()?.disabled).toBe(false);
      // Near the question's buttons: in the same pinned footer, above them.
      const foot = root.querySelector("[data-part=ask-foot]") as HTMLElement;
      expect(foot.contains(hint())).toBe(true);
      expect(foot.firstElementChild).toBe(hint());
    });

    it("names the question's own allow button, not Take over", () => {
      tall(560, { allow: "Start clicking" });
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain("Scroll down to see the whole question; Start clicking appears once you have.");
      expect(hint()?.textContent).not.toContain("Take over");
    });

    it("says nothing before the parts were first looked for, as right after the picture is drawn", () => {
      live([...working, takeOver()]);
      load(images()[0], 480, 600);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()).toBeNull();
    });

    it("scrolls towards what is not seen, a page at most, reports nothing seen by itself, and goes once Allow is offered", () => {
      const view = tall();
      const before = seenIntents().length;
      showRest()?.click();
      // Scrolled down until the picture's bottom is 8 px inside the visible band (430 - 240 + 8), within one page
      // (300 - 60 covered - 24 kept); but nothing moved into view yet as far as the view knows: only the visibility
      // check, on the scroll event, decides what was seen.
      expect(view.body.scrollTop).toBe(198);
      expect(seenIntents()).toHaveLength(before);
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(buttons()).toEqual(["Skip"]);
      view.follow(PARTS);
      expect(view.current().confirm?.seen).toEqual(["question", "picture"]);
      expect(hint()).not.toBeNull();
      showRest()?.click();
      expect(view.body.scrollTop).toBe(260);
      expect(view.current().confirm?.seen).toEqual(["question", "picture"]);
      view.follow(PARTS);
      expect(view.current().confirm?.seen).toEqual(["question", "picture", "screenText"]);
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(hint()).toBeNull();
      expect(showRest()).toBeNull();
    });

    it("never puts Show the rest where Take over appears, however often it is pressed", () => {
      const view = tall();
      const pressed: HTMLButtonElement[] = [];
      for (let i = 0; i < 10 && showRest() !== null; i += 1) {
        const rest = showRest() as HTMLButtonElement;
        // Its own line, above the answer buttons, at the far end from the first answer button; never in their row.
        expect(rest.parentElement).toBe(hint());
        expect(hint()?.lastElementChild).toBe(rest);
        expect(rest.closest(".actions")).toBeNull();
        expect(hint()?.nextElementSibling).toBe(root.querySelector("[data-part=ask-foot] > .actions"));
        pressed.push(rest);
        rest.click();
        view.follow(PARTS);
      }
      const allow = button("Take over");
      expect(pressed.length).toBeGreaterThan(0);
      for (const rest of pressed) {
        expect(rest).not.toBe(allow);
        expect(rest.isConnected).toBe(false);
      }
      // Take over takes the first slot of the buttons row, which Show the rest never had: the line Show the rest was in
      // is gone, so what is now where it was is not Take over.
      expect(allow.parentElement?.firstElementChild).toBe(allow);
      expect(root.querySelector("[data-part=ask-foot]")?.firstElementChild).toBe(allow.parentElement);
    });

    it("after a jump to the bottom past parts not seen, says to scroll up and scrolls up to them", () => {
      // A question longer than the area, then a jump straight to the bottom: the question's end and the picture's top
      // were never in view, so Allow stays away; they are above, so the hint and the button go up.
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const area = scrollArea(1120);
      const parts: Record<string, [number, number]> = { question: [10, 280], picture: [290, 990], screenText: [1000, 1060] };
      area.follow(parts);
      sight.look();
      expect(hint()?.textContent).toContain("Scroll down to see the whole question;");
      area.body.scrollTop = 10_000;
      area.follow(parts);
      expect(area.body.scrollTop).toBe(820);
      expect(view.current().confirm?.seen).toEqual(["screenText"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain("Scroll up to see the whole question; Take over appears once you have.");
      expect(showRest()?.disabled).toBe(false);
      const tops: number[] = [];
      for (let i = 0; i < 10 && showRest() !== null; i += 1) {
        const before = seenIntents().length;
        const rest = showRest() as HTMLButtonElement;
        expect(rest.parentElement).toBe(hint());
        rest.click();
        // Up by one page at most (240 visible - 24 kept), and nothing reported seen by the press itself.
        expect(seenIntents()).toHaveLength(before);
        tops.push(area.body.scrollTop);
        area.follow(parts);
      }
      expect(tops).toEqual([604, 388, 172]);
      expect(view.current().confirm?.seen).toEqual(["screenText", "picture", "question"]);
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(showRest()).toBeNull();
    });

    it("cannot be pressed when nothing can scroll towards a part not seen", () => {
      // The text is under the footer and the area cannot scroll: the button can bring nothing into view.
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      scrollArea(300);
      sight.place({ body: [0, 300], actions: [240, 300], question: [10, 100], picture: [110, 230], screenText: [235, 290] });
      sight.look();
      sight.dwell();
      expect(view.current().confirm?.seen).toEqual(["picture", "question"]);
      expect(hint()).not.toBeNull();
      expect(showRest()?.disabled).toBe(true);
      expect(hint()?.textContent).toContain("Scroll to see the whole question;");
    });

    it("counts nothing seen while the footer covers the whole visible area", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      sight.place({ body: [0, 300], actions: [0, 300], ...PARTS });
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      // A footer taller than the area, starting above it, covers it all too.
      sight.place({ actions: [-40, 300] });
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      expect(buttons()).toEqual(["Skip"]);
    });

    it("says nothing when the whole question fits and Take over is offered at once", () => {
      live([...working, takeOver()]);
      load(images()[0], 480, 300);
      allInView();
      sight.place({ screenText: [410, 500] });
      sight.scroll();
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(hint()).toBeNull();
    });

    it("says nothing for a question without a picture, or one whose picture could not be shown", () => {
      show(state([...working, ask(), { type: "ui/open" }]));
      expect(button("Allow")).toBeDefined();
      expect(hint()).toBeNull();
      live([...working, takeOver()]);
      images()[0]?.dispatchEvent(new Event("error"));
      sight.place({ body: [0, 300], actions: [240, 300] });
      sight.look();
      sight.scroll();
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()).toBeNull();
    });

    it("says nothing while the page cannot be seen, and says it again once it can", () => {
      const view = tall();
      expect(hint()).not.toBeNull();
      sight.setHidden(true);
      view.handle({ type: "ui/tick", at: 5_000 });
      expect(hint()).toBeNull();
      sight.setHidden(false);
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(hint()).not.toBeNull();
    });

    it("says nothing on a hidden page even after a look, since Allow is withheld only for being hidden", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      sight.setHidden(true);
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      expect(hint()).toBeNull();
    });

    it("keeps keyboard focus on Show the rest while it comes and goes, then in the question, never on Take over", () => {
      const view = tall();
      showRest()?.focus();
      // The rest comes into view and waits there, so the hint goes; it leaves before its time, so the hint is back.
      view.body.scrollTop = 230;
      sight.place({ body: [0, 300], actions: [270, 300], question: [-220, -110], picture: [-100, 200], screenText: [210, 270] });
      sight.scroll();
      expect(hint()).toBeNull();
      expect(document.activeElement).toBe(root.querySelector("[data-part=question]"));
      view.body.scrollTop = 0;
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.scroll();
      expect(document.activeElement).toBe(showRest());
      for (let i = 0; i < 10 && showRest() !== null; i += 1) {
        const rest = showRest() as HTMLButtonElement;
        // Pressing it again with the keyboard still works: focus did not fall back to the page in between.
        expect(document.activeElement).toBe(rest);
        rest.click();
        view.follow(PARTS);
      }
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(document.activeElement).toBe(root.querySelector("[data-part=question]"));
      expect(document.activeElement).not.toBe(button("Take over"));
    });

    it("does not give a new question's Show the rest the focus the last question's had", () => {
      const view = tall();
      showRest()?.focus();
      // A new question comes while the hint has the focus; once its picture is drawn and its parts are looked for, its
      // own hint comes, which must not take the focus the last question's Show the rest had.
      view.handle(takeOver({ id: "c2" }));
      load(images()[0], 480, 600);
      expect(view.current().confirm?.id).toBe("c2");
      expect(hint()).toBeNull();
      const moved = document.activeElement;
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.look();
      sight.dwell();
      expect(hint()).not.toBeNull();
      expect(document.activeElement).toBe(moved);
      expect(document.activeElement).not.toBe(showRest());
    });

    it("does not take focus that is elsewhere when the hint goes", () => {
      const view = tall();
      view.body.tabIndex = -1;
      view.body.focus();
      showRest()?.click();
      view.follow(PARTS);
      showRest()?.click();
      view.follow(PARTS);
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(document.activeElement).toBe(view.body);
    });

    /** Live regions whose words changed since the last call, by their words: what a screen reader would say. */
    function listen(): () => string[] {
      const watch = new MutationObserver(() => undefined);
      watch.observe(root, { childList: true, subtree: true, characterData: true });
      return () => {
        const regions = new Set<Element>();
        for (const record of watch.takeRecords()) {
          const inside = (record.target instanceof Element ? record.target : record.target.parentElement)?.closest("[role=status]");
          if (inside) regions.add(inside);
          for (const node of record.addedNodes) {
            if (!(node instanceof Element)) continue;
            for (const region of [node, ...node.querySelectorAll("[role=status]")]) {
              if (region.matches("[role=status]")) regions.add(region);
            }
          }
        }
        return [...regions]
          .filter((region) => region.isConnected)
          .map((region) => region.textContent ?? "")
          .filter((words) => words.includes("see the whole question"));
      };
    }

    it("tells a screen reader the hint once, not again each time it comes back with the same words", () => {
      const said = listen();
      const view = tall();
      expect(said()).toEqual([expect.stringContaining(HINT)]);
      // The rest comes into view and waits there, so the hint goes; it leaves before its time, so the hint is back.
      view.body.scrollTop = 230;
      sight.place({ body: [0, 300], actions: [270, 300], question: [-220, -110], picture: [-100, 200], screenText: [210, 270] });
      sight.scroll();
      expect(hint()).toBeNull();
      view.body.scrollTop = 0;
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.scroll();
      expect(hint()?.textContent).toContain(HINT);
      expect(said()).toEqual([]);
      // Once Take over is offered, nothing about scrolling is left for a screen reader to read, and nothing is said.
      showRest()?.click();
      view.follow(PARTS);
      showRest()?.click();
      view.follow(PARTS);
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(said()).toEqual([]);
      expect(root.textContent).not.toContain("see the whole question");
    });

    it("tells a screen reader the hint again when its words change", () => {
      live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const area = scrollArea(1120);
      const parts: Record<string, [number, number]> = { question: [10, 280], picture: [290, 990], screenText: [1000, 1060] };
      area.follow(parts);
      sight.look();
      const said = listen();
      area.body.scrollTop = 10_000;
      area.follow(parts);
      expect(said()).toEqual([expect.stringContaining("Scroll up to see the whole question")]);
    });
  });

  describe("a part counts as seen only once it has stayed in view", () => {
    const SCREEN = ["Invoices", "Row 3 · Paid"];
    const takeOver = (extra: Record<string, unknown> = {}): OverlayInput => ask(PNG, { allow: "Take over", screen_text: SCREEN, ...extra });
    const hint = (): HTMLElement | null => root.querySelector<HTMLElement>("[data-part=scroll-hint]");
    const body = (): HTMLElement => root.querySelector("[data-part=panel-body]") as HTMLElement;
    /** A 300 px scroll area over `height` px, its footer pinned over the bottom 60 px; parts laid out at the scroll. */
    function area(height: number): (parts: Record<string, [number, number]>) => void {
      let top = 0;
      Object.defineProperty(body(), "clientHeight", { value: 300, configurable: true });
      Object.defineProperty(body(), "scrollHeight", { value: height, configurable: true });
      Object.defineProperty(body(), "scrollTop", {
        configurable: true,
        get: () => top,
        set: (to: number) => void (top = Math.max(0, Math.min(height - 300, to))),
      });
      return (parts) => {
        const moved = Object.fromEntries(Object.entries(parts).map(([name, [a, b]]) => [name, [a - top, b - top]]));
        sight.place({ body: [0, 300], actions: [240, 300], ...moved } as Record<string, [number, number]>);
        sight.scroll();
      };
    }
    const PARTS: Record<string, [number, number]> = { question: [10, 120], picture: [130, 430], screenText: [440, 500] };
    const seen = (view: { current: () => OverlayState }): string[] => [...(view.current().confirm?.seen ?? [])].sort();

    it("is not seen when it was in view for less than SEEN_AFTER_MS, then scrolled away", () => {
      // On a Mac (12-18) a question in view for a frame or two, then scrolled out, counted as seen, and Take over came
      // with the question out of view.
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.wait(100);
      body().scrollTop = 200;
      lay(PARTS);
      sight.wait(2000);
      expect(seen(view)).not.toContain("question");
    });

    it("is seen once it has stayed in view for SEEN_AFTER_MS, with no scroll in between", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      area(560)(PARTS);
      sight.look();
      sight.wait(SEEN_AFTER_MS - 1);
      expect(seen(view)).toEqual([]);
      sight.wait(1);
      expect(seen(view)).toEqual(["question"]);
    });

    it("keeps counting while the panel scrolls, as long as the part stays in view", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.wait(300);
      body().scrollTop = 5;
      lay(PARTS);
      sight.wait(200);
      expect(seen(view)).toEqual(["question"]);
    });

    it("starts again when the part leaves the area and comes back", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.wait(300);
      body().scrollTop = 200;
      lay(PARTS);
      sight.wait(50);
      body().scrollTop = 0;
      lay(PARTS);
      sight.wait(400);
      expect(seen(view)).toEqual([]);
      sight.wait(100);
      expect(seen(view)).toEqual(["question"]);
    });

    it("does not count a part a late look finds gone, however long ago its wait began", () => {
      // From a review (headless Chrome, real timers and scroll events): in view from 0 ms, out of view at 495.9 ms, the
      // scroll event handled at 507.5 ms. When it left is not known, so its wait is thrown away.
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.late(495);
      body().scrollTop = 200;
      sight.late(12);
      lay(PARTS);
      expect(seen(view)).toEqual([]);
      sight.wait(2000);
      expect(seen(view)).not.toContain("question");
    });

    it("does not count a part that leaves before its time, when no timer ran meanwhile", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.late(300);
      body().scrollTop = 200;
      lay(PARTS);
      expect(seen(view)).toEqual([]);
      sight.wait(2000);
      expect(seen(view)).not.toContain("question");
    });

    it("does not count time the page was hidden, when it leaves after the page is shown again", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.late(300);
      sight.setHidden(true);
      sight.late(1000);
      sight.setHidden(false);
      sight.late(100);
      body().scrollTop = 200;
      lay(PARTS);
      expect(seen(view)).toEqual([]);
      sight.wait(2000);
      expect(seen(view)).not.toContain("question");
    });

    it("starts again when Show all steps pushes a part out, with no scroll or resize of the area", () => {
      // From a review: the steps unfolded above the question moved it out of view, nothing looked, and the look due
      // at the end of its wait found it gone and counted it, the wait never broken.
      const steps = [2, 3, 4].map((n): OverlayInput => ({ type: "step", task: "t1", n, title: `Step ${n}`, dry: false }));
      const view = live([...working, ...steps, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.wait(150);
      sight.place({ body: [0, 300], actions: [240, 300], question: [310, 420], picture: [430, 730], screenText: [740, 800] });
      const stepsMore = root.querySelector<HTMLButtonElement>("[data-part=steps-more]");
      expect(stepsMore).not.toBeNull();
      stepsMore!.click();
      sight.wait(2000);
      expect(seen(view)).not.toContain("question");
    });

    it("starts again when the page is hidden while it waits", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      area(560)(PARTS);
      sight.look();
      sight.wait(300);
      sight.setHidden(true);
      sight.wait(1000);
      sight.setHidden(false);
      sight.wait(300);
      expect(seen(view)).toEqual([]);
      sight.wait(200);
      expect(seen(view)).toEqual(["question"]);
    });

    it("counts parts in view together at the same time: one wait for a question that fits", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 300);
      sight.place({ body: [0, 1000], actions: [960, 1000], question: [10, 100], picture: [110, 400], screenText: [410, 500] });
      sight.look();
      expect(buttons()).toEqual(["Skip"]);
      sight.wait(SEEN_AFTER_MS);
      expect(seen(view)).toEqual(["picture", "question", "screenText"]);
      expect(buttons()).toEqual(["Take over", "Skip"]);
    });

    it("needs the top and the bottom of a part taller than the panel each to stay in view", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.dwell();
      // The picture's top was in view long enough; its bottom never was.
      expect(seen(view)).toEqual(["question"]);
      body().scrollTop = 200;
      lay(PARTS);
      sight.wait(SEEN_AFTER_MS - 1);
      expect(seen(view)).toEqual(["question"]);
      sight.wait(1);
      expect(seen(view)).toEqual(["picture", "question"]);
    });

    it("does not count a part taller than the panel whose middle was jumped over", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const showRest = (): HTMLButtonElement | null => root.querySelector<HTMLButtonElement>("[data-part=show-rest]");
      const parts: Record<string, [number, number]> = { question: [10, 1200], picture: [1210, 1300], screenText: [1310, 1350] };
      const lay = area(1420);
      lay(parts);
      sight.look();
      sight.dwell();
      body().scrollTop = 1120; // straight to the end of it
      lay(parts);
      sight.dwell();
      expect(seen(view)).toEqual(["picture", "screenText"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain("Scroll up");
      for (let i = 0; i < 10 && showRest() !== null; i += 1) {
        showRest()?.click();
        lay(parts);
        sight.dwell();
      }
      expect(seen(view)).toEqual(["picture", "question", "screenText"]);
      expect(buttons()).toEqual(["Take over", "Skip"]);
    });

    it("starts a part again when it is laid out at another height", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(900);
      lay({ question: [10, 400], picture: [410, 420], screenText: [430, 440] });
      sight.look();
      sight.dwell(); // its first 230 px
      body().scrollTop = 230;
      const narrow: Record<string, [number, number]> = { question: [10, 460], picture: [470, 480], screenText: [490, 500] };
      lay(narrow); // the panel became narrower: other lines are in those 230 px now
      sight.dwell();
      body().scrollTop = 300;
      lay(narrow);
      sight.dwell();
      expect(seen(view)).toEqual(["picture", "screenText"]);
    });

    it("says nothing about scrolling while every part not yet seen is in view and only waiting", () => {
      live([...working, takeOver()]);
      load(images()[0], 480, 300);
      sight.place({ body: [0, 300], actions: [240, 300], question: [10, 60], picture: [70, 180], screenText: [190, 230] });
      sight.look();
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()).toBeNull();
      sight.dwell();
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(hint()).toBeNull();
    });

    it("starts from nothing for a new question", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const lay = area(560);
      lay(PARTS);
      sight.look();
      sight.wait(300);
      view.handle({ type: "ui/answer", allow: false });
      view.handle(takeOver({ id: "c2" }));
      load(images()[0], 480, 600);
      lay(PARTS);
      sight.look();
      sight.wait(300);
      expect(view.current().confirm?.id).toBe("c2");
      expect(seen(view)).toEqual([]);
      sight.wait(200);
      expect(seen(view)).toEqual(["question"]);
    });
  });

  describe("an earlier request in the history, while a question is open", () => {
    const LONG = `Open the ledger, ${"find every unpaid invoice from last quarter and mark it, ".repeat(6)}then tell me`;
    const LONG_QUESTION = `${QUESTION}\n${"Only inside the outline. ".repeat(12)}`;
    const followed = (inputs: OverlayInput[]): OverlayInput[] => [
      { type: "ui/open" },
      { type: "ui/submit", task: "t1", text: LONG, at: 0 },
      { type: "done", task: "t1", summary: "Marked 4", steps: 3 },
      { type: "ui/open" },
      { type: "ui/submit", task: "t2", text: "Now click the lit cell", at: 1 },
      // A follow-up stays in the conversation's task.
      { type: "step", task: "t1", n: 1, title: "Watching the window", dry: false },
      ...inputs,
    ];
    const request = (): HTMLElement => root.querySelector("[data-part=turns] .turn-request") as HTMLElement;
    const more = (): HTMLButtonElement | null => root.querySelector<HTMLButtonElement>("[data-part=turn-more]");
    /** jsdom lays nothing out: a folded request is made to report itself cut off, as two lines of a long one are. */
    const cutOff = (node: HTMLElement): void => {
      Object.defineProperty(node, "scrollHeight", { configurable: true, get: () => (node.hasAttribute("data-folded") ? 120 : 40) });
      Object.defineProperty(node, "clientHeight", { configurable: true, get: () => 40 });
    };

    it("is folded to two lines, with Show all to unfold it; the question is never folded", () => {
      const confirm = { type: "confirm", task: "t1", id: "c1", question: LONG_QUESTION, allow: "Take over", preview: PNG } as OverlayInput;
      live(followed([confirm]));
      cutOff(request());
      sight.look();
      expect(request().getAttribute("data-folded")).toBe("true");
      expect(request().textContent).toBe(LONG);
      expect(more()?.textContent).toBe("Show all");
      expect(more()?.getAttribute("aria-expanded")).toBe("false");
      // The question is shown whole, never folded.
      expect(text("[data-part=question]")).toBe(LONG_QUESTION.trim());
      expect(root.querySelector("[data-part=ask] [data-folded]")).toBeNull();
      more()?.click();
      expect(request().hasAttribute("data-folded")).toBe(false);
      expect(more()?.textContent).toBe("Show less");
      expect(more()?.getAttribute("aria-expanded")).toBe("true");
      more()?.click();
      expect(request().getAttribute("data-folded")).toBe("true");
    });

    it("unfolded, makes the panel look again: a part it pushes out does not count as seen", () => {
      // As with Show all steps (from a review): unfolding moves the question with no scroll and no change to the
      // area's size, and the look due at the end of its wait must not find it gone and count it.
      const confirm = { type: "confirm", task: "t1", id: "c1", question: QUESTION, allow: "Take over", preview: PNG } as OverlayInput;
      const view = live(followed([confirm]));
      load(images()[0], 480, 300);
      cutOff(request());
      sight.place({ body: [0, 300], actions: [240, 300], question: [60, 120], picture: [130, 230] });
      sight.look();
      sight.wait(150);
      expect(more()).not.toBeNull();
      sight.place({ body: [0, 300], actions: [240, 300], question: [310, 370], picture: [380, 480] });
      more()!.click();
      sight.wait(2000);
      expect(view.current().confirm?.seen ?? []).not.toContain("question");
    });

    it("offers no Show all for a request that fits in two lines", () => {
      live(followed([{ type: "confirm", task: "t1", id: "c1", question: QUESTION, allow: "Take over", preview: PNG } as OverlayInput]));
      sight.look();
      expect(request().getAttribute("data-folded")).toBe("true");
      expect(more()).toBeNull();
    });

    it("is not folded while no question is open", () => {
      live(followed([{ type: "ui/open" }]));
      sight.look();
      expect(request().hasAttribute("data-folded")).toBe(false);
      expect(more()).toBeNull();
      expect(request().textContent).toBe(LONG);
    });
  });
});

describe("the steps, while a question is open", () => {
  const steps = Array.from({ length: 5 }, (_, i): OverlayInput => ({ type: "step", task: "t1", n: i + 1, title: `Step ${i + 1}`, dry: false }));
  const ask: OverlayInput = { type: "confirm", task: "t1", id: "c1", question: "Take over your mouse and keyboard?", allow: "Take over" } as OverlayInput;
  const shownRows = (): string[] =>
    [...root.querySelectorAll<HTMLElement>("[data-part=steps] li")].filter((row) => !row.hidden).map((row) => row.textContent ?? "");
  const more = (): HTMLButtonElement | null => root.querySelector<HTMLButtonElement>("[data-part=steps-more]:not([hidden])");

  it("are folded to the last one, so the question opens near the top; Show all steps unfolds them", () => {
    // On Linux, Windows and a Mac (12-18) the take-over question opened under the steps, and its picture went below
    // the panel: Take over came only after scrolling or "Show the rest", and recording scripts missed it.
    show(state([...started, ...steps, ask, { type: "ui/open" }]));
    expect(shownRows()).toEqual(["Step 5"]);
    expect(more()?.textContent).toBe("Show all 5 steps");
    expect(more()?.getAttribute("aria-expanded")).toBe("false");
    more()?.click();
    expect(shownRows()).toEqual(["Step 1", "Step 2", "Step 3", "Step 4", "Step 5"]);
    expect(more()?.textContent).toBe("Show less");
    expect(more()?.getAttribute("aria-expanded")).toBe("true");
    more()?.click();
    expect(shownRows()).toEqual(["Step 5"]);
  });

  it("are all shown again once the question is answered, and while none is open", () => {
    show(state([...started, ...steps, { type: "ui/open" }]));
    expect(shownRows()).toHaveLength(5);
    expect(more()).toBeNull();
    show(state([...started, ...steps, ask, { type: "ui/open" }, { type: "ui/answer", allow: false }, { type: "ui/open" }]));
    expect(shownRows()).toHaveLength(5);
    expect(more()).toBeNull();
  });

  it("offer nothing to unfold when there is only one step", () => {
    show(state([...started, steps[0] as OverlayInput, ask, { type: "ui/open" }]));
    expect(shownRows()).toEqual(["Step 1"]);
    expect(more()).toBeNull();
  });
});

describe("an area agreement", () => {
  const busy: OverlayInput = { type: "hands", task: "t1", state: "busy", agreement: "a1" };

  it("shows the stop key on a pill with no buttons, which could not be clicked", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking", dry: false }, busy]));
    expect(text("[data-part=pill] [data-part=title]")).toBe(HANDS_BUSY);
    expect(HANDS_BUSY).toBe("Clicking in the area: press Esc to stop (moving the mouse also stops it)");
    expect(root.querySelectorAll("[data-part=pill] button")).toHaveLength(0);
  });

  it("shows the question, with its buttons, once one comes", () => {
    show(state([...started, busy, { type: "confirm", task: "t1", id: "c1", question: "Send this reply?", allow: "Send" }]));
    expect(text("[data-part=pill] [data-part=title]")).toBe("Send this reply?");
    expect(button("Send")).toBeDefined();
  });

  it("shows a notice when the bar could not be made clickable again", () => {
    const notice = "openSkydive could not be made clickable again: the bar may not take clicks. Restart it if it stays so.";
    show(state([...started, busy, { type: "hands", task: "t1", state: "free", agreement: "a1", notice }]));
    expect(text("[data-part=pill] [data-part=title]")).toBe(notice);
  });

  it("keeps a question's title over that notice, which goes under it", () => {
    const notice = "openSkydive could not be made clickable again: the bar may not take clicks. Restart it if it stays so.";
    show(
      state([
        ...started,
        busy,
        { type: "hands", task: "t1", state: "free", agreement: "a1", notice },
        { type: "confirm", task: "t1", id: "c1", question: "Send this reply?", allow: "Send" },
        { type: "ui/close" },
      ]),
    );
    expect(text("[data-part=pill] [data-part=title]")).toBe("Send this reply?");
    expect(text("[data-part=pill] [data-part=meta]")).toBe(notice);
    expect(button("Send")).toBeDefined();
  });
});

describe("looking again without animation frames", () => {
  it("runs once on a timer when no frame comes, and not again when one does", () => {
    const frames: FrameRequestCallback[] = [];
    vi.useFakeTimers();
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      frames.push(callback);
      return frames.length;
    });
    try {
      let runs = 0;
      PAGE_SEEING.later(() => (runs += 1));
      vi.advanceTimersByTime(LOOK_AGAIN_MS - 1);
      expect(runs).toBe(0);
      vi.advanceTimersByTime(1);
      expect(runs).toBe(1);
      frames.forEach((frame) => frame(0));
      expect(runs).toBe(1);

      PAGE_SEEING.later(() => (runs += 1));
      frames.at(-1)?.(0);
      expect(runs).toBe(2);
      vi.advanceTimersByTime(LOOK_AGAIN_MS);
      expect(runs).toBe(2);
    } finally {
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  /** Makes the page hidden, or visible, as WebKit does when its window is covered or uncovered. */
  const setPageHidden = (hidden: boolean): void => {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    Object.defineProperty(document, "visibilityState", { value: hidden ? "hidden" : "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  };

  it("does not look on a timer while the page is hidden, and looks once it becomes visible", () => {
    const frames: FrameRequestCallback[] = [];
    vi.useFakeTimers();
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      frames.push(callback);
      return frames.length;
    });
    try {
      setPageHidden(true);
      expect(PAGE_SEEING.hidden?.()).toBe(true);
      let runs = 0;
      PAGE_SEEING.later(() => (runs += 1));
      vi.advanceTimersByTime(LOOK_AGAIN_MS * 50);
      frames.forEach((frame) => frame(0));
      expect(runs).toBe(0);
      // Still hidden: another visibilitychange changes nothing.
      document.dispatchEvent(new Event("visibilitychange"));
      vi.advanceTimersByTime(LOOK_AGAIN_MS);
      expect(runs).toBe(0);
      setPageHidden(false);
      expect(PAGE_SEEING.hidden?.()).toBe(false);
      vi.advanceTimersByTime(LOOK_AGAIN_MS);
      expect(runs).toBe(1);
      // And only once.
      setPageHidden(true);
      setPageHidden(false);
      vi.advanceTimersByTime(LOOK_AGAIN_MS * 2);
      expect(runs).toBe(1);
    } finally {
      Reflect.deleteProperty(document, "hidden");
      Reflect.deleteProperty(document, "visibilityState");
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it("says when the page can be seen again", () => {
    let shown = 0;
    PAGE_SEEING.onShown?.(() => (shown += 1));
    try {
      setPageHidden(true);
      expect(shown).toBe(0);
      setPageHidden(false);
      expect(shown).toBe(1);
    } finally {
      Reflect.deleteProperty(document, "hidden");
      Reflect.deleteProperty(document, "visibilityState");
    }
  });
});

describe("changing course while the task works", () => {
  const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Typing 30", dry: false }, { type: "ui/open" }];
  const input = (): HTMLTextAreaElement => root.querySelector("[data-part=input]") as HTMLTextAreaElement;
  const note = (): string => (root.querySelector<HTMLElement>("[data-part=steer-note]")?.hidden ? "" : text("[data-part=steer-note]"));
  const rows = (): string[] => [...root.querySelectorAll<HTMLElement>("[data-part=steps] li")].map((row) => row.textContent ?? "");

  it("keeps the input open while it works: Enter or Send sends the words", () => {
    show(state(working));
    expect(input().disabled).toBe(false);
    input().value = "Not 30, make it 20";
    input().dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    show(state([...working, { type: "ui/typed", text: "Not 30, make it 20" }]));
    button("Change").click();
    expect(intents).toEqual([
      { type: "submit", text: "Not 30, make it 20" },
      { type: "submit", text: "Not 30, make it 20" },
    ]);
  });

  it("clears the input as the words go, and says where they are", () => {
    show(state(working));
    input().value = "Not 30, make it 20";
    show(state([...working, { type: "ui/steer", text: "Not 30, make it 20" }]));
    expect(input().value).toBe("");
    expect(note()).toBe("Sending your change…");
    show(state([...working, { type: "ui/steer", text: "Not 30, make it 20" }, { type: "steer", task: "t1", state: "taken" }]));
    expect(note()).toBe("Got it. The agent changes course before its next step.");
  });

  it("shows the instruction among the steps once the agent read it", () => {
    show(
      state([
        ...working,
        { type: "ui/steer", text: "Not 30, make it 20" },
        { type: "steer", task: "t1", state: "taken" },
        { type: "steer", task: "t1", state: "read" },
        { type: "step", task: "t1", n: 2, title: "Typing 20", dry: false },
      ]),
    );
    expect(rows()).toEqual(["Typing 30", "New instruction: Not 30, make it 20", "Typing 20"]);
    expect(root.querySelector("[data-part=steps] li[data-kind=instruction]")?.hasAttribute("data-dry")).toBe(false);
    expect(note()).toBe("The agent has your change.");
  });

  it("says when it is paused that the agent reads it once it goes on", () => {
    show(
      state([
        ...working,
        asBridge({ type: "paused", task: "t1", reason: "Paused", resumable: true }),
        { type: "ui/steer", text: "Not 30" },
        { type: "steer", task: "t1", state: "taken" },
      ]),
    );
    expect(note()).toBe("Got it. The agent reads this once it goes on.");
    expect(button("Resume")).toBeDefined();
  });

  it("gives the words back and says to stop and start again when the agent cannot take them", () => {
    show(state([...working, { type: "ui/steer", text: "Not 30, make it 20" }]));
    show(state([...working, { type: "ui/steer", text: "Not 30, make it 20" }, { type: "steer", task: "t1", state: "not_taken" }]));
    expect(input().value).toBe("Not 30, make it 20");
    expect(note()).toBe("The agent didn't take this change: it can't change course while it works, or it was finishing. Your words are back in the box: stop the task, press Follow up and run them, or send them once it ends.");
  });

  it("names no Follow up for another agent's task, whose stopped notice has none", () => {
    const theirs: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "Export the ledger", at: 0, fromAgent: true }];
    show(state([...theirs, { type: "ui/open" }, { type: "ui/steer", text: "Only May" }, { type: "steer", task: "t1", state: "not_taken" }]));
    expect(note()).toContain("stop the task and run them, or send them once it ends.");
  });

  it("gives the words back as a follow-up when the task ended before they reached it", () => {
    show(state([...working, { type: "ui/steer", text: "Not 30" }]));
    show(state([...working, { type: "ui/steer", text: "Not 30" }, { type: "done", task: "t1", summary: "ok", steps: 1 }]));
    expect(input().value).toBe("Not 30");
    expect(input().disabled).toBe(false);
    expect(note()).toBe("The task ended before your change reached it. Press Enter to send it as a follow-up.");
  });

  it("puts given-back words after what was typed since, so the note that they are back is true", () => {
    const since: OverlayInput[] = [...working, { type: "ui/steer", text: "Not 30" }, { type: "ui/typed", text: "and save it" }];
    show(state([...since, { type: "steer", task: "t1", state: "not_taken" }]));
    expect(input().value).toBe("and save it Not 30");
  });

  it("takes the question's buttons away once the words withdrew it", () => {
    const ask: OverlayInput = { type: "confirm", task: "t1", id: "c1", question: "Send the reply?", allow: "Send" };
    show(state([...working, ask, { type: "ui/steer", text: "Not 30" }, { type: "steer", task: "t1", state: "taken" }]));
    expect([...root.querySelectorAll<HTMLElement>("button")].filter((b) => !b.closest("[hidden]")).map((b) => b.textContent?.trim())).not.toContain("Send");
    expect(root.querySelector<HTMLElement>("[data-part=ask]")?.hidden).toBe(true);
  });
});


describe("the request cloud voice queued", () => {
  it("shows the next request with its count, and its button cancels the queue", () => {
    const on = state([{ type: "ui/open" }, { type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_listening" }]);
    show(on);
    expect(root.querySelector("[data-part=cloud-next]")?.hasAttribute("hidden")).toBe(true);
    show(reduce(on, { type: "voice_queue", text: "<b>open notes</b>", count: 3 }));
    expect(text("[data-part=cloud-next]")).toContain("Next: <b>open notes</b> (+2)");
    show(reduce(on, { type: "voice_queue", text: "OPEN MY NOTES", count: 1 }));
    expect(text("[data-part=cloud-next]")).toMatch(/^Next: Open my notes(?! \()/);
    expect(root.querySelector("[data-part=cloud-next] b")).toBeNull();
    (root.querySelector("[aria-label='Cancel next request']") as HTMLElement).click();
    expect(intents.at(-1)).toEqual({ type: "cancelVoiceQueue" });
  });
});

describe("how a task ended", () => {
  const pill = (): HTMLElement => root.querySelector("[data-part=pill]") as HTMLElement;
  const settle: OverlayInput = { type: "ui/settle" };
  const done: OverlayInput = { type: "done", task: "t1", summary: "Sent the report to Mara\nand saved a copy", steps: 2 };
  const failed: OverlayInput = { type: "failed", task: "t1", reason: "Couldn't find Export", detail: "nothing changed" };

  it("shows the result's first line, then folds to a small Done with the result on hover", () => {
    show(state([...started, done]));
    expect(pill().dataset).toMatchObject({ outcome: "done", fresh: "true" });
    expect(text("[data-part=title]")).toBe("Sent the report to Mara");
    expect(root.querySelector(".dot")?.getAttribute("data-tone")).toBe("green");
    show(state([...started, done, settle]));
    expect(pill().dataset["outcome"]).toBe("done");
    expect(pill().dataset["size"]).toBe("chip");
    expect(text("[data-part=title]")).toBe("Done");
    expect(root.querySelector<HTMLElement>("[data-part=title]")?.title).toContain("Sent the report to Mara");
    button("Expand").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("folds a stopped task to a small Stopped that brings its Follow up back", () => {
    const folded = [...started, { type: "ui/stop" }, settle] as OverlayInput[];
    show(state(folded));
    expect([pill().dataset["size"], text("[data-part=title]")]).toEqual(["chip", "Stopped"]);
    button("Show Follow up").click();
    expect(intents).toEqual([{ type: "unfold" }]);
    show(state([...folded, { type: "ui/unfold" }]));
    expect(button("Follow up")).toBeDefined();
  });

  it("keeps a chip for the microphone only while it listens, and unfolds for the words", () => {
    const folded = [...started, done, settle] as OverlayInput[];
    show(state(folded));
    expect(root.querySelector(".mic")).toBeNull();
    show(state([...folded, { type: "ui/listen" }]));
    expect([pill().dataset["size"], button("Stop listening").getAttribute("aria-pressed")]).toEqual(["chip", "true"]);
    show(state([...folded, { type: "ui/listen" }, { type: "heard", task: "", text: "now email it", final: false }]));
    expect([pill().dataset["size"], text("[data-part=title]")]).toEqual(["wide", "“now email it”"]);
  });

  it("offers a finished dry run for real on the pill", () => {
    show(state([{ type: "ui/open" }, { type: "ui/setMode", mode: "dry" }, ...started.slice(1), { type: "step", task: "t1", n: 1, title: "Would click", dry: true }, done]));
    button("Run it for real").click();
    expect(intents).toEqual([{ type: "runForReal" }]);
  });

  it("names and explains its buttons in both languages, and leaves the agent's own words alone", () => {
    const titles = (): string[] => [...pill().querySelectorAll("button")].map((b) => b.title);
    const working = state([...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }]);
    show({ ...working, mode: "dry" });
    expect(titles()).toEqual(["Show steps: What was done so far, and a box to change the task.", "Pause: Holds the task until you resume it.", "Stop: Ends the task at once. Its key works in any app."]);
    show({ ...working, mode: "dry", uiLocale: "zh-CN" });
    expect(titles()).toEqual(["查看步骤：查看已完成的步骤，并可修改任务。", "暂停：暂停任务，直到你点击继续。", "停止：立即结束任务，快捷键在任何应用中都有效。"]);
    show({ ...reduce(working, { type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send it" }), uiLocale: "zh-CN" });
    expect(titles().slice(0, 1)).toEqual(["Send it"]);
    show({ ...state([...started, { type: "ui/stop" }, settle]), uiLocale: "zh-CN" });
    expect(text("[data-part=title]")).toBe("已停止");
  });

  it("marks a Pause that works in any language, and sets Stop, the microphone and Dismiss apart from the answers", () => {
    const marked = (name: string): string[] => [...pill().querySelectorAll<HTMLElement>(`button[data-${name}]`)].map((b) => b.getAttribute("aria-label") ?? b.firstChild?.textContent ?? "");
    const working = { ...state([...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }]), mode: "dry", uiLocale: "zh-CN" } as const;
    show(working);
    expect([marked("pauses"), marked("aside")]).toEqual([["暂停"], ["停止"]]);
    show(reduce(working, asBridge({ type: "paused", task: "t1", reason: "Paused", resumable: true })));
    expect(marked("pauses")).toEqual([]);
    show(state([...started, { type: "failed", task: "t1", reason: "No", detail: "" }]));
    expect(marked("aside")).toEqual(["Say what’s next", "Dismiss"]);
  });

  it.each<[string, Partial<OverlayState>, string]>([
    ["a plain task", {}, "short"],
    ["an alert from voice", { voiceAlert: "Could not hear that" }, "wide"],
    ["a notice about the bar", { handsNotice: "The bar cannot be clicked" }, "wide"],
    ["Private mode", { shared: "Mail" }, "wide"],
    ["Cloud voice", { liveVoice: { ...initialState().liveVoice, on: true } }, "wide"],
  ])("has the width for %s", (_, more, size) => {
    show({ ...state([...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }]), ...more });
    expect(pill().dataset["size"]).toBe(size);
  });

  it.each<[string, OverlayInput[], boolean]>([
    ["a question", [{ type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send it" }], true],
    ["a failure", [{ type: "failed", task: "t1", reason: "No", detail: "" }], true],
    ["the notice while the agent clicks in an area", [{ type: "hands", task: "t1", agreement: "a1", state: "busy", until_ms: 3000 }], true],
    ["a plan that can run for real", [{ type: "step", task: "t1", n: 1, title: "Would click", dry: true }, done], true],
    ["a step", [{ type: "step", task: "t1", n: 1, title: "Typing", dry: false }], false],
    ["a result", [done], false],
  ])("gives %s the lines it needs", (_, inputs, full) => {
    show(state([...started, ...inputs]));
    expect(pill().hasAttribute("data-full")).toBe(full);
  });

  it("does not fold over a notice about the bar", () => {
    show({ ...state([...started, done, settle]), handsNotice: "The bar cannot be clicked" });
    expect([pill().dataset["size"], text("[data-part=title]")]).toEqual(["wide", "The bar cannot be clicked"]);
  });

  it("does not fold over an alert from voice", () => {
    show({ ...state([...started, done, settle]), voiceAlert: "Could not hear that" });
    expect([pill().dataset["size"], text("[data-part=title]")]).toEqual(["wide", "Could not hear that"]);
  });

  describe("a pause that says something to act on", () => {
    const WARNS = "Paused: a step may have clicked 'Delete' (text on the screen), which you were not asked about. Look at the app, then resume or stop.";
    const pausedFor = (reason: string, resumable = true): OverlayState =>
      state([...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }, asBridge({ type: "paused", task: "t1", reason, resumable })]);

    it.each(LOCALES)("shows the whole of it (%s)", (uiLocale) => {
      const say = { reason: { code: "paused.clickedUnasked", values: { text: "'Delete'" } } };
      show({ ...state([...started, { type: "paused", task: "t1", reason: WARNS, resumable: true, say }]), uiLocale });
      const words = textIn(uiLocale).bridge.paused.clickedUnasked.replace("{text}", "'Delete'");
      expect([text("[data-part=title]"), pill().dataset["size"], pill().hasAttribute("data-full")]).toEqual([words, "wide", true]);
    });

    it.each([
      "Paused: you used the mouse or keyboard",
      "Paused: you used the mouse or keyboard while voice held the task. Say 继续 or press Resume",
      "Waiting until you stop using the mouse and keyboard",
    ])("leaves Stop under the hand that made the pause: %s", (reason) => {
      for (const voice of [[], [{ type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "", voice_provider: "qwen" }]] as OverlayInput[][]) {
        const working = [...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }, ...voice] as OverlayInput[];
        const shape = (): unknown[] => [pill().dataset["size"], pill().hasAttribute("data-full"), pill().querySelector(".actions")?.lastElementChild?.textContent];
        show(state(working));
        const before = shape();
        show(state([...working, asBridge({ type: "paused", task: "t1", reason, resumable: !reason.startsWith("Waiting") })]));
        expect(shape()).toEqual(before);
        expect(root.querySelector<HTMLElement>("[data-part=title]")?.title).toBe(reason);
      }
    });

    it.each(["paused.fromTheFuture", "aNewGroup.withA.sentence", "paused.byButton.more"])("shows a pause this page does not know in the bridge's own words, all of it (%s)", (code) => {
      const say = { reason: { code, values: {} } };
      show({ ...state([...started, { type: "paused", task: "t1", reason: "A new reason", resumable: true, say }]), uiLocale: "zh-CN" });
      expect([text("[data-part=title]"), pill().hasAttribute("data-full")]).toEqual(["A new reason", true]);
    });

    it("shows a known one in the interface's language, and the bridge's words when a value is missing", () => {
      const pausedOver = (values: Record<string, string>): string => {
        const say = { reason: { code: "paused.clickedUnasked", values } };
        show({ ...state([...started, { type: "paused", task: "t1", reason: WARNS, resumable: true, say }]), uiLocale: "zh-CN" });
        return text("[data-part=title]");
      };
      expect(pausedOver({ text: "'Delete'" })).toBe(textIn("zh-CN").bridge.paused.clickedUnasked.replace("{text}", "'Delete'"));
      expect(pausedOver({})).toBe(WARNS);
    });

    it("lets go of the code with its words", () => {
      const paused = state([...started, asBridge({ type: "paused", task: "t1", reason: "Paused", resumable: true })]);
      show({ ...reduce(paused, { type: "failed", task: "t1", reason: "Paused for good", detail: "" }), uiLocale: "zh-CN" });
      expect(text("[data-part=title]")).toBe("Paused for good");
    });

    it("shows why the agent itself waits", () => {
      show(pausedFor("Waiting for the screen to be unlocked", false));
      expect([text("[data-part=title]"), pill().hasAttribute("data-full")]).toEqual(["Waiting for the screen to be unlocked", true]);
    });

    it.each(["Paused", "Paused by voice", "Holding…"])("keeps to one line for: %s", (reason) => {
      show(pausedFor(reason));
      expect([pill().dataset["size"], pill().hasAttribute("data-full"), text("[data-part=title]")]).toEqual(["short", false, reason]);
    });
  });

  it("keeps the microphone that turns Cloud voice off in the panel of a running task", () => {
    document.head.innerHTML = `<style>${readFileSync(resolve("src/styles/glass.css"), "utf8")}</style>`;
    const live = { type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "", voice_provider: "qwen" } as const;
    const shown = (selector: string): boolean => {
      for (let node = root.querySelector<HTMLElement>(selector); node !== null && node !== root; node = node.parentElement) if (getComputedStyle(node).display === "none") return false;
      return true;
    };
    show(state([...started, { type: "ui/open" }, live]));
    expect(shown(".mics .mic")).toBe(true);
    button("Microphone").click();
    expect(intents).toEqual([{ type: "toggleLiveVoice" }]);
    show(state([...started, { type: "ui/open" }]));
    expect(shown(".mics .mic")).toBe(false);
    document.head.innerHTML = "";
  });

  it("folds a finished dry run to one line, and gives a dry run's step its room", () => {
    const dry = [{ type: "ui/open" }, { type: "ui/setMode", mode: "dry" }, ...started.slice(1), { type: "step", task: "t1", n: 1, title: "Would click", dry: true }] as OverlayInput[];
    show(state(dry));
    expect(pill().dataset["size"]).toBe("wide");
    show(state([...dry, done, settle]));
    expect([pill().dataset["size"], pill().hasAttribute("data-full")]).toEqual(["chip", false]);
  });

  it("does not fold under the pointer, and folds once it leaves", () => {
    show(state([...started, done]));
    const over = vi.spyOn(pill(), "matches").mockImplementation((selector) => selector === ":hover");
    show(state([...started, done, settle]));
    expect(pill().dataset["size"]).toBe("wide");
    over.mockRestore();
    pill().dispatchEvent(new MouseEvent("mouseleave"));
    expect(pill().dataset["size"]).toBe("chip");
    vi.spyOn(pill(), "matches").mockImplementation((selector) => selector === ":hover");
    show(state([...started, done, settle]));
    expect(pill().dataset["size"]).toBe("chip");
  });

  it("changes nothing else under the pointer", () => {
    show(state([...started, { type: "failed", task: "t1", reason: "No", detail: "" }]));
    vi.spyOn(pill(), "matches").mockImplementation((selector) => selector === ":hover");
    show(state([...started, { type: "failed", task: "t1", reason: "No", detail: "" }, settle]));
    expect(pill().hasAttribute("data-fresh")).toBe(false);
  });

  it("explains Next in a guide in both languages", () => {
    const guide = { ...state([...started, { type: "guide", task: "t1", n: 1, total: 2, title: "Click Export", shape: "circle", x: 0, y: 0, w: 1, h: 1, label: "" }]) };
    show(guide);
    expect(button("Next").title).toBe("Next: You did this one: go on.");
    show({ ...guide, uiLocale: "zh-CN" });
    expect(button("下一步").title).toBe("下一步：这一步已完成，继续。");
    show({ ...state([...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }]), uiLocale: "zh-CN" });
    expect([...root.querySelectorAll<HTMLElement>("[data-part=not-listening]")].map((each) => [each.getAttribute("aria-label"), each.title])).toEqual([["未在监听", "任务执行期间不监听。查看步骤后可输入修改。"]]);
  });

  it("is as wide paused as working, so that Stop stays under your hand", () => {
    const working = [...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }] as OverlayInput[];
    show(state(working));
    const size = pill().dataset["size"];
    show(state([...working, asBridge({ type: "paused", task: "t1", reason: "Paused: you used the mouse or keyboard", resumable: true })]));
    expect([pill().dataset["size"], text("[data-part=title]")]).toEqual([size, "Paused"]);
    expect(root.querySelector<HTMLElement>("[data-part=title]")?.title).toBe("Paused: you used the mouse or keyboard");
  });

  it("marks a failure in its own colour with the reason and Retry, and keeps it after settling", () => {
    show(state([...started, failed, settle]));
    expect(pill().dataset["outcome"]).toBe("failed");
    expect(text("[data-part=title]")).toBe("Couldn't find Export");
    expect(text("[data-part=meta]")).toBe("nothing changed");
    button("Retry").click();
    expect(intents).toEqual([{ type: "retry" }]);
  });

  it("offers a follow-up by name after a failure", () => {
    show(state([...started, failed]));
    button("Follow up").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("offers no follow-up where Private mode held the request back: no task ran", () => {
    show({ ...state([...started, failed]), task: null });
    expect([...pill().querySelectorAll("button")].map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Retry", "Expand", "Dismiss"]);
  });

  it("offers no follow-up to another agent's stopped task, whose words are not kept", () => {
    show(state([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "Export the ledger", at: 0, fromAgent: true }, { type: "ui/stop" }]));
    expect([...pill().querySelectorAll("button")].map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Dismiss"]);
  });

  it("asks for a follow-up after a stop only once Follow up was pressed", () => {
    const placeholder = (): string | undefined => root.querySelector("textarea")?.placeholder;
    show(state([...started, { type: "ui/stop" }, { type: "ui/open", followUp: true }]));
    expect(placeholder()).toMatch(/follow.up/i);
    show(state([...started, { type: "ui/stop" }, { type: "ui/open" }]));
    expect(placeholder()).toMatch(/what to do/i);
  });

  describe("the microphone on a finished task's pill", () => {
    const over = [...started, done] as OverlayInput[];
    const heard = (words: string): OverlayInput[] => [...over, { type: "ui/listen" }, { type: "heard", task: "", text: words, final: false }];

    it("starts and stops listening there", () => {
      show(state(over));
      expect(button("Say what’s next").getAttribute("aria-pressed")).toBe("false");
      button("Say what’s next").click();
      expect(intents).toEqual([{ type: "listen" }]);
      show(state([...over, { type: "ui/listen" }]));
      expect(button("Stop listening").getAttribute("aria-pressed")).toBe("true");
    });

    it.each<[string, OverlayInput[], OverlayInput[], boolean]>([
      ["a result, asked on the pill", [done], [{ type: "ui/listen" }], true],
      ["a failure, asked on the pill", [{ type: "failed", task: "t1", reason: "No", detail: "" }], [{ type: "ui/listen" }], true],
      ["a result, its panel collapsed", [done], [{ type: "ui/open" }, { type: "ui/close" }], true],
      ["the card about the settings, collapsed", [{ type: "ui/dismiss" }, { type: "ui/open" }, { type: "ui/settingsUnread", detail: "Broken" }], [{ type: "ui/close" }], false],
    ])("is lit on the pill of %s, if that listens", (_, end, after, listens) => {
      const shown = after.reduce(reduce, { ...state([...started, ...end]), continuous: true });
      show(shown);
      expect([shown.view, takesDictation(shown), root.querySelector(".mic[aria-pressed=true]") !== null]).toEqual(["pill", listens, listens]);
    });

    it("lets a notice show over the words", () => {
      show({ ...state(heard("now email it")), handsNotice: "The bar cannot be clicked" });
      expect(text("[data-part=title]")).toBe("The bar cannot be clicked");
      show({ ...state(heard("now email it")), voiceAlert: "Could not hear that" });
      expect(text("[data-part=title]")).toBe("Could not hear that");
    });

    it("shows the words as they are heard", () => {
      show(state(heard("now email it")));
      expect(text("[data-part=title]")).toBe("“now email it”");
    });

    it("opens the panel instead where there is more to say there", () => {
      show(state([...over, { type: "ui/typed", text: "half" }]));
      button("Say what’s next").click();
      expect(intents.at(-1)).toEqual({ type: "open" });
      show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, { available: true, stopped: "No microphone was found." }, noHistory);
      show(state([...over, { type: "ui/listen" }]));
      button("Say what’s next").click();
      expect(intents.at(-1)).toEqual({ type: "open" });
    });

    it("offers Keep listening beside the microphone in both languages, and only where it can be switched", () => {
      const row = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=continuous]")!;
      const open = state([...over, { type: "ui/open" }]);
      show(open);
      expect([row().hidden, row().title]).toEqual([false, "Keep listening: Listens again after each task, and runs what you say."]);
      show({ ...open, uiLocale: "zh-CN" });
      expect(row().title).toBe("持续听写：每个任务结束后继续听写，并执行你说的内容。");
      show({ ...open, micOn: false });
      expect(row().hidden).toBe(true);
      show = createView(root, () => {}, () => NO_KEY_LABELS, false, noHistory);
      show(open);
      expect(row().hidden).toBe(true);
    });

    it("asks in the panel before GPT-Live hears anything, and stops it at once", () => {
      const talk = { source: "gpt-live", ready: true, startsWithBar: false } as const;
      show({ ...state(over), talk });
      button("Say what’s next").click();
      expect(intents.at(-1)).toEqual({ type: "open" });
      const live = { type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "", voice_provider: "gpt-live" } as const;
      show({ ...state([...over, live]), talk, uiLocale: "zh-CN" });
      button("停止监听").click();
      expect(intents.at(-1)).toEqual({ type: "toggleLiveVoice" });
    });

    it("is not there without speech recognition, or while a task runs", () => {
      show(state(started));
      expect(root.querySelector(".mic")).toBeNull();
      show = createView(root, () => {}, () => NO_KEY_LABELS, false, noHistory);
      show(state(over));
      expect(root.querySelector(".mic")).toBeNull();
    });

    it("starts and stops the cloud voice picked in Settings", () => {
      const cloud = { source: "qwen", ready: true, startsWithBar: false } as const;
      show({ ...state(over), talk: cloud });
      button("Say what’s next").click();
      expect(intents.at(-1)).toMatchObject({ type: "toggleLiveVoice", provider: "qwen" });
      show({ ...state(over), talk: { ...cloud, ready: false } });
      expect(root.querySelector(".mic")).toBeNull();
    });
  });

  it("says which task the box goes on from, and offers a new one", () => {
    const following = (): HTMLElement => root.querySelector("[data-part=following]")!.parentElement as HTMLElement;
    const over = [...started, done, { type: "ui/open" }] as OverlayInput[];
    show(state(over));
    expect(text("[data-part=following]")).toBe("Following up on: Export this report");
    expect(following().hidden).toBe(false);
    button("New task").click();
    expect(intents).toEqual([{ type: "newTask" }]);
    show(state([...over, { type: "ui/newTask" }]));
    expect(following().hidden).toBe(true);
    show(state([...started, { type: "ui/stop" }, { type: "ui/open", followUp: true }]));
    expect(following().hidden).toBe(false);
    show({ ...state(over), uiLocale: "zh-CN" });
    expect([text("[data-part=following]"), button("新任务").title]).toEqual(["追问：Export this report", "重新开始，不带上一个任务的内容"]);
  });

  it.each([[started], [[{ type: "ui/open" }] as OverlayInput[]]])("names no task to go on from while one runs, or before the first", (inputs) => {
    show(state([...inputs, { type: "ui/open" }]));
    expect(root.querySelector("[data-part=following]")!.parentElement!.hidden).toBe(true);
  });

  it("follows a stopped task up by its button, which shows no shortcut: the bar's own starts afresh", () => {
    const keys = keyLabels(defaultBindings("windows"), "windows");
    createView(root, (intent) => intents.push(intent), () => keys, true, noHistory)(state([...started, { type: "ui/stop" }]));
    expect(button("Follow up").querySelector("kbd")).toBeNull();
    button("Follow up").click();
    expect(intents).toEqual([{ type: "open", followUp: true }]);
  });

  it("says Stopped in a neutral pill with Follow up and Dismiss", () => {
    show(state([...started, { type: "ui/stop" }]));
    expect(pill().dataset).toMatchObject({ outcome: "stopped", fresh: "true" });
    expect(text("[data-part=title]")).toBe("Stopped");
    expect(root.querySelector(".dot")?.getAttribute("data-tone")).toBe("grey");
    expect([...pill().querySelectorAll("button")].map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Follow up", "Dismiss"]);
  });

  it("marks the panel's result the same way when the panel is open", () => {
    show(state([...started, { type: "ui/open" }, done]));
    expect((root.querySelector(".result") as HTMLElement).dataset).toMatchObject({ outcome: "done", fresh: "true" });
  });

  it("leaves a running task unmarked", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Reading the window", dry: false }]));
    expect(pill().hasAttribute("data-outcome")).toBe(false);
  });
});

describe("what cloud voice does now", () => {
  const voice: OverlayInput[] = [
    { type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_listening" }];
  const activity = (state: "listening" | "hearing" | "thinking" | "speaking", text = "", resumes = false): OverlayInput =>
    ({ type: "voice_activity", state, text, resumes });
  const open: OverlayInput[] = [{ type: "ui/open" }, ...voice];
  const working: OverlayInput[] = [...started, ...voice, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }, { type: "ui/close" }];
  const part = (name: string): HTMLElement => root.querySelector(`[data-part=${name}]`) as HTMLElement;
  const badge = (): string => text("[data-part=cloud-badge]");
  const title = (): string => text("[data-part=pill] [data-part=title]");
  const paused = (reason: string): OverlayInput => (asBridge({ type: "paused", task: "t1", reason, resumable: true }));

  it.each([["listening", "Listening"], ["hearing", "Hearing you"], ["thinking", "Waiting for Qwen…"], ["speaking", "Speaking"]] as const)(
    "names %s on the badge: short on the pill, where the step needs the room", (now, words) => {
      show(state([...open, activity(now)]));
      expect(badge()).toBe(`Cloud voice: ${words.charAt(0).toLowerCase()}${words.slice(1)}`);
      show(state([...working, activity(now)]));
      expect([badge(), title()]).toEqual([words, "Typing"]);
      expect(part("cloud-badge").title).toBe("Cloud voice on");
    });

  describe("while its connection is not open", () => {
    const link = (connected: boolean, reason = "", provider: VoiceProvider = "qwen"): OverlayInput =>
      ({ type: "live_voice", voice_provider: provider, on: true, connected, spent_usd: 0, reason });
    const listens: OverlayInput = { type: "voice_listening" };
    const running: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Typing", dry: false }, { type: "ui/close" }];
    const look = (): (string | undefined)[] => [badge(), part("cloud-badge").dataset["voice"], part("cloud-badge").dataset["sound"]];

    it("says that it connects, also while the person speaks", () => {
      show(state([...running, link(false), listens]));
      expect(look()).toEqual(["Connecting…", "connecting", undefined]);
      expect(part("cloud-badge").title).toBe("Your microphone is on. Qwen is not connected.");
      show(state([...running, link(false), listens, activity("hearing", "open the calc")]));
      expect(look()).toEqual(["Connecting…", "connecting", ""]);
      show(state([{ type: "ui/open" }, link(false), listens, activity("hearing")]));
      expect(badge()).toBe("Cloud voice: connecting…");
    });

    it("says that it hears once the connection is open", () => {
      show(state([...running, link(false), listens, activity("hearing"), link(true)]));
      expect(look()).toEqual(["Hearing you", "hearing", ""]);
      expect(part("cloud-badge").title).toBe("Cloud voice on");
    });

    it.each(["listening", "hearing", "thinking", "speaking"] as const)("says that it connects again when the line drops while %s", (now) => {
      const dropped = [...running, link(true), listens, activity(now), link(false)];
      show(state(dropped));
      expect(look().slice(0, 2)).toEqual(["Reconnecting…", "connecting"]);
      show(state([...dropped, link(false, "The line is slow")]));
      expect(badge()).toBe("Reconnecting…");
      show(state([...dropped, link(true), activity("listening")]));
      expect(look()).toEqual(["Listening", "listening", undefined]);
    });

    it("says that it connects for the first time after it was off", () => {
      const off: OverlayInput = { type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" };
      show(state([...running, link(true), listens, link(false), off, link(false), listens]));
      expect(badge()).toBe("Connecting…");
    });

    it("says offline after a failure, until it is connected", () => {
      const failed = [...running, link(true), listens, link(false, "Voice connection failed. Check the network."), activity("hearing")];
      show(state(failed));
      expect(look()).toEqual(["Voice offline", "offline", undefined]);
      show(state([{ type: "ui/open" }, link(false, "Voice connection failed. Check the network.")]));
      expect(text("[data-part=cloud-note]")).not.toContain("Review the text");
      const lost: OverlayInput = { type: "voice_intent", intent: "start_task", text: "", heard: "open the calc", done: false, note: "say it again" };
      show(state([...failed, lost]));
      expect([badge(), part("cloud-badge").title]).toEqual(["Voice offline", "Voice connection failed. Check the network."]);
      show({ ...state([...failed, lost]), view: "panel" });
      expect(text("[data-part=cloud-note]")).toContain("Voice connection failed. Check the network. Heard \"open the calc\": new task (not done: say it again)");
      show({ ...state([...failed, listens]), view: "panel" });
      expect(text("[data-part=cloud-note]")).toContain("Voice connection failed. Check the network. Settings");
      show(state([...failed, lost, link(false, "The line is slow")]));
      expect(badge()).toBe("Voice offline");
      show(state([...failed, link(true)]));
      expect(badge()).toBe("Hearing you");
      show(state([...failed, link(true), link(false)]));
      expect(badge()).toBe("Reconnecting…");
    });

    it("keeps the pause on the pill", () => {
      show(state([...running, link(true), listens, paused("Paused by voice"), activity("listening", "", true), link(false)]));
      expect([badge(), title()]).toEqual(["Reconnecting…", "Paused. Say “continue” or press Resume"]);
    });

    it("says what the voice does with a chat server, which is opened for each sentence", () => {
      const chat = [...running, link(false, "", "asr-chat"), listens];
      show(state([...chat, activity("listening")]));
      expect(badge()).toBe("Listening");
      show(state([...chat, activity("thinking")]));
      expect(badge()).toBe("Waiting for a reply…");
    });

    it("says it in Chinese", () => {
      const said = (...inputs: OverlayInput[]): string => {
        show({ ...state([...running, ...inputs]), uiLocale: "zh-CN" });
        return badge();
      };
      expect(said(link(false))).toBe("正在启动语音…");
      expect(said(link(false), listens)).toBe("正在连接…");
      expect(said(link(true), listens)).toBe("云端语音已开启");
      expect(said(link(true), listens, activity("hearing"))).toBe("听到你说话");
      expect(said(link(true), listens, activity("thinking"))).toBe("等待 Qwen 回复…");
      expect(said(link(true), listens, link(false))).toBe("正在重新连接…");
      expect(part("cloud-badge").title).toBe("麦克风已开启，Qwen 未连接。");
      expect(said(link(true), listens, link(false, "Voice connection failed. x"))).toBe("语音离线");
      show({ ...state([{ type: "ui/open" }, link(true), listens, activity("listening")]), uiLocale: "zh-CN" });
      expect(badge()).toBe("云端语音：正在听");
    });
  });

  it("shows the words in the empty box as they are heard", () => {
    show(state([...open, activity("hearing", "open the calc")]));
    expect(root.querySelector("textarea")?.placeholder).toBe("open the calc");
    show(state([...open, activity("hearing", "open the calc"), activity("thinking")]));
    expect(root.querySelector("textarea")?.placeholder).toBe("Speak or type. Speak over a reply to interrupt.");
  });

  it("shows the recognizer's capitals as a sentence, in the box, on the bar and in the panel", () => {
    show(state([...open, activity("hearing", "OPEN THE CALCULATOR")]));
    expect(root.querySelector("textarea")?.placeholder).toBe("Open the calculator");
    show(state([...working, paused("Holding…"), activity("hearing", "NO THE OTHER ONE")]));
    expect(title()).toBe("“No the other one”");
    show(state([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "GO TO MY CALENDAR", at: 0 }, { type: "thinking", task: "t1" }, { type: "ui/open" }]));
    expect(text("[data-part=request]")).toBe("Go to my calendar");
  });

  it("shows the last change said or typed while it thinks, unless the agent refused it", () => {
    const changed: OverlayInput[] = [...started, { type: "ui/steer", text: "Actually open\nthe calculator" }, { type: "ui/close" }];
    show(state(changed));
    expect(title()).toBe("Thinking: Actually open the calculator");
    show(state([...changed, { type: "steer", task: "t1", state: "not_taken" }]));
    expect(title()).toBe("Thinking: Export this report");
    show(state([
      ...changed, { type: "steer", task: "t1", state: "taken" },
      { type: "ui/steer", text: "Close it" }, { type: "steer", task: "t1", state: "not_taken" },
    ]));
    expect(title()).toBe("Thinking: Actually open the calculator");
    show({ ...state(started), request: "OPEN THE CALCULATOR" });
    expect(title()).toBe("Thinking: Open the calculator");
    show({ ...state(started), request: "" });
    expect(title()).toBe("Thinking");
  });

  it("says on the pill that nothing listens while a task runs without cloud voice", () => {
    const step: OverlayInput = { type: "step", task: "t1", n: 1, title: "Typing", dry: false };
    for (const inputs of [started, [...started, step]]) {
      show(state(inputs));
      expect(part("not-listening").hidden).toBe(false);
      expect(part("not-listening").getAttribute("aria-label")).toBe("Not listening");
      expect(part("not-listening").title).toBe("Not listening while this task runs. Show the steps to type a change.");
      expect(part("cloud-badge").hidden).toBe(true);
    }
  });

  it("does not say so once cloud voice listens or starts, or the task is over", () => {
    show(state([...working, activity("listening")]));
    expect(badge()).toBe("Listening");
    expect(part("cloud-badge").dataset["voice"]).toBe("listening");
    for (const next of [{ type: "ui/openingVoice", provider: "gemini" }, { type: "done", task: "t1", summary: "Done" }] as OverlayInput[]) {
      show(state([...started, next]));
      expect(part("cloud-badge").hidden).toBe(true);
    }
  });

  it("leaves the room to a pause reason, a question and the click-through notice", () => {
    for (const next of [
      paused("You are using the window the agent needs"),
      { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" },
      { type: "hands", task: "t1", state: "busy", agreement: "a1", until_ms: 1 },
      { type: "hands", task: "t1", state: "free", agreement: "a1", notice: "The bar may not take clicks" },
    ] as OverlayInput[]) {
      show(state([...started, next]));
      expect(part("cloud-badge").hidden).toBe(true);
    }
  });

  describe("wider than their room", () => {
    const words = "no, use the second row of the table instead please";
    const line = (): HTMLElement => root.querySelector("[data-part=pill] [data-part=title]") as HTMLElement;
    /** The text is this wide in a line 200 px wide. */
    const wide = (px: number): void => {
      Object.defineProperty(line(), "clientWidth", { value: 200, configurable: true });
      Object.defineProperty(line(), "scrollWidth", { value: px, configurable: true });
    };
    const saying = (text: string): OverlayState => state([...working, paused("Holding…"), activity("hearing", text)]);
    /** Without a direction the line ends at 300 px and the last letter lies here. jsdom lays out no text. */
    const lastLetter = (left: number, right: number): (() => string) => {
      let measured = "";
      line().getBoundingClientRect = () => new DOMRect(100, 0, 200, 20);
      Range.prototype.getBoundingClientRect = function (this: Range) {
        measured = this.toString();
        return new DOMRect(left, 0, right - left, 20);
      };
      return () => measured;
    };

    it("lose their start and keep the newest, with the whole sentence on hover and to a screen reader", () => {
      show(state(working));
      wide(201);
      show(saying(words));
      expect(line().hasAttribute("data-newest")).toBe(true);
      expect([line().textContent, line().title]).toEqual([`“${words}”`, `“${words}”`]);
      wide(200);
      show(saying(words));
      expect(line().hasAttribute("data-newest")).toBe(false);
    });

    const arabic = "أرسلها إلى آنا وليس إلى بيتر هذه المرة وأخبرها أننا سنتأخر قليلا لأن القطار لا يعمل اليوم وعليها أن تبدأ";
    it.each([
      ["Arabic", "أرسلها إلى آنا وليس إلى بيتر هذه المرة", "rtl"],
      ["Hebrew", "תשלח את זה לאנה ולא לפיטר הפעם", "rtl"],
      ["the last 80 characters of a longer sentence", arabic.slice(-80), "rtl"],
      ["an English title inside an Arabic sentence", "أرسل The Quarterly Finance Report إلى آنا", "rtl"],
      ["a Latin name first, then Arabic", "Anna أرسل لها التقرير الجديد", "rtl"],
      ["Arabic with a time last", "أرسلها إلى Anna غدا قبل 9:30", "rtl"],
      ["Arabic that goes on in English", "أرسل the new quarterly report for the finance team in Berlin to Anna today", ""],
      ["Hebrew that goes on in English", "תשלח the new quarterly report for the finance team in Berlin to Anna today", ""],
      ["Arabic-Indic digits before English", "٣٠ copies for the finance team", ""],
      ["Arabic-Indic digits after English", "copies for the finance team ٣٠", ""],
      ["English with an Arabic name", "30 copies to أحمد before 9:30 today", ""],
      ["Chinese", "把 Q3 report 发给 אנה 吧", ""],
      ["no letters", "30 9:30 …", ""],
    ])("follow the last letter once it would be out of view, here in %s", (_name, said, dir) => {
      show(state(working));
      wide(201);
      const measured = lastLetter(99, 108);
      show(saying(said));
      expect([line().dir, line().hasAttribute("data-newest"), line().textContent]).toEqual([dir, true, `“${said}”`]);
      expect(measured()).toBe(dir === "" ? "" : said.match(/\p{L}(?=\P{L}*$)/u)?.[0]);
      wide(200);
      show(saying(said));
      expect([line().hasAttribute("dir"), line().hasAttribute("data-newest")]).toEqual([false, false]);
      wide(201);
      show(state([...working, { type: "step", task: "t1", n: 2, title: said, dry: false }]));
      expect(line().hasAttribute("dir")).toBe(false);
    });

    it.each<[string, number, number, string]>([
      ["at its right edge", 291, 300, ""],
      ["at its left edge", 100, 109, ""],
      ["past its right edge", 292, 301, "rtl"],
      ["past its left edge", 99, 108, "rtl"],
    ])("keep the English before a name in Arabic while its last letter is in the line: %s", (_where, left, right, dir) => {
      show(state(working));
      wide(201);
      lastLetter(left, right);
      show(saying("please send the quarterly report for this year to أحمد"));
      expect([line().dir, line().hasAttribute("data-newest")]).toEqual([dir, true]);
    });

    it("are the only ones that do: a step or a reason keeps its start", () => {
      show(state(working));
      wide(400);
      show(state([...working, paused("Holding…")]));
      expect(line().hasAttribute("data-newest")).toBe(false);
      show(saying(words));
      show(state(working));
      expect(line().hasAttribute("data-newest")).toBe(false);
    });
  });

  it("shows the words over a held task, and keeps Resume and Stop", () => {
    show(state([...working, paused("Holding…"), activity("hearing", "no, the other one")]));
    expect(title()).toBe("“no, the other one”");
    show(state([...working, paused("Holding…"), activity("hearing", "no, use the second row of the table instead please")]));
    expect(title()).toBe("“no, use the second row of the table instead please”");
    expect(button("Resume")).toBeDefined();
    expect(button("Stop")).toBeDefined();
  });

  it("shows a sentence that just fits whole, and the hold itself before any word is heard", () => {
    const fits = "x".repeat(32);
    show(state([...working, paused("Holding…"), activity("hearing", fits)]));
    expect(title()).toBe(`“${fits}”`);
    show(state([...working, paused("Holding…"), activity("hearing")]));
    expect(title()).toBe("Holding…");
  });

  it("keeps the words in sight when they start the task before the sentence ends", () => {
    for (const steps of [[], [{ type: "step", task: "t1", n: 1, title: "Opening it", dry: false } as OverlayInput]]) {
      const early: OverlayInput[] = [...started, ...voice, ...steps, { type: "ui/close" }];
      show(state([...early, activity("hearing", "open the calculator and")]));
      expect(title()).toBe("“open the calculator and”");
      expect(root.querySelector("[data-part=pill]")?.getAttribute("aria-live")).toBe("off");
      show(state([...early, activity("thinking")]));
      expect(title()).toBe(steps.length === 0 ? "Thinking: Export this report" : "Opening it");
      expect(root.querySelector("[data-part=pill]")?.hasAttribute("aria-live")).toBe(false);
    }
  });

  it("says a step is under way when it has no title, and keeps an empty one empty", () => {
    const now = state(working);
    show({ ...now, step: null });
    expect(title()).toBe("Working");
    show(state([...working, { type: "step", task: "t1", n: 2, title: "", dry: false }]));
    expect(title()).toBe("");
  });

  it("promises nothing about a pause until the sentence is decided", () => {
    show(state([...working, paused("Paused by voice"), activity("thinking")]));
    expect(title()).toBe("Paused by voice");
  });

  it("says how to go on from a pause by voice, and only what works", () => {
    show(state([...working, paused("Paused by voice"), activity("listening", "", true)]));
    expect(title()).toBe("Paused. Say “continue” or press Resume");
    show(state([...working, paused("Paused by voice"), activity("listening", "", false)]));
    expect(title()).toBe("Paused. Repeat your change, or Resume");
    show(state([...started, ...voice, { type: "ui/open" }, paused("Paused by voice"), activity("listening", "", true)]));
    expect(text(".question")).toBe("Paused. Say “continue” or press Resume");
  });

  it("leaves another pause its own reason, also while the person speaks", () => {
    show(state([...working, paused("Paused: you moved the mouse"), activity("hearing", "go on")]));
    expect(title()).toBe("Paused: you moved the mouse");
  });

  it("drops the last state when voice goes off", () => {
    const off: OverlayInput = { type: "live_voice", on: false, connected: false, spent_usd: 0, reason: "" };
    const after = state([...open, activity("speaking"), off, activity("listening"), ...voice]);
    show(after);
    expect(badge()).toBe("Cloud voice on");
  });

  it("says voice went off with a stopped task", () => {
    show(state([...working, { type: "stopped", task: "t1" }]));
    expect(title()).toBe("Stopped. Cloud voice is off");
    expect(part("cloud-badge").hidden).toBe(true);
    show(state([...started, { type: "stopped", task: "t1" }]));
    expect(title()).toBe("Stopped");
  });
});

describe("the voice alert on the pill", () => {
  const voiceOn: OverlayInput = { type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" };
  const words = "Didn't get that request: say it again";
  const alert: OverlayInput = { type: "voice_alert", text: words };
  const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Typing the reply", dry: false }, { type: "ui/close" }];

  it("shows over the step, and still after voice_listening and live_voice, until it expires", () => {
    const alerted = state([...working, voiceOn, alert, { type: "voice_listening" }, voiceOn]);
    show(alerted);
    expect(text("[data-part=pill] [data-part=title]")).toBe(words);
    show(reduce(alerted, { type: "ui/voiceAlertExpired", text: words }));
    expect(text("[data-part=pill] [data-part=title]")).toBe("Typing the reply");
  });

  it("keeps Resume when paused", () => {
    show(state([...working, voiceOn, asBridge({ type: "paused", task: "t1", reason: "Paused", resumable: true }), alert]));
    expect(text("[data-part=pill] [data-part=title]")).toBe(words);
    expect(button("Resume")).toBeDefined();
  });

  it("goes under a question's title", () => {
    show(state([...working, voiceOn, { type: "confirm", task: "t1", id: "c1", question: "Send this reply?", allow: "Send" },
      { type: "ui/close" }, alert]));
    expect(text("[data-part=pill] [data-part=title]")).toBe("Send this reply?");
    expect(text("[data-part=pill] [data-part=meta]")).toBe(words);
    expect(button("Send")).toBeDefined();
  });

  it("gives way to a failed restore notice", () => {
    const notice = "openSkydive could not be made clickable again: the bar may not take clicks. Restart it if it stays so.";
    show(state([...working, voiceOn, alert, { type: "hands", task: "t1", state: "free", agreement: "a1", notice }]));
    expect(text("[data-part=pill] [data-part=title]")).toBe(notice);
  });

  it("is not shown while cloud voice is off", () => {
    show(state([...working, alert]));
    expect(text("[data-part=pill] [data-part=title]")).toBe("Typing the reply");
  });
});

describe("the request box", () => {
  const box = (): HTMLTextAreaElement => root.querySelector("[data-part=input]") as HTMLTextAreaElement;
  const press = (init: KeyboardEventInit): KeyboardEvent => {
    const event = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
    box().dispatchEvent(event);
    return event;
  };
  /** jsdom lays nothing out: 24 px a line, as the page would report. */
  const layOut = (): void =>
    void Object.defineProperty(box(), "scrollHeight", { configurable: true, get: () => 24 * box().value.split("\n").length });

  it("grows with what is typed and shrinks once it is sent", () => {
    const open = state([{ type: "ui/open" }]);
    show(open);
    layOut();
    box().value = "one\ntwo\nthree";
    box().dispatchEvent(new Event("input"));
    expect(box().style.height).toBe("72px");
    show(reduce(open, { type: "ui/submit", task: "t1", text: "one", at: 0 }));
    show({ ...state(started), view: "panel" });
    expect(box().style.height).toBe("24px");
  });

  it("grows with words heard and with words given back", () => {
    show(state([{ type: "ui/open" }]));
    layOut();
    show(state([{ type: "ui/open" }, { type: "heard", task: "", text: "one\ntwo", final: false }]));
    expect(box().style.height).toBe("48px");
    const sent: OverlayInput[] = [...started, { type: "ui/open" }, { type: "ui/steer", text: "a\nb\nc" }];
    show(state(sent));
    expect(box().style.height).toBe("24px");
    show(state([...sent, { type: "steer", task: "t1", state: "not_taken" }]));
    expect(box().style.height).toBe("72px");
  });

  it("sends on Enter without adding a line, and leaves Shift+Enter to add one", () => {
    show(state([{ type: "ui/open" }]));
    box().value = "Sort it";
    expect(press({ key: "Enter", shiftKey: true }).defaultPrevented).toBe(false);
    expect(intents).toEqual([]);
    expect(press({ key: "Enter" }).defaultPrevented).toBe(true);
    expect(intents).toEqual([{ type: "submit", text: "Sort it" }]);
  });
});

describe("the mode buttons", () => {
  const modes = (): HTMLButtonElement[] => [...root.querySelectorAll<HTMLButtonElement>("[aria-label=Mode] button")];
  const go = (): string => text("[data-part=run]");

  it("name what the main button will do", () => {
    const shown = (["act", "background", "dry", "guide"] as const).map((mode) => {
      show(state([{ type: "ui/open" }, { type: "ui/setMode", mode }]));
      return go();
    });
    expect(shown).toEqual(["Run", "Run", "Plan", "Guide me"]);
  });

  it("make way for the name of the mode while a task runs", () => {
    show(state([{ type: "ui/open" }, { type: "ui/setMode", mode: "dry" }, ...started.slice(1), { type: "ui/open" }]));
    expect(modes().every((b) => b.disabled && b.closest("[hidden]") !== null)).toBe(true);
    expect(text("[data-part=run-mode]")).toBe("Dry run");
    expect(go()).toBe("Change");
    show(state([...started, { type: "ui/open" }, { type: "done", task: "t1", summary: "ok", steps: 1 }]));
    expect(modes().some((b) => b.disabled)).toBe(false);
  });

  it("keep the whole explanation of Background on hover", () => {
    show(state([{ type: "ui/open" }]));
    expect(button("Background").title).toContain("Your mouse and keyboard pause it only during a step that takes them over.");
  });
});

describe("a dry run's result", () => {
  const dry: OverlayInput[] = [
    { type: "ui/open" },
    { type: "ui/setMode", mode: "dry" },
    { type: "ui/submit", task: "t1", text: "Export this report", at: 0 },
    { type: "step", task: "t1", n: 1, title: "Reading the window", dry: false },
    { type: "step", task: "t1", n: 2, title: "Clicking Export", dry: true },
    { type: "ui/open" },
  ];
  const done: OverlayInput = { type: "done", task: "t1", summary: "Export is top right.", steps: 2 };
  const labels = (): string[] => [...root.querySelectorAll("[data-part=ask-foot] button")].map((b) => b.textContent || (b.getAttribute("aria-label") ?? ""));

  it("offers to run it for real", () => {
    show(state([...dry, done]));
    expect(labels()).toEqual(["Run it for real", "Dismiss"]);
    button("Run it for real").click();
    expect(intents).toEqual([{ type: "runForReal" }]);
  });

  it("is not offered after a real task, a failed plan or a follow-up, whose request makes no sense alone", () => {
    const step: OverlayInput = { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false };
    show(state([...started, step, { type: "ui/open" }, done]));
    expect(labels()).toEqual(["Dismiss"]);
    show(state([...dry, { type: "failed", task: "t1", reason: "no", detail: "" }]));
    expect(labels()).not.toContain("Run it for real");
    const again: OverlayInput[] = [...dry, done, { type: "ui/submit", task: "t2", text: "And the next one", at: 0 }];
    show(state([...again, { type: "step", task: "t1", n: 1, title: "Clicking Next", dry: true }, { type: "ui/open" }, done]));
    expect(labels()).toEqual(["Dismiss"]);
  });
});


describe("the microphone in the panel", () => {
  const part = (name: string): HTMLElement => root.querySelector(`[data-part=${name}]`) as HTMLElement;
  const mic = (): HTMLButtonElement => button("Microphone");
  const input = (): HTMLTextAreaElement => root.querySelector("[data-part=input]") as HTMLTextAreaElement;
  const talk = (source: VoiceSource, ready = true): OverlayInput => ({ type: "ui/talk", talk: { source, ready, startsWithBar: false } });
  const on = (provider: VoiceProvider): OverlayInput[] => [
    { type: "live_voice", voice_provider: provider, on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_listening" },
  ];
  const pictures = (provider: VoiceProvider, task: boolean, idle: boolean): OverlayInput =>
    ({ type: "ui/setPreferences", chosen: { defaultView: "pill", sharing: { kind: "all" }, voicePictures: { [provider]: { task, idle } } } });
  const open: OverlayInput = { type: "ui/open" };

  it("shows a cloud failure ahead of listening and keeps Run available for review", () => {
    show(state([open, talk("qwen"), ...on("qwen"),
      { type: "live_voice", voice_provider: "qwen", on: true, connected: false, spent_usd: 0, reason: "Voice connection failed. Check the network." },
      { type: "voice_activity", state: "listening", text: "", resumes: false },
      { type: "ui/draft", text: "open the calculator" }]));
    expect(part("cloud-badge").textContent).toContain("offline");
    expect(text("[data-part=cloud-note]")).toContain("Review the text before pressing Run.");
    expect(input().value).toBe("open the calculator");
    expect(button("Run").disabled).toBe(false);
  });

  it("is greyed out with a way to Settings while the picked voice is not set up", () => {
    show(state([open, talk("qwen", false)]));
    expect([mic().disabled, part("talk-line").hidden, text("[data-part=talk-line] p")]).toEqual([true, false, "Qwen is not set up yet."]);
    expect(part("talk-cancel").hidden).toBe(true);
    button("Set up in Settings").click();
    expect(intents).toEqual([{ type: "openPane", pane: "voice" }]);
  });

  it("shows no way to Settings while a task runs or a voice is on, set up or not", () => {
    show({ ...state([...started, talk("qwen", false)]), view: "panel" });
    expect([mic().disabled, part("talk-line").hidden]).toEqual([true, true]);
    show(state([open, talk("qwen", false), ...on("gemini")]));
    expect([mic().disabled, part("talk-line").hidden]).toEqual([false, true]);
  });

  it("sends no pictures with GPT-Live where none are ticked", () => {
    show(state([open, talk("gpt-live"), { type: "ui/askGptLive", asking: true }]));
    expect(text("[data-part=talk-line] p")).not.toContain("picture");
    button("Agree and start").click();
    expect(intents).toEqual([{ type: "toggleLiveVoice", provider: "gpt-live", continuous: true, screen: false, screenIdle: false }]);
  });

  it("has no line under it once the voice is set up, nor for dictation", () => {
    for (const picked of [talk("qwen"), talk("dictation")]) {
      show(state([open, picked]));
      expect([mic().disabled, part("talk-line").hidden, part("cloud-status").hidden]).toEqual([false, true, true]);
    }
  });

  it("starts a cloud voice where there is no dictation, and says why there is none", () => {
    root = document.createElement("div");
    show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, { available: false, reason: "No recognizer" }, noHistory);
    show(state([open]));
    expect([mic().disabled, mic().title]).toEqual([true, "No recognizer"]);
    show(state([open, talk("qwen")]));
    expect(mic().disabled).toBe(false);
  });

  it("names who gets the speech before the click, and starts the voice with it", () => {
    show(state([open, talk("openrouter"), pictures("openrouter", true, false)]));
    expect([mic().title, mic().getAttribute("aria-pressed")]).toEqual(["Talk. Speech goes to OpenRouter and OpenAI", "false"]);
    expect(input().placeholder).toBe("Type what to do, or click the mic to talk");
    mic().click();
    expect(intents).toEqual([{ type: "toggleLiveVoice", provider: "openrouter", screen: true, screenIdle: false }]);
  });

  it.each([
    ["openai", "Speech goes to OpenAI, billed to your OpenAI key, $0.00 so far."],
    ["asr-chat", "The text of your speech goes to your chat server, $0.00 so far."],
  ] as const)("stops %s, says where speech goes while it is on, and names the pictures", (provider, words) => {
    show(state([open, talk(provider), ...on(provider)]));
    expect([mic().title, mic().dataset["on"], text("[data-part=cloud-badge]")]).toEqual(["Stop listening", "cloud", "Cloud voice on"]);
    expect(text("[data-part=cloud-note]")).toContain(words);
    expect(text("[data-part=cloud-note]")).not.toContain("Pictures");
    show(state([open, talk(provider), pictures(provider, true, true), ...on(provider)]));
    expect(text("[data-part=cloud-note]")).toContain("Pictures of the task's window and your whole screen while no task runs go too.");
    mic().click();
    expect(intents).toEqual([{ type: "toggleLiveVoice" }]);
  });

  it("names who will get the speech and the pictures while it waits for microphone access", () => {
    show(state([open, talk("openai"), pictures("openai", true, false), on("openai")[0]!]));
    expect(text("[data-part=cloud-note]")).toContain("Please wait for microphone access.");
    expect(text("[data-part=cloud-note]")).toContain("Speech goes to OpenAI. Pictures of the task's window go too.");
  });

  it("adds what the bridge says after the pictures", () => {
    const talking = { type: "live_voice", voice_provider: "openai", on: true, connected: true, spent_usd: 0 } as const;
    show(state([open, talk("openai"), pictures("openai", true, false), { ...talking, reason: "" }, { type: "voice_listening" }, { ...talking, reason: "Slow network" }]));
    expect(text("[data-part=cloud-note]")).toContain("go too. Slow network");
  });

  it.each(["gemini", "gpt-live"] as const)("lets the person cancel while %s starts", (provider) => {
    show(state([open, talk(provider), { type: "ui/openingVoice", provider }]));
    expect(text("[data-part=cloud-note]")).toBe(`Starting cloud voice with ${provider === "gemini" ? "Gemini" : "OpenAI"}.`);
    expect(mic().disabled).toBe(false);
    mic().click();
    expect(intents).toEqual([{ type: "toggleLiveVoice" }]);
  });

  it("still stops a voice while a task runs, and starts none then", () => {
    show({ ...state([...started, talk("qwen"), ...on("qwen")]), view: "panel" });
    expect(mic().disabled).toBe(false);
    show({ ...state([...started, talk("qwen")]), view: "panel" });
    expect([mic().disabled, mic().title, part("talk-line").hidden]).toEqual([true, "Voice is turned on before a task, not while one runs", true]);
  });

  it("asks before each GPT-Live session, names all that OpenAI gets, and starts only on the agreement", () => {
    const asking: OverlayInput[] = [open, talk("gpt-live"), pictures("gpt-live", false, true), { type: "ui/askGptLive", asking: true }];
    show(state(asking.slice(0, 3)));
    expect(part("talk-line").hidden).toBe(true);
    mic().click();
    show(state(asking));
    expect(text("[data-part=talk-line] p")).toBe(
      "All microphone audio goes to OpenAI until you stop it, with pauses and short commands. So does up to 1 picture per second of your whole screen while no task runs.",
    );
    button("Cancel").click();
    button("Agree and start").click();
    expect(intents).toEqual([
      { type: "askGptLive", asking: true }, { type: "askGptLive", asking: false },
      { type: "toggleLiveVoice", provider: "gpt-live", continuous: true, screen: false, screenIdle: true },
    ]);
    show(state([...asking, { type: "ui/openingVoice", provider: "gpt-live" }]));
    expect(part("talk-line").hidden).toBe(true);
  });

  it("keeps typed tasks available while GPT-Live opens", () => {
    show(state([open, talk("gpt-live"), { type: "ui/openingVoice", provider: "gpt-live" }]));
    expect(input().placeholder).toContain("Wait for GPT-Live");
    expect(input().disabled).toBe(false);
  });

  it("says that OpenAI hears everything during GPT-Live, and what the session reserves", () => {
    show(state([open, talk("gpt-live"),
      { type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0.07, reason: "" }, { type: "voice_listening" }]));
    expect(text("[data-part=cloud-note]")).toBe("GPT-Live · OpenAI receives all microphone audio. $0.07 reserved in your voice budget.");
    expect(text("[data-part=cloud-badge]")).toBe("OpenAI · live mic");
    show(state([open, talk("gpt-live"),
      { type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_listening" }]));
    expect(text("[data-part=cloud-note]")).toBe("GPT-Live · OpenAI receives all microphone audio.");
  });

  it("names the pictures OpenAI gets during GPT-Live too", () => {
    show(state([open, talk("gpt-live"), pictures("gpt-live", false, true),
      { type: "live_voice", voice_provider: "gpt-live", on: true, connected: true, spent_usd: 0, reason: "" }, { type: "voice_listening" }]));
    expect(text("[data-part=cloud-note]")).toContain("Pictures of your whole screen while no task runs go too.");
  });

  it("is dictation's in Private mode, whatever cloud voice is picked", () => {
    const mail: OverlayInput = { type: "ui/setPreferences", chosen: { defaultView: "pill", sharing: { kind: "app", app: "Mail" } } };
    show(state([open, talk("qwen", false), mail]));
    expect([mic().disabled, part("talk-line").hidden]).toEqual([false, true]);
    mic().click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("says when a choice could not be saved, and why cloud voice went off", () => {
    show({ ...state([open]), unsaved: "The disk is full" });
    expect(text("[data-part=cloud-note]")).toBe("Your choice was not saved: The disk is full");
    show(state([open, ...on("gemini"), { type: "live_voice", voice_provider: "gemini", on: false, connected: false, spent_usd: 0, reason: "No key" }]));
    expect([text("[data-part=cloud-note]"), part("cloud-badge").hidden]).toEqual(["No key", true]);
  });

  it("leaves Run greyed out until there are words to run", () => {
    show(state([open]));
    expect(button("Run").disabled).toBe(true);
    show(state([open, { type: "ui/typed", text: "  " }]));
    expect(button("Run").disabled).toBe(true);
    show(state([open, { type: "ui/typed", text: "Open Notes" }]));
    expect(button("Run").disabled).toBe(false);
  });
});

describe("the History drawer", () => {
  const NOW = new Date(2026, 9, 14, 12, 0).getTime();
  const long = "Rename the screenshots on my Desktop by date\nand move them into a folder";
  const entry = (over: Partial<HistoryItem>): HistoryItem => ({
    atMs: NOW, request: long, mode: "act", outcome: "done", summary: "Renamed 14 files.", steps: 9, durationMs: 72_000, ...over,
  });
  const open: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/toggleDrawer", drawer: "history" }];
  const rows = (): HTMLElement[] => [...root.querySelectorAll<HTMLElement>("[data-part=history-drawer] li")];
  const head = (row: number): HTMLButtonElement => rows()[row]?.querySelector("button") as HTMLButtonElement;
  const opened = (): boolean[] => rows().map((_, i) => head(i).getAttribute("aria-expanded") === "true");
  const settle = async (): Promise<void> => void (await new Promise((done) => setTimeout(done, 0)));
  let read: ReturnType<typeof vi.fn<() => Promise<HistoryItem[]>>>;

  beforeEach(() => {
    read = vi.fn(async () => [entry({}), entry({ request: "Fill in the form", outcome: "stopped", summary: "", mode: "dry", steps: 1, durationMs: null })]);
    show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true, read);
  });

  it("shows a spoken request as a sentence, and keeps the words as they came to run again", async () => {
    read.mockResolvedValue([entry({ request: "GO TO MY CALENDAR" })]);
    show(state(open));
    await settle();
    expect(root.querySelector(".past-request")?.textContent).toBe("Go to my calendar");
    head(0).click();
    (root.querySelector(".past-reuse") as HTMLElement).click();
    expect(JSON.stringify(intents.at(-1))).toContain("GO TO MY CALENDAR");
  });

  it("reads the finished tasks each time it opens, not while it stays open", async () => {
    show(state([{ type: "ui/open" }]));
    expect(read).not.toHaveBeenCalled();
    show(state(open));
    show(state([...open, { type: "ui/toggleMic" }]));
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
    expect(rows().map((row) => row.querySelector(".past-request")?.textContent)).toEqual([long, "Fill in the form"]);
    show(state([{ type: "ui/open" }]));
    show(state(open));
    await settle();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("opens one task at a time, with its whole request, how it ended and what it took", async () => {
    show(state(open));
    await settle();
    expect(opened()).toEqual([false, false]);
    head(0).click();
    expect(opened()).toEqual([true, false]);
    expect(rows()[0]?.querySelector(".past-summary")?.textContent).toBe("Renamed 14 files.");
    expect(rows()[0]?.querySelector(".past-meta")?.textContent).toBe("Act · 9 steps · 1m 12s");
    head(1).click();
    expect(opened()).toEqual([false, true]);
    expect(rows()[1]?.querySelector(".past-summary")?.textContent).toBe("Stopped");
    expect(rows()[1]?.querySelector(".past-meta")?.textContent).toBe("Dry run · 1 step");
    head(1).click();
    expect(opened()).toEqual([false, false]);
  });

  it("puts a past request back in the box to edit, and runs nothing", async () => {
    const typing: OverlayInput[] = [...open, { type: "ui/typed", text: "half typed" }];
    show(state(typing));
    await settle();
    rows()[0]?.querySelector<HTMLButtonElement>(".past-reuse")?.click();
    show(state([...typing, { type: "ui/reuse", text: long }]));
    expect(root.querySelector("textarea")?.value).toBe(long);
    expect(document.activeElement).toBe(root.querySelector("textarea"));
    expect(intents).toEqual([{ type: "reuse", text: long }]);
  });

  it("does not offer a past request while a task runs", async () => {
    show(state([...started, ...open]));
    await settle();
    expect(rows()[0]?.querySelector<HTMLButtonElement>(".past-reuse")?.disabled).toBe(true);
  });

  it("says when there is nothing, and when the history cannot be read", async () => {
    read.mockResolvedValueOnce([]);
    show(state(open));
    await settle();
    expect(text("[data-part=history-drawer]")).toBe("No finished tasks yet.");
    show(state([{ type: "ui/open" }]));
    read.mockRejectedValueOnce(new Error("disk"));
    show(state(open));
    await settle();
    expect(text("[data-part=history-drawer]")).toBe("The history could not be read: disk");
  });

  it("reads them again when a task ends while it is open, after the task was kept", async () => {
    const order: string[] = [];
    read.mockImplementation(async () => (order.push("read"), [entry({})]));
    show(state([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "One", at: 0 }, { type: "ui/open" }, { type: "ui/toggleDrawer", drawer: "history" }]));
    await settle();
    order.length = 0;
    show(state([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "One", at: 0 }, { type: "ui/open" }, { type: "ui/toggleDrawer", drawer: "history" }, { type: "done", task: "t1", summary: "Done.", steps: 1 }]));
    order.push("kept");
    await settle();
    expect(order).toEqual(["kept", "read"]);
  });

  it.each(["opened", "focused"])("leaves the list alone when a task ends while a row is %s", async (how) => {
    document.body.append(root);
    const running: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "One", at: 0 }, { type: "ui/open" }, { type: "ui/toggleDrawer", drawer: "history" }];
    show(state(running));
    await settle();
    const row = rows()[0];
    if (how === "opened") head(0).click();
    else head(0).focus();
    show(state([...running, { type: "done", task: "t1", summary: "Done.", steps: 1 }]));
    await settle();
    expect(rows()[0]).toBe(row);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("names a mode it does not know as it was written", async () => {
    read.mockResolvedValueOnce([entry({ mode: "watch" })]);
    show(state(open));
    await settle();
    expect(root.querySelector(".past-meta")?.textContent).toBe("watch · 9 steps · 1m 12s");
  });

  it("shows a request as text, never as markup", async () => {
    read.mockResolvedValueOnce([entry({ request: "<b>x</b>" })]);
    show(state(open));
    await settle();
    expect(root.querySelector(".past-request b")).toBeNull();
  });

  it("says on its button whether it is open", () => {
    show(state([{ type: "ui/open" }]));
    expect(button("History").getAttribute("aria-expanded")).toBe("false");
    show(state(open));
    expect(button("History").getAttribute("aria-expanded")).toBe("true");
  });

  it("cannot be opened over a question", () => {
    show(state([...started, { type: "ui/open" }, { type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" }]));
    expect(button("History").disabled).toBe(true);
  });
});

describe("the speaker button", () => {
  const voiceOn: OverlayInput = { type: "live_voice", voice_provider: "gemini", on: true, connected: true, spent_usd: 0, reason: "" };
  const button = (): HTMLButtonElement => root.querySelector<HTMLButtonElement>("[data-part=voice-sound]")!;

  it("is there only while Cloud voice is on", () => {
    show(state([{ type: "ui/open" }]));
    expect(button().hidden).toBe(true);
    show(state([{ type: "ui/open" }, voiceOn]));
    expect(button().hidden).toBe(false);
    show(state([{ type: "ui/open" }, { type: "ui/openingVoice", provider: "gemini" }]));
    expect(button().hidden).toBe(false);
  });

  it("says what a click does, and that replies are muted", () => {
    const opened = state([{ type: "ui/open" }, voiceOn, { type: "voice_listening" }]);
    show(opened);
    expect(root.querySelector<HTMLInputElement>("[data-part=input]")!.placeholder).toBe("Wait for the microphone or type");
    const on = reduce(opened, { type: "voice_activity", state: "listening", text: "", resumes: false });
    show(reduce(on, { type: "voice_activity", state: "hearing", text: "", resumes: false }));
    expect(root.querySelector<HTMLInputElement>("[data-part=input]")!.placeholder).toContain("Speak or type");
    show(on);
    expect(button().getAttribute("aria-label")).toBe("Mute spoken replies");
    expect(button().dataset["muted"]).toBe("false");
    expect(root.querySelector<HTMLInputElement>("[data-part=input]")!.placeholder).toContain("Speak over a reply");
    button().click();
    expect(intents.at(-1)).toEqual({ type: "toggleVoiceSound" });
    show(reduce(on, { type: "ui/toggleVoiceSound" }));
    expect(button().getAttribute("aria-label")).toBe("Turn spoken replies on");
    expect(button().dataset["muted"]).toBe("true");
    expect(root.querySelector<HTMLInputElement>("[data-part=input]")!.placeholder).toBe("Speak or type. Replies are muted.");
  });
});

describe("first-use onboarding in the panel", () => {
  const starters = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=starters]")!;
  const chips = (): HTMLButtonElement[] => [...root.querySelectorAll<HTMLButtonElement>("[data-part=starter-chip]")];
  const demoBanner = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=demo-banner]")!;

  it("shows starter prompt chips with Calculator first, screen privacy note, and fills without auto-running", () => {
    show(state([{ type: "ui/open" }]));
    expect(starters().hidden).toBe(false);
    expect(demoBanner().hidden).toBe(true);
    expect(chips().map((c) => c.textContent)).toEqual([
      "Open Calculator, calculate 12 × 7, and leave the result on screen",
      "List my open windows",
      "Summarize what is on my screen",
    ]);
    expect(root.querySelector<HTMLElement>("[data-part=screen-privacy-note]")?.hidden).toBe(false);
    expect(text("[data-part=screen-privacy-note]")).toContain("cloud models may receive screen content");
    expect(text("[data-part=quick-tips]")).toContain("Esc Esc");
    const first = chips()[0]!;
    const expected = first.textContent!;
    first.click();
    expect(intents).toEqual([{ type: "typed", text: expected }]);
    expect((root.querySelector("textarea") as HTMLTextAreaElement).value).toBe(expected);
    // Typing hides the starter strip so the panel stays focused.
    show(state([{ type: "ui/open" }, { type: "ui/typed", text: expected }]));
    expect(starters().hidden).toBe(true);
  });

  it("shows the examples and tips only until a task was done", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    show(state([{ type: "ui/open" }]));
    expect(starters().hidden).toBe(true);
  });

  it("is two rows before a task: the status row comes with a task or Cloud voice", () => {
    const head = (): boolean => root.querySelector<HTMLElement>(".panel-head")!.hasAttribute("hidden");
    show(state([{ type: "ui/open" }]));
    expect(head()).toBe(true);
    show(state([{ type: "ui/open" }, { type: "live_voice", on: true, connected: true, spent_usd: 0, reason: "", voice_provider: "qwen" }]));
    expect(head()).toBe(false);
    show(state([...started, { type: "ui/open" }]));
    expect(head()).toBe(false);
  });

  it("tells a screen reader that it listens, and names the microphone's click, in both languages", () => {
    const said = (): string => text("[data-part=listening-said]");
    const open = state([{ type: "ui/open" }]);
    const mic = (name = "Microphone"): string => button(name).title;
    show(open);
    expect([said(), mic()]).toEqual(["Listening", "Stop listening"]);
    show({ ...open, uiLocale: "zh-CN" });
    expect([said(), mic("麦克风")]).toEqual(["正在监听", "停止监听"]);
    show({ ...open, micOn: false, uiLocale: "zh-CN" });
    expect([said(), mic("麦克风")]).toEqual(["", "开始监听"]);
  });

  it.each<[string, Partial<OverlayState>, string, string]>([
    ["a first task", {}, "正在听… 说出或输入任务", "Listening… say or type what to do"],
    ["a follow-up", { turns: [{ request: "Export", summary: "ok" }] }, "正在听… 说出或输入后续要求", "Listening… say or type a follow-up"],
    ["a first task with the mic off", { micOn: false }, "输入任务，或点击麦克风开启语音", "Type what to do (mic is off, click the mic to turn it on)"],
    ["a follow-up with the mic off", { micOn: false, turns: [{ request: "Export", summary: "ok" }] }, "输入后续要求", "Follow up"],
  ])("says in the box, in both languages, how to give %s", (_, more, zh, en) => {
    const placeholder = (): string | undefined => root.querySelector("textarea")?.placeholder;
    show({ ...state([{ type: "ui/open" }]), ...more });
    expect(placeholder()).toBe(en);
    show({ ...state([{ type: "ui/open" }]), ...more, uiLocale: "zh-CN" });
    expect(placeholder()).toBe(zh);
  });

  it("says what Run does while it changes a running task, in both languages", () => {
    const run = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=run]")!;
    const open = state([...started, { type: "ui/open" }]);
    show(open);
    expect([run().textContent, run().title]).toEqual(["Change", "Gives the running task your change."]);
    show({ ...open, uiLocale: "zh-CN" });
    expect([run().textContent, run().title]).toEqual(["修改", "把新指令交给正在执行的任务。"]);
  });

  it("keeps listening by the button beside the microphone", () => {
    show(state([{ type: "ui/open" }]));
    expect(button("Keep listening").getAttribute("aria-pressed")).toBe("false");
    button("Keep listening").click();
    expect(intents).toEqual([{ type: "toggleContinuous" }]);
    show(state([{ type: "ui/open" }, { type: "ui/toggleContinuous" }]));
    expect(button("Keep listening").getAttribute("aria-pressed")).toBe("true");
  });

  it("shows a clear Demo mode banner with a one-click switch to Settings, and a Demo starter chip", () => {
    show(reduce(initialState({ demo: true }), { type: "ui/open" }));
    expect(demoBanner().hidden).toBe(false);
    expect(demoBanner().textContent).toContain("Demo mode");
    expect(root.querySelector<HTMLButtonElement>("[data-part=demo-switch]")?.hidden).toBe(false);
    expect(root.querySelector<HTMLElement>("[data-part=screen-privacy-note]")?.hidden).toBe(true);
    expect(chips().map((c) => c.textContent)).toEqual(["Play the 4-step demo"]);
    root.querySelector<HTMLButtonElement>("[data-part=demo-switch]")!.click();
    expect(intents).toEqual([{ type: "openPane", pane: "models" }]);
  });

  it("shows forced Demo guidance without a model-switch button when started with --demo", () => {
    show(reduce(initialState({ demo: false, demoForced: true }), { type: "ui/open" }));
    expect(demoBanner().hidden).toBe(false);
    expect(demoBanner().textContent).toContain("Restart without --demo");
    expect(root.querySelector<HTMLButtonElement>("[data-part=demo-switch]")?.hidden).toBe(true);
    expect(chips().map((c) => c.textContent)).toEqual(["Play the 4-step demo"]);
  });

  it("shows missing setup prerequisites with direct fix actions, hidden in Demo mode", () => {
    const setupBanner = (): HTMLElement => root.querySelector<HTMLElement>("[data-part=setup-banner]")!;
    show(reduce(initialState({ setupGaps: { model: true, accessibility: false, screen: false } }), { type: "ui/open" }));
    expect(setupBanner().hidden).toBe(false);
    expect(setupBanner().textContent).toContain("Missing a task model");
    root.querySelector<HTMLButtonElement>("[data-part=setup-model]")!.click();
    root.querySelector<HTMLButtonElement>("[data-part=setup-demo]")!.click();
    expect(intents).toEqual([{ type: "openPane", pane: "models" }, { type: "useDemo" }]);
    intents = [];
    show(reduce(initialState({ setupGaps: { model: false, accessibility: true, screen: true } }), { type: "ui/open" }));
    expect(setupBanner().textContent).toContain("Accessibility and Screen Recording");
    root.querySelector<HTMLButtonElement>("[data-part=setup-permissions]")!.click();
    expect(intents).toEqual([{ type: "openWelcome" }]);
    // Demo mode clears the missing-setup banner.
    show(reduce(initialState({ demo: true, setupGaps: { model: true, accessibility: true, screen: true } }), { type: "ui/open" }));
    expect(setupBanner().hidden).toBe(true);
  });

  it("adapts quick tips to mode and pauseOnInput while always showing Esc Esc to stop", () => {
    show(reduce(initialState({ mode: "act", pauseOnInput: true }), { type: "ui/open" }));
    expect(text("[data-part=quick-tips]")).toBe("Enter to run · Esc Esc to stop · Move mouse or type to pause");
    show(reduce(initialState({ mode: "background", pauseOnInput: true }), { type: "ui/open" }));
    expect(text("[data-part=quick-tips]")).toBe("Enter to run · Esc Esc to stop · Input pauses during input steps");
    show(reduce(initialState({ mode: "dry", pauseOnInput: true }), { type: "ui/open" }));
    expect(text("[data-part=quick-tips]")).toBe("Enter to run · Esc Esc to stop");
    show(reduce(initialState({ mode: "act", pauseOnInput: false }), { type: "ui/open" }));
    expect(text("[data-part=quick-tips]")).toBe("Enter to run · Esc Esc to stop");
  });

  it("routes failure recovery by error category and stage while keeping the raw error", () => {
    const opened = (inputs: OverlayInput[]): OverlayState =>
      inputs.reduce(reduce, initialState({ defaultView: "panel" }));
    // Raw Gemini 404 (#336) with empty detail before any step ran -> Open Models + raw error kept.
    const rawGemini404 = "Error code: 404 - {'error': {'code': 404, 'message': 'models/gemini-2.0-flash is not found for API version v1beta', 'status': 'NOT_FOUND'}}";
    show(opened([...started, { type: "failed", task: "t1", reason: rawGemini404, detail: "" }]));
    expect(text("[data-part=answer]")).toBe(rawGemini404);
    expect(text("[data-part=recovery-hint]")).toContain("Settings → Models");
    button("Open Models").click();
    expect(intents).toEqual([{ type: "openPane", pane: "models" }]);
    // Generic 404 before any desktop step routes neutrally to Models without falsely claiming bad model name.
    intents = [];
    show(opened([...started, { type: "failed", task: "t1", reason: "HTTP 404 Not Found", detail: "" }]));
    button("Open Models").click();
    expect(intents).toEqual([{ type: "openPane", pane: "models" }]);
    // Generic 404 AFTER a desktop step ran is not misclassified as a model config failure.
    intents = [];
    show(opened([...started, { type: "step", task: "t1", n: 1, title: "Open link", dry: false }, { type: "failed", task: "t1", reason: "Page returned 404 Not Found", detail: "" }]));
    expect([...root.querySelectorAll("[data-part=ask-foot] button")].map((b) => b.textContent)).not.toContain("Open Models");
    // Bare "not found" errors before step 1 (e.g. missing app or file) must NOT route to Models.
    for (const ordinary of ["Application not found: Notepad", "File not found", "Window 404 closed"]) {
      show(opened([...started, { type: "failed", task: "t1", reason: ordinary, detail: "" }]));
      expect([...root.querySelectorAll("[data-part=ask-foot] button")].map((b) => b.textContent)).not.toContain("Open Models");
    }
    // Microphone / voice failure -> Open Voice.
    show(opened([...started, { type: "failed", task: "t1", reason: "Microphone access denied", detail: "" }]));
    button("Open Voice").click();
    expect(intents).toEqual([{ type: "openPane", pane: "voice" }]);
    // Permission failure -> Open Permissions (welcome wizard).
    intents = [];
    show(opened([...started, { type: "failed", task: "t1", reason: "Accessibility permission not granted", detail: "" }]));
    button("Open Permissions").click();
    expect(intents).toEqual([{ type: "openWelcome" }]);
    // Ordinary task failure -> no recovery button.
    show(opened([...started, { type: "failed", task: "t1", reason: "Couldn't find Export", detail: "nothing changed" }]));
    expect(
      [...root.querySelectorAll("[data-part=ask-foot] button")].map((b) => b.textContent || b.getAttribute("aria-label")),
    ).toEqual(["Retry", "Dismiss"]);
  });

  it("renders Chinese panel onboarding, starters, setup banner, and recovery hints when uiLocale is zh-CN", () => {
    show(reduce(initialState({ uiLocale: "zh-CN", setupGaps: { model: true, accessibility: false, screen: false } }), { type: "ui/open" }));
    expect(text("[data-part=run]")).toBe("执行");
    expect(text(".modes")).toContain("后台执行");
    expect(button("设置").title).toContain("快捷键");
    expect(chips()[0]?.textContent).toBe("打开计算器，计算 12 × 7，把结果留在屏幕上");
    expect(text("[data-part=screen-privacy-note]")).toContain("屏幕内容");
    expect(text("[data-part=setup-banner]")).toContain("任务模型");
    expect(text("[data-part=quick-tips]")).toContain("连按两次 Esc 停止");
    const failed = [...started, { type: "failed" as const, task: "t1", reason: "Missing OPENROUTER_API_KEY", detail: "" }]
      .reduce(reduce, initialState({ defaultView: "panel", uiLocale: "zh-CN" }));
    show(failed);
    expect(text("[data-part=status]")).toBe("失败");
    button("打开模型设置").click();
    expect(intents).toEqual([{ type: "openPane", pane: "models" }]);
  });
});

it("offers a visible choice only for a single queued request on a paused task", () => {
  const paused = state([...started, { type: "ui/open" },
    { type: "live_voice", voice_provider: "qwen", on: true, connected: true, spent_usd: 0, reason: "" },
    asBridge({ type: "paused", task: "t1", resumable: true, reason: "Paused" }),
    { type: "voice_queue", text: "打开计算器", count: 1 }]);
  show({ ...paused, uiLocale: "zh-CN" });
  const choice = root.querySelector<HTMLButtonElement>("[data-part=replace-paused]")!;
  expect(choice.hidden).toBe(false);
  expect(text("[data-part=cloud-next]")).toContain("等待执行：打开计算器");
  choice.click();
  expect(intents.at(-1)).toEqual({ type: "replacePaused", task: "t1", text: "打开计算器" });
  show({ ...paused, voiceNext: { text: "打开计算器", count: 2 } });
  expect(choice.hidden).toBe(true);
});
