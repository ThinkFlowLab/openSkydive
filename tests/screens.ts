import messages from "../bridge/openskydive_bridge/messages.json";
import { fill, LOCALES, textIn, type UiLocale } from "../src/i18n";
import { initialState, isRunning, reduce, type OverlayInput, type OverlayState, type Phase, type Preferences } from "../src/core/overlayState";
import type { Say, VoiceProvider, VoiceSource } from "../src/core/protocol";
import { readable, wordsOf, type Said } from "../src/core/said";
import { defaultBindings, NO_KEY_LABELS } from "../src/core/shortcuts";
import type { BrainId, BrainStatus, HistoryItem, LocalModelStatus, Settings } from "../src/settings/api";
import { createSettingsView, type SettingsView } from "../src/settings/settingsView";
import { alarmRetry, createAlarmView, type Ringing } from "../src/ui/alarmView";
import { createMascotView } from "../src/ui/mascotView";
import { createView, type Seeing } from "../src/ui/view";
import type { VoiceInfo } from "../src/ui/voice";
import { createWelcomeView } from "../src/welcome/welcomeView";
import { asBridge } from "./asBridge";
import { asCore, sentencesOf } from "./asCore";
import { FakeSettingsApi } from "./fakeSettingsApi";
import { FakeVoiceSetup } from "./fakeVoiceSetup";
import { FakeWelcomeApi } from "./fakeWelcomeApi";

/** The languages with text of their own; a screen is drawn in one of them. */
export type Tag = UiLocale;
export type Screen = (root: HTMLElement, tag: Tag) => Promise<void> | void;

/** Noon where the computer is, so that the days of the history are the same in every time zone. */
export const NOW = new Date(2026, 2, 20, 12).getTime();
const flush = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0));

/** The screen on which clicks go through the bar: only the stop key ends the task there. */
const NO_STOP = "clicks go through";
/** Whether a task runs on this screen with no Stop among the controls drawn. */
export const stopGone = (name: string, root: HTMLElement, drawn: HTMLElement[], tag: Tag): boolean =>
  name !== NO_STOP && isRunning(root.dataset["phase"] as Phase) && !drawn.some((node) => node.matches("button") && node.getAttribute("aria-label") === textIn(tag).bar.buttons.stop.label);

/** Tells of each screen whether Stop is elsewhere on the bar than on the first one that had it: a hand on its way to it would miss it. */
export function watchStop(bar: Element): (drawn: HTMLElement[]) => boolean {
  let first: string | undefined;
  return (drawn) => {
    const stop = drawn.find((node) => node.dataset["intent"] === "stop");
    if (stop === undefined) return false;
    const [own, from] = [stop.getBoundingClientRect(), bar.getBoundingClientRect()];
    const place = `${Math.round(own.left - from.left)}, ${Math.round(own.top - from.top)}`;
    first ??= place;
    return place !== first;
  };
}

/** Whether something stands between Stop and the words for its key, which then seem to be about that. */
export function keyApart(drawn: HTMLElement[]): boolean {
  const [stop, key] = [drawn.find((node) => node.dataset["intent"] === "stop"), drawn.find((node) => node.matches(".keys"))];
  return stop !== undefined && key !== undefined && Math.abs(stop.getBoundingClientRect().left - key.getBoundingClientRect().right) > 8;
}

/** The rows with a button that waits until it can be aimed at (`ButtonRow.look`) but no box, so that a move of theirs goes unseen. */
export const unseenRows = (drawn: HTMLElement[]): HTMLElement[] =>
  [...new Set(drawn.filter((node) => node.matches(".btn.primary")).map((node) => node.closest<HTMLElement>(".actions")))]
    .filter((row): row is HTMLElement => row !== null && row.getClientRects().length === 0);

/** Where each word of the node is, for a page with a layout: without the space a line that wraps may end in, which hangs over the edge. */
export const wordBoxes = (node: Element): DOMRect[] =>
  [...node.childNodes].filter((child) => child instanceof Text).flatMap((text) =>
    [...text.data.matchAll(/\S+/g)].flatMap(({ index, 0: word }) => {
      const range = document.createRange();
      range.setStart(text, index);
      range.setEnd(text, index + word.length);
      return [...range.getClientRects()];
    }));

type Edges = Pick<DOMRect, "left" | "right">;

/** Whether words leave their box sideways. WebKit may count the space a wrapped line ends in to a word: scrollWidth leaves it out. */
export function overruns(words: Edges[], box: Edges, { clientWidth, scrollWidth }: Pick<Element, "clientWidth" | "scrollWidth">): boolean {
  const fits = clientWidth > 0 && scrollWidth <= clientWidth; // text in a line has no width of its own here
  return words.some(({ left, right }) => left < box.left - 1 || (right > box.right + 1 && !fits));
}

/** Whether an icon of this width has a line that looks bold beside the bar's words: over 1.8 px. A stroke grows with its icon, drawn on a 12 px grid, unless the stylesheet keeps it from that. */
export const tooThick = ({ strokeWidth, vectorEffect }: Pick<CSSStyleDeclaration, "strokeWidth" | "vectorEffect">, width: number): boolean =>
  parseFloat(strokeWidth) * (vectorEffect === "non-scaling-stroke" ? 1 : width / 12) > 1.8;

/** How many pixels the words reach past their box, for the report. */
export const farthest = (words: Edges[], box: Edges): number =>
  Math.round(Math.max(0, ...words.flatMap(({ left, right }) => [box.left - left, right - box.right])));

const ATTRIBUTES = ["placeholder", "title", "aria-label", "data-chip", "alt", "data-dry"]; // the stylesheet writes data-dry

/** What a person can see or hear of a page: each text, tooltip and accessible name, in order. Hidden parts are left out. */
export function visible(root: Element): string[] {
  const said: string[] = [];
  const visit = (node: Node): void => {
    if (node instanceof Text) {
      const text = node.data.trim();
      if (text !== "") said.push(text);
    }
    if (!(node instanceof Element) || (node instanceof HTMLElement && node.hidden) || node.tagName === "svg") return;
    for (const name of ATTRIBUTES) {
      const value = node.getAttribute(name);
      if (value) said.push(`${name}: ${value}`);
    }
    node.childNodes.forEach(visit);
  };
  visit(root);
  return said;
}

/** Values for the core's sentences, by the name of their place. */
const VALUES: Record<string, Said> = {
  helper: "Jiuwen CUA", item: asCore("native.menu.permissions"), pane: asCore("core.setup.pane.screen"), command: "ollama pull m1", guide: "docs/local-model.md",
  model: "maker/m1", provider: "m1", id: "m1", path: "x/python3", variable: "OPENAI_API_KEY", variables: "OPENAI_API_KEY", error: "HTTP 401", problem: "HTTP 401",
  most: "5", length: "240", app: "Notes", script: "scripts/setup-agent.ps1", url: "https://a.test/v1", line: "12", column: "7",
  place: asCore("core.unread.place", { line: "12", column: "7" }), copy: "settings-unreadable.json", reason: "HTTP 401", locale: "de-DE", what: asCore("core.device.speakerStart"), why: asCore("core.dictation.noMicrophone"), code: "0x80040154", description: "HTTP 401", status: "404", detail: "HTTP 401", tag: "x/y", version: "9.9.9", address: "x/y", effect: "hm", message: asCore("core.setup.connection.ok"),
};
/** The core's sentence with a value in each of its places. */
const sample = ([code, text]: [string, string]): Said => asCore(code, Object.fromEntries([...text.matchAll(/\{(\w+)\}/g)].map(([, name]) => [name!, VALUES[name!]!])));
/** Each sentence the core has in these groups. */
const everyOne = (...groups: string[]): Said[] => groups.flatMap(sentencesOf).map(sample);
/** The field of an event with a sentence of the core, whose code goes beside it. */
const saidIn = (field: string, said: Said): object => (typeof said === "string" ? { [field]: said } : { [field]: said.text, say: { [field]: said.say } });
const refuses = (code: string) => (): Promise<never> => readable(Promise.reject(sample(sentencesOf(code)[0]!)));

/** What the bar says about a settings file it could not read, by what became of the file. */
const UNREAD: Record<string, Said> = (() => {
  const [unread, copy] = [asCore("core.unread.file", { place: VALUES["place"]! }), VALUES["copy"]!];
  return {
    replaced: asCore("core.unread.replaced", { unread, copy }),
    copied: asCore("core.unread.copied", { used: asCore("core.unread.goesOn"), unread, copy }),
    blocked: asCore("core.unread.blocked", { used: asCore("core.unread.careful"), error: "Permission denied (os error 13)" }),
  };
})();

// ---- the bar ------------------------------------------------------------------------------------

const PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==";
const HISTORY: HistoryItem[] = [
  { atMs: NOW - 86_400_000, request: "sort the invoices", mode: "act", outcome: "done", summary: "sorted", steps: 1, durationMs: 12_000 },
  { atMs: NOW - 3 * 86_400_000, request: "plan the trip", mode: "dry", outcome: "failed", summary: "", steps: 22, durationMs: null },
  { atMs: NOW - 400 * 86_400_000, request: "open the notes", mode: "guide", outcome: "stopped", summary: "", steps: 0, durationMs: 3_700_000 },
] as HistoryItem[];

const KEYS = { ...NO_KEY_LABELS, toggle: "K1", mic: "K2", run: "Enter" };

interface Bar {
  past?: HistoryItem[];
  keys?: typeof KEYS;
  inputs?: OverlayInput[];
  start?: Preferences;
  /** What no event can set. */
  more?: Partial<OverlayState>;
  voice?: VoiceInfo;
  seeing?: Seeing;
  readPast?: () => Promise<HistoryItem[]>;
  after?: (root: HTMLElement) => Promise<void> | void;
}

const bar = ({ inputs = [], start = {}, more = {}, voice = { available: true }, past = HISTORY, readPast = async () => past, keys = KEYS, seeing, after }: Bar): Screen => async (root, tag) => {
  const state = inputs.reduce(reduce, initialState({ ...start, uiLocale: tag }));
  createView(root, () => {}, () => keys, voice, readPast, seeing, async () => {}, async () => {})({ ...state, ...more });
  await flush();
  await after?.(root);
  await flush();
};

const open: OverlayInput = { type: "ui/open" };
const sent: OverlayInput[] = [open, { type: "ui/submit", task: "t1", text: "export the report", at: 0 }];
const step = (n: number, dry = false): OverlayInput => ({ type: "step", task: "t1", n, title: `step ${n}`, dry });
const working: OverlayInput[] = [...sent, step(1), step(2)];
const done: OverlayInput = { type: "done", task: "t1", summary: "saved", steps: 2 };
const failed = (reason: string, detail = ""): OverlayInput => ({ type: "failed", task: "t1", reason, detail });
const guide = (n: number, total: number): OverlayInput =>
  ({ type: "guide", task: "t1", n, total, title: `mark ${n}`, shape: "none", x: 0, y: 0, w: 0, h: 0, label: `mark ${n}` });
const ask = (extra: object = {}): OverlayInput => ({ type: "confirm", task: "t1", id: "c1", question: "send it?", allow: "send", ...extra }) as OverlayInput;
const paused = (reason: string, resumable = true): OverlayInput => (asBridge({ type: "paused", task: "t1", reason, resumable }));
const talk = (source: VoiceSource, ready = true): Partial<OverlayState> => ({ talk: { source, ready } }) as Partial<OverlayState>;
const link = (provider: VoiceProvider, connected = true, reason = "", on = true): OverlayInput =>
  ({ type: "live_voice", voice_provider: provider, on, connected, spent_usd: 0.25, reason });
const listening: OverlayInput = { type: "voice_listening" };
const activity = (state: "listening" | "hearing" | "thinking" | "speaking", text = "", resumes = false): OverlayInput =>
  ({ type: "voice_activity", state, text, resumes });
const cloud: OverlayInput[] = [link("qwen"), listening];
const pictures = (provider: VoiceProvider): OverlayInput =>
  ({ type: "ui/setPreferences", chosen: { sharing: { kind: "all" }, voicePictures: { [provider]: { task: true, idle: true } } } });
const alert = (say: Say): OverlayInput => ({ type: "voice_alert", text: "R1", say: { text: say } });
const SENTENCE = "open the report from last week and copy the total of every month into the table that I sent to Anna";
const readBack = (numbers: string, waits = false): OverlayInput => ({
  type: "voice_number", id: "n1", question: "R1", note: waits ? "N1" : "",
  say: { question: { code: "voiceSaid.readBack", values: { numbers } }, ...(waits ? { note: { code: "voiceSaid.numberWaits", values: {} } } : {}) },
});
const steer: OverlayInput = { type: "ui/steer", text: "as a pdf" };
const steered = (state: "taken" | "read" | "not_taken"): OverlayInput => ({ type: "steer", task: "t1", state });
const FAILED_LINK = "Voice connection failed.";

/** Every sentence of the bridge in this group, by its code, with a word for each value. */
const told = (group: keyof typeof messages): [string, Say][] =>
  Object.entries(messages[group]).map(([key, text]) => [`${group}.${key}`, { code: `${group}.${key}`, values: Object.fromEntries([...text.matchAll(/\{(\w+)\}/g)].map(([, name]) => [name, "E1"])) }]);

const one = (code: string, values: Say["values"] = {}): Say => ({ code, values });
/** The two longest questions, as the bridge puts them together. */
const AREA = one("ask.takeOver", { step: one("ask.area", {
  app: "Mail", block: one("ask.block", { width: 32, height: 32, colour: "E1" }), most: 20, seconds: 30, text: one("ask.textLines", { count: 2 }),
  place: one("ask.place", { left: 1, right: 2, top: 3, bottom: 4, width: 5, height: 6, where: one("where.middle"), share: "9%" }),
  aim: one("ask.aim"), gap: one("ask.gap"), stop: one("ask.stop"),
}) });
const COMMAND = one("ask.keysGoTo", { app: "Mail", question: one("ask.takeOver", { step: one("ask.stepRuns", { step: "step 1", question: one("ask.codeDecides", { step: one("ask.run", { where: one("ask.someApp"), what: "E1" }) }) }) }) });

/** A page whose question is further down than can be seen. */
const BELOW: Seeing = {
  edges: (node) => (node.getAttribute("data-part") === "panel-body" ? { top: 0, bottom: 100 } : node.getAttribute("data-part") === "question" ? { top: 500, bottom: 600 } : { top: 0, bottom: 0 }),
  later: (run) => run(),
  now: () => 0,
  after: () => {},
};
const picturesOf = (provider: VoiceProvider, task: boolean, idle: boolean): OverlayInput =>
  ({ type: "ui/setPreferences", chosen: { sharing: { kind: "all" }, voicePictures: { [provider]: { task, idle } } } });

const pillAndPanel = (name: string, one: Bar): [string, Screen][] => [
  [`${name}, pill`, bar(one)],
  [`${name}, panel`, bar({ ...one, more: { view: "panel", ...one.more } })],
];

const BAR: [string, Screen][] = [
  ["empty box", bar({ inputs: [open] })],
  ["confirmation level choices", bar({
    inputs: working,
    after: (root) => root.querySelector<HTMLButtonElement>('[data-part="confirm-level"]')?.click(),
  })],
  ["confirmation level choices, all", bar({
    inputs: working,
    start: { confirmRisky: true, confirmAll: true },
    after: (root) => root.querySelector<HTMLButtonElement>('[data-part="confirm-level"]')?.click(),
  })],
  ["confirmation level lowering", bar({
    inputs: working,
    start: { confirmRisky: true },
    after: (root) => {
      root.querySelector<HTMLButtonElement>('[data-part="confirm-level"]')?.click();
      root.querySelector<HTMLButtonElement>('[data-level="off"]')?.click();
    },
  })],
  ["empty box, microphone off", bar({ inputs: [open, { type: "ui/toggleMic" }] })],
  ["empty box, no voice here", bar({ inputs: [open], voice: { available: false, reason: null } })],
  ["empty box, not listening", bar({ inputs: [open], more: { invited: false, micAtOpen: false, focused: false } })],
  ["empty box, not listening, keyboard on it", bar({ inputs: [open], more: { invited: false, micAtOpen: false, focused: true } })],
  ...(["act", "background", "dry", "guide"] as const).map((mode): [string, Screen] => [`words to run, ${mode}`, bar({ inputs: [open, { type: "ui/setMode", mode }, { type: "ui/typed", text: "sort it" }] })]),
  ...([["", {}], [", not listening", { more: { invited: false } }], [", cloud voice", { inputs: [open, ...cloud, activity("listening")] }]] as [string, Bar][]).map(([name, more]): [string, Screen] => [`empty box after a first task${name}`, (root, tag) => {
    localStorage.setItem("openskydive.taskDone", "true");
    return bar({ inputs: [open], ...more })(root, tag);
  }]),
  ["typed words", bar({ inputs: [open, { type: "ui/typed", text: "sort it" }] })],
  ...(["core.dictation.off", "core.dictation.notOnThisMac", "core.microphone.off"].map((code): [string, Screen] => [`dictation is off, ${code}`, (root, tag) =>
    bar({ inputs: [open], voice: { available: false, reason: wordsOf(sample(sentencesOf(code)[0]!), tag) } })(root, tag)])),
  ["dictation stopped", (root, tag) =>
    bar({ inputs: [open], voice: { available: true, stopped: wordsOf(asCore("dictation.tryAgain", { reason: asCore("core.dictation.stopped", { description: "HTTP 401" }) }), tag) } })(root, tag)],
  ["dictation by name", bar({ inputs: [open], voice: { available: true, name: "D1" } })],
  ["cloud voice hears words over typed ones", bar({ inputs: [open, ...cloud, { type: "ui/typed", text: "sort it" }, activity("hearing", "open the notes")] })],
  ["the mic is off over typed words", bar({ inputs: [open, { type: "ui/toggleMic" }, { type: "ui/typed", text: "sort it" }] })],
  ["cloud voice picked", bar({ inputs: [open], more: talk("qwen") })],
  ["cloud voice picked, not set up", bar({ inputs: [open], more: talk("qwen", false) })],
  ["GPT-Live asks", bar({ inputs: [open, pictures("gpt-live")], more: { ...talk("gpt-live"), asksGptLive: true } })],
  ["GPT-Live asks, no pictures", bar({ inputs: [open], more: { ...talk("gpt-live"), asksGptLive: true } })],
  ...(["dry", "guide", "background"] as const).map((mode): [string, Screen] => [`mode ${mode}`, bar({ inputs: [open, { type: "ui/setMode", mode }] })]),
  ["setup gaps", bar({ inputs: [open], start: { setupGaps: { model: true, accessibility: true, screen: true } } })],
  ["open key lost", bar({ inputs: [open], start: { keyTrouble: { open: { keys: "K8", instead: "K9" }, stop: false } } })],
  ["both open keys lost", bar({ inputs: [open], start: { keyTrouble: { open: { keys: "K8", instead: null }, stop: false } } })],
  ["Esc lost, pill", bar({ inputs: working, start: { keyTrouble: { open: null, stop: true } } })],
  ["Esc lost, panel", bar({ inputs: [...working, open], start: { keyTrouble: { open: null, stop: true } } })],
  ["model gap", bar({ inputs: [open], start: { setupGaps: { model: true, accessibility: false, screen: false } } })],
  ["permission gap", bar({ inputs: [open], start: { setupGaps: { model: false, accessibility: true, screen: false } } })],
  ["demo", bar({ inputs: [open], start: { demo: true } })],
  ["demo forced", bar({ inputs: [open], start: { demoForced: true } })],
  ["choice not saved", bar({ inputs: [open], more: { unsaved: "E1" } })],
  ["history", bar({
    inputs: [open, { type: "ui/toggleDrawer", drawer: "history" }],
    after: (root) => {
      root.querySelectorAll<HTMLElement>(".past-body").forEach((body) => (body.hidden = false));
      [...root.querySelectorAll(".past-when")].at(-1)!.lastChild!.textContent = "30 September 2025"; // differs between computers; longer than any the drawer writes
    },
  })],
  ["history, unread", bar({ inputs: [open, { type: "ui/toggleDrawer", drawer: "history" }], readPast: async () => { throw new Error("E1"); } })],
  ["history, no words of its own", bar({
    inputs: [open, { type: "ui/toggleDrawer", drawer: "history" }], past: [{ ...HISTORY[0]!, summary: "", durationMs: 65_000 }],
    after: (root) => root.querySelectorAll<HTMLElement>(".past-body").forEach((body) => (body.hidden = false)),
  })],
  ["question out of sight", bar({ inputs: [...working, ask()], more: { view: "panel" }, seeing: BELOW })],
  ["picture question out of sight", bar({ inputs: [...working, ask({ preview: PNG, allow: "" }), open, { type: "ui/pictureShown", id: "c1" }], seeing: BELOW })],
  ["question, all steps", bar({ inputs: [...working, ask()], more: { view: "panel" }, after: (root) => root.querySelector<HTMLElement>("[data-part=steps-more]")?.click() })],
  ["one step more than the last", bar({ inputs: [...working, ask()], more: { view: "panel", steps: [{ n: 1, title: "step 1", dry: false }, { n: 2, title: "step 2", dry: false }] } })],
  ["paused where the mouse pauses nothing", bar({ start: { pauseOnInput: false }, inputs: [...working, paused("Paused")], more: { view: "pill" } })],
  ...["Holding…", "Waiting until you stop using the mouse and keyboard", "Paused: you used the mouse or keyboard while voice held the task. Say 继续 or press Resume"]
    .map((reason): [string, Screen] => [`paused: ${reason}`, bar({ inputs: [...working, paused(reason)], more: { view: "panel" } })]),
  ["paused over a click nobody was asked about", bar({ inputs: [...working, { type: "paused", task: "t1", reason: "R1", resumable: true, say: { reason: { code: "paused.clickedUnasked", values: { text: "'E1'" } } } }] })],
  ["paused by hand", bar({ inputs: [...working, paused("Paused: you used the mouse or keyboard")], more: { view: "pill" } })],
  ["nothing asked yet", bar({ inputs: sent, more: { request: "", view: "pill" } })],
  ["not listening, no key", bar({ inputs: [open], more: { invited: false, micAtOpen: false }, keys: NO_KEY_LABELS })],
  ["change read by the agent", bar({ inputs: [...working, steer, steered("taken"), steered("read"), step(3)], more: { view: "panel" } })],
  ["GPT-Live asks, task window", bar({ inputs: [open, picturesOf("gpt-live", true, false)], more: { ...talk("gpt-live"), asksGptLive: true } })],
  ["GPT-Live asks, whole screen", bar({ inputs: [open, picturesOf("gpt-live", false, true)], more: { ...talk("gpt-live"), asksGptLive: true } })],
  ["cloud voice, task window", bar({ inputs: [open, picturesOf("qwen", true, false), ...cloud] })],
  ["cloud voice, whole screen", bar({ inputs: [open, picturesOf("qwen", false, true), ...cloud] })],
  ["local voice on", bar({ inputs: [open, link("asr-chat"), listening] })],
  ["voice lost with the agent", bar({ inputs: [open, { ...link("qwen", false, "", false), ...saidIn("reason", asCore("bar.said.voiceLost")) } as OverlayInput] })],
  ...["seesLess", "callerLeft", "updating", "notStarted", "notReached"].flatMap((why) =>
    pillAndPanel(`the core ended the task, ${why}`, { inputs: [...working, { ...failed(""), ...saidIn("reason", sample(sentencesOf(`core.task.${why}`)[0]!)) } as OverlayInput] })),
  ["the bar stays unclickable", bar({ inputs: [...working, { type: "hands", task: "t1", state: "free", agreement: "a1", ...saidIn("notice", asCore("core.task.stuck", {
    message: asCore("core.task.stuckBoth", { first: asCore("core.task.stuckClicks", { error: "HTTP 401" }), second: asCore("core.task.stuckEsc", { error: "HTTP 401" }) }),
  })) } as OverlayInput] })],
  ...["echoNotStarted", "failed", "stopped"].map((how): [string, Screen] => {
    const why = sample(sentencesOf(`core.device.${how}`)[0]!) as Exclude<Said, string>;
    return [`the audio device stopped voice, ${how}`, bar({ inputs: [open, { ...link("qwen", false, `Cloud voice stopped: ${why.text}`, false), say: { reason: { code: "voiceOff.deviceFailed", values: { why: why.say } } } } as OverlayInput] })];
  }),
  ["history, answered", bar({
    inputs: [open, { type: "ui/toggleDrawer", drawer: "history" }],
    past: [{ ...HISTORY[0]!, outcome: "answered" }],
  })],
  ["history, empty", bar({ inputs: [open, { type: "ui/toggleDrawer", drawer: "history" }], past: [] })],
  ["the recognizer missed a change", bar({ inputs: [...working, ...cloud, paused("Paused"), alert({ code: "voiceSaid.undeliveredWords", values: { words: "改成蓝色" } })], more: { view: "pill" } })],
  ["the recognizer missed a request", bar({ inputs: [...working, ...cloud, alert({ code: "voiceSaid.sayAgainWords", values: { words: "改成蓝色" } })], more: { view: "pill" } })],
  ["private mode, no app", bar({ start: { sharing: { kind: "unpicked" } }, inputs: sent, more: { view: "panel" } })],
  ["settings unread", bar({ inputs: [open, { type: "ui/settingsUnread" } as OverlayInput], more: { view: "panel" } })],
  ...["replaced", "copied", "blocked"].flatMap((how) => (["pill", "panel"] as const).map((view): [string, Screen] => [`settings unread, ${how}, ${view}`, (root, tag) =>
    bar({ inputs: [open, { type: "ui/settingsUnread", detail: wordsOf(UNREAD[how]!, tag) }], more: { view } })(root, tag)])),
  ...pillAndPanel("thinking", { inputs: sent }),
  ...pillAndPanel("working", { inputs: working }),
  ...pillAndPanel("working without a step", { inputs: sent, more: { phase: "working" } }),
  ...pillAndPanel("dry run", { inputs: [open, { type: "ui/setMode", mode: "dry" }, ...sent.slice(1), step(1, true)] }),
  ...pillAndPanel("plan done", { inputs: [open, { type: "ui/setMode", mode: "dry" }, ...sent.slice(1), step(1, true), done] }),
  ...pillAndPanel("sharing one app", { start: { sharing: { kind: "app", app: "A1" } }, inputs: working }),
  ...pillAndPanel("sharing an app with a long name", { start: { sharing: { kind: "app", app: "Microsoft PowerPoint" } }, inputs: working }),
  ...pillAndPanel("question while sharing an app with a long name", { start: { sharing: { kind: "app", app: "Microsoft PowerPoint" } }, inputs: [...working, ask()] }),
  ...pillAndPanel("question while sharing, with cloud voice", { start: { sharing: { kind: "app", app: "Microsoft PowerPoint" } }, inputs: [...working, ...cloud, ask()] }),
  ...pillAndPanel("configured model", { inputs: [...working, { type: "task_model", task: "t1", model: "maker/m1", brain: false }] }),
  ...pillAndPanel("realtime model", { inputs: [...working, { type: "task_model", task: "t1", model: "gemini-live-1", brain: true }] }),
  ...pillAndPanel("Qwen model", { inputs: [...working, { type: "task_model", task: "t1", model: "qwen3.8-omni-1", brain: true }] }),
  ...pillAndPanel("guiding", { inputs: [...sent, guide(1, 2)] }),
  ...pillAndPanel("last guide", { inputs: [...sent, guide(1, 0), done] }),
  ["guide with a request waiting", bar({ inputs: [...sent, ...cloud, guide(1, 1), done, { type: "voice_queue", text: "next one", count: 1 }], more: { view: "pill" } })],
  ["guide finished", bar({ inputs: [...sent, guide(1, 1), { ...done, summary: "" } as OverlayInput, { type: "ui/guideNext" }], more: { view: "panel" } })],
  ...pillAndPanel("paused", { inputs: [...working, paused("Paused")] }),
  ...pillAndPanel("question", { inputs: [...working, ask()] }),
  ["question collapsed", bar({ inputs: [...working, ask({ whole: true })], more: { view: "pill" } })],
  ["question with a picture", bar({ inputs: [...working, ask({ preview: PNG, screen_text: ["row"], target: "the row" }), open] })],
  ["question whose picture is missing", bar({ inputs: [...working, ask({ preview: "" }), open] })],
  ["a yes too early", bar({ inputs: [...working, ...cloud, ask({ whole: true }), { type: "ui/unseenYes" }], more: { view: "pill" } })],
  ["a yes to a missing picture", bar({ inputs: [...working, ...cloud, ask({ preview: "" }), { type: "ui/unseenYes" }], more: { view: "pill" } })],
  ["a yes behind new words", bar({ inputs: [...working, ...cloud, ask(), { type: "ui/steer", text: "to Bob" }, { type: "ui/unseenYes" }], more: { view: "pill" } })],
  ["a yes while paused", bar({ inputs: [...working, ...cloud, ask(), paused("Paused"), { type: "ui/unseenYes" }], more: { view: "pill" } })],
  ["the helper ended, no voice", bar({ inputs: [...working, { type: "helper_ended", reason: "R1" }], more: { view: "pill" } })],
  ["clicks go through", bar({ inputs: [...working, { type: "hands", task: "t1", state: "busy", agreement: "a1" }] })],
  ...pillAndPanel("done", { inputs: [...working, done] }),
  ["done, folded", bar({ inputs: [...working, { type: "ui/close" }, done, { type: "ui/settle" }] })],
  ...pillAndPanel("stopped", { inputs: [...working, { type: "ui/stop" }] }),
  ["stopped with cloud voice", bar({ inputs: [...sent, ...cloud, { type: "ui/stop" }] })],
  ["answered, folded", bar({ inputs: [...sent, { type: "ui/close" }, { ...done, steps: 0, result: "answered" } as OverlayInput, { type: "ui/settle" }] })],
  ["stopped, folded", bar({ inputs: [...working, { type: "ui/stop" }, { type: "ui/settle" }] })],
  ["a request that was changed", bar({ inputs: [...working, steer, steered("read"), { type: "ui/stop" }, { type: "ui/open", followUp: true }] })],
  ["follow up", bar({ inputs: [...working, { type: "ui/stop" }, { type: "ui/open", followUp: true }] })],
  ["stopped, a plan run for real", bar({ inputs: [...sent, { type: "ui/stop" }], more: { mode: "dry" } })],
  ["stopped, opened", bar({ inputs: [...working, { type: "ui/stop" }, open] })],
  ["done, opened", bar({ inputs: [...working, done, open] })],
  ["done, new task", bar({ inputs: [...working, done, open, { type: "ui/newTask" }] })],
  ["failed, new task", bar({ inputs: [...working, failed("no answer"), open, { type: "ui/newTask" }] })],
  ...pillAndPanel("failed", { inputs: [...working, failed("E1", "why")] }),
  ["failed on the model", bar({ inputs: [...sent, failed("HTTP 404")], more: { view: "panel" } })],
  ["failed on voice", bar({ inputs: [...sent, failed("microphone")], more: { view: "panel" } })],
  ["failed on a permission", bar({ inputs: [...sent, failed("not trusted")], more: { view: "panel" } })],
  ["change being sent", bar({ inputs: [...working, steer], more: { view: "panel" } })],
  ["change taken", bar({ inputs: [...working, steer, steered("taken")], more: { view: "panel" } })],
  ["change taken, paused", bar({ inputs: [...working, steer, steered("taken"), paused("Paused")], more: { view: "panel" } })],
  ["change read", bar({ inputs: [...working, steer, steered("read")], more: { view: "panel" } })],
  ["change not taken", bar({ inputs: [...working, steer, steered("not_taken")], more: { view: "panel" } })],
  ["another agent's change not taken", bar({ inputs: [...working, steer, steered("not_taken")], more: { view: "panel", fromAgent: true } })],
  ["change after the end", bar({ inputs: [...working, steer, done], more: { view: "panel" } })],
  ["cloud voice opening", bar({ inputs: [open, { type: "ui/openingVoice", provider: "qwen" }] })],
  ["cloud voice waits for quiet", bar({ inputs: [open, { type: "ui/openingVoice", provider: "gpt-live" }] })],
  ["cloud voice waits for the microphone", bar({ inputs: [open, link("qwen")] })],
  ["cloud voice muted", bar({ inputs: [open, ...cloud, activity("listening")], start: { voiceSound: false } })],
  ["cloud voice, pictures", bar({ inputs: [open, pictures("qwen"), ...cloud] })],
  ...(["listening", "hearing", "thinking", "speaking"] as const).flatMap((now) => pillAndPanel(`cloud voice ${now}`, { inputs: [...working, ...cloud, activity(now)] })),
  ["local voice thinking", bar({ inputs: [...working, link("asr-chat"), listening, activity("thinking")] })],
  ["cloud voice connecting", bar({ inputs: [open, link("qwen", false), listening] })],
  ["cloud voice reconnecting", bar({ inputs: [open, ...cloud, link("qwen", false)] })],
  ["cloud voice offline", bar({ inputs: [open, ...cloud, link("qwen", false, FAILED_LINK)], more: { draft: "sort it" } })],
  ["voice did not connect", bar({ inputs: [open, { type: "ui/voiceNotConnected" }] })],
  ["GPT-Live waits", bar({ inputs: [open, link("gpt-live", false)] })],
  ["GPT-Live connecting", bar({ inputs: [open, link("gpt-live", false), listening] })],
  ["GPT-Live on", bar({ inputs: [open, pictures("gpt-live"), link("gpt-live"), listening] })],
  ["GPT-Live in private mode", bar({ inputs: [open, link("gpt-live"), listening], more: { sharing: { kind: "app", app: "A1" } } })],
  ["voice did a thing", bar({ inputs: [open, ...cloud, { type: "voice_intent", intent: "start_task", text: "sort it", heard: "sort it", done: true, note: "" }] })],
  ["voice did not do it", bar({ inputs: [open, ...cloud, { type: "voice_intent", intent: "start_task", text: "", heard: "sort it", done: false, note: "N1" }] })],
  ...(["steer", "pause", "resume", "stop", "answer", "later_kind"] as const).map((intent): [string, Screen] => [
    `voice did ${intent}`, bar({ inputs: [open, ...cloud, { type: "voice_intent", intent, text: "", heard: "sort it", done: intent !== "answer", note: "N1" }] }),
  ]),
  ["voice cancelled the next", bar({ inputs: [open, ...cloud, { type: "voice_intent", intent: "cancel_next", text: "", heard: "", done: true, note: "" }] })],
  ["a change that was lost", bar({
    inputs: [...working, ...cloud, paused("Paused by voice"), alert({ code: "voiceSaid.undeliveredWords", values: { words: "as a pdf" } }),
      { type: "voice_intent", intent: "pause", text: "", heard: "as a pdf", done: true, note: "N1", say: { note: { code: "voiceSaid.undelivered", values: {} } } }],
    more: { view: "panel" },
  })],
  ...pillAndPanel("request waiting", { inputs: [...working, ...cloud, { type: "voice_queue", text: "next one", count: 3 }] }),
  ...pillAndPanel("request waiting, paused", { inputs: [...working, ...cloud, paused("Paused"), { type: "voice_queue", text: "next one", count: 1 }] }),
  ...pillAndPanel("number read back", { inputs: [...working, ...cloud, paused("Paused by voice"), readBack("1500")] }),
  ...pillAndPanel("number read back, no answer yet", { inputs: [...working, ...cloud, paused("Paused by voice"), readBack("129312, 1231", true)] }),
  ["number read back, no task", bar({ inputs: [open, ...cloud, readBack("1500", true)] })],
  ["number read back after a task, in many words", bar({ inputs: [...working, done, ...cloud, readBack(`“${SENTENCE}”`, true)], more: { view: "pill" } })],
  ...pillAndPanel("number read back, from right to left", { inputs: [...working, ...cloud, paused("Paused by voice"), readBack("“حوّل ألفًا وخمسمئة إلى آنا”")] }),
  ["number read back under a question", bar({ inputs: [...working, ...cloud, readBack("1500"), ask()], more: { view: "panel" } })],
  ["paused by voice", bar({ inputs: [...working, ...cloud, paused("Paused by voice"), activity("listening")], more: { view: "pill" } })],
  ["paused by voice, a change is said", bar({ inputs: [...working, ...cloud, paused("Paused by voice"), activity("hearing", SENTENCE)], more: { view: "pill" } })],
  ["paused by voice, may go on", bar({ inputs: [...working, ...cloud, paused("Paused by voice"), activity("listening", "", true)], more: { view: "pill" } })],
  ...(["held", "cut", "erased", "deaf", "paused", "doubt", "stopped", "waits"] as const).map((why): [string, Screen] => [`dictation, ${why}`, (root, tag) =>
    bar({ inputs: [open], voice: { available: true, held: fill(textIn(tag).dictation[why], { words: "sort it" }) } })(root, tag)]),
  ["voice picked, task runs", bar({ inputs: working, more: { ...talk("qwen"), view: "panel" } })],
  ["star prompt", async (root, tag) => {
    localStorage.setItem("openskydive.starPrompt", "2");
    const show = createView(root, () => {}, () => KEYS, true, async () => HISTORY, undefined, async () => {});
    let state = initialState({ uiLocale: tag });
    for (const input of [...working, { type: "task_model", task: "t1", model: "maker/m1", brain: false }, done] as OverlayInput[]) show((state = { ...reduce(state, input), view: "panel" }));
  }],
  ...([["idle", []], ["thinking", sent], ["working", [...sent]], ["guiding", [...sent, guide(1, 1)]], ["guiding, nothing named", sent]] as [string, OverlayInput[]][]).map(([name, inputs]): [string, Screen] => [
    `mascot ${name}`, (root, tag) => {
      const state = inputs.reduce(reduce, initialState({ uiLocale: tag }));
      createMascotView(root, { invoke: async () => undefined }, () => () => {})(name === "working" ? { ...state, phase: "working" } : name.endsWith("named") ? { ...state, phase: "guiding" } : state);
    },
  ]),
  ...(["panel", "pill"] as const).flatMap((view) => told("failed").map(([code, reason]): [string, Screen] => [
    `${code}, ${view}`, bar({ inputs: [...working, { ...failed("R1"), say: { reason, detail: { code: "after.mayHaveChanged", values: {} } } } as OverlayInput], more: { view } })])),
  ["nothing changed", bar({ inputs: [...sent, { ...failed("E1", "D1"), say: { detail: { code: "after.nothingChanged", values: {} } } } as OverlayInput], more: { view: "panel" } })],
  ...told("voiceOff").map(([code, reason]): [string, Screen] => [code, bar({ inputs: [open, { ...link("qwen", false, "R1", false), say: { reason } } as OverlayInput] })]),
  ...told("voiceLink").map(([code, reason]): [string, Screen] => [code, bar({ inputs: [open, ...cloud, { ...link("qwen", false, "R1"), say: { reason } } as OverlayInput] })]),
  ...told("voiceSaid").map(([code, say]): [string, Screen] => [code, bar({ inputs: [...working, ...cloud, alert(say)], more: { view: "pill" } })]),
  ["voice did not do it, in the bridge's words", bar({ inputs: [open, ...cloud, { type: "voice_intent", intent: "start_task", text: "", heard: "sort it", done: false, note: "N1", say: { note: { code: "voiceSaid.queued", values: {} } } }] })],
  ...(["panel", "pill"] as const).flatMap((view) => [...told("ask"), ...told("shortcut"), ...told("where")].map(([code, question]): [string, Screen] =>
    [`${code}, ${view}`, bar({ inputs: [...working, ask({ say: { question } })], more: { view } })])),
  ...told("allow").map(([code, allow]): [string, Screen] => [code, bar({ inputs: [...working, ask({ say: { allow } })], more: { view: "pill" } })]),
  ["question about an area", bar({ inputs: [...working, ask({ preview: PNG, screen_text: ["row"], target: "the row", say: { question: AREA, allow: { code: "allow.takeOver", values: {} } } }), { type: "ui/pictureShown", id: "c1" }] })],
  ["question about a command", bar({ inputs: [...working, ask({ whole: true, say: { question: COMMAND, allow: { code: "allow.takeOver", values: {} } } })] })],
  ...told("step").map(([code, title]): [string, Screen] => [code, bar({ inputs: [...sent, { ...step(1), say: { title } } as OverlayInput], more: { view: "pill" } })]),
  ...[...told("done"), ...[...told("folder"), ...told("place")].map(([code, folder]): [string, Say] => [code, one("done.folderOpened", { folder })])]
    .map(([code, summary]): [string, Screen] => [code, bar({ inputs: [...working, { ...done, say: { summary } } as OverlayInput], more: { view: "panel" } })]),
  ...told("undo").map(([code, summary]): [string, Screen] => [code, bar({ inputs: [...working, { ...done, say: { summary } } as OverlayInput], more: { view: "panel" } })]),
  ["mascot prompt", (root, tag) => createMascotView(root, { invoke: async () => undefined }, () => () => {})(reduce(initialState({ uiLocale: tag }), open))],
];

// ---- Settings -----------------------------------------------------------------------------------

const readyVoice = (api: FakeSettingsApi): void => {
  api.settings.voiceSource = "openai";
  api.voiceSetup.source = "openai";
  api.voiceSetup.keys["openai"] = { state: "ready", variables: ["OPENAI_API_KEY"], demo: false };
  api.voiceSetup.missing = { missingBytes: 0, problem: null };
};
const PANE_IDS = ["models", "voice", "appearance", "shortcuts", "privacy", "notes", "history", "updates"];
interface Page {
  pane: string;
  set?: (api: FakeSettingsApi) => void;
  voice?: boolean;
  onDevice?: boolean;
  after?: (root: HTMLElement, api: FakeSettingsApi, view: SettingsView) => Promise<void> | void;
}
const page = ({ pane, set, voice = true, onDevice = false, after }: Page): Screen => async (root, tag) => {
  const api = new FakeSettingsApi();
  api.settings.uiLanguage = tag;
  set?.(api);
  const view = await createSettingsView(root, api, pane, voice, null, onDevice);
  for (let i = 0; i < 4; i++) await flush();
  await after?.(root, api, view);
  for (let i = 0; i < 4; i++) await flush();
  root.querySelectorAll("details").forEach((each) => (each.open = true));
  // A language added later is no change to a screen in this one.
  root.querySelectorAll("select[name=uiLanguage] option:not(:checked, [value=system])").forEach((other) => other.remove());
};
const unset = (api: FakeSettingsApi): void => void (api.brains = {
  "qwen-omni": { available: false, missing: ["DASHSCOPE_API_KEY"], capUsd: 3 }, "gemini-live": { available: false, missing: ["GEMINI_API_KEY"], capUsd: 3 },
});
const row = (name: string, status: LocalModelStatus["status"], text: Said): LocalModelStatus => ({ name, status, text, fix: null, tested: true });

type Named = (text: ReturnType<typeof textIn>) => string;
/** What a button is called in any language; as it is drawn, so also in the made-up one of hardcoded.test.ts. */
const calls = (named: Named[], button: Element): boolean =>
  LOCALES.some(([tag]) => named.some((name) => name(textIn(tag)) === button.textContent?.trim()));
const pressNamed = (...named: Named[]) => (root: HTMLElement): void => [...root.querySelectorAll("button")].find((each) => calls(named, each))?.click();
const checkOnline = (root: HTMLElement): void => {
  root.querySelectorAll<HTMLInputElement>("input[type=checkbox]").forEach((each) => (each.checked = true));
  pressNamed(CHECK)(root);
};
const CHECK: Named = (text) => text.settings.models.check;
const SAVE: Named[] = [(text) => text.settings.save];
const typeIn = (root: HTMLElement, selector: string, value: string): void => {
  const input = root.querySelector<HTMLInputElement>(selector);
  if (input !== null) input.value = value;
};
const saveQwen = (region: string) => (root: HTMLElement): void => {
  const form = root.querySelector<HTMLElement>("[data-part=task-model-qwen-omni] fieldset")!;
  typeIn(form, "input[type=password]", "k");
  form.querySelector("select")!.value = region;
  typeIn(form, "input[type=text]", "ws");
  pressNamed((text) => text.settings.modes.qwenSetup.save)(form);
};
const custom = (address: string | null, model: string) => (api: FakeSettingsApi): void =>
  void Object.assign(api.settings, { model: { provider: "custom", model }, customAddress: address });

const onPlan = (set: (plan: FakeSettingsApi["chatgpt"]) => void) => (api: FakeSettingsApi): void => {
  api.settings.model = { provider: "chatgpt", model: "gpt-6.1-terra" };
  api.keyFound = false;
  set(api.chatgpt);
};
const CONTINUE: Named = (text) => text.onboarding.chatgpt.continue;

const SETTINGS: [string, Screen][] = [
  ...PANE_IDS.flatMap((pane) => (["mac", "windows", "linux"] as const).map((os): [string, Screen] => [`${pane}, ${os}`, page({ pane, set: (api) => (api.os = os) })])),
  ["models, not set up", page({ pane: "models", set: (api) => { unset(api); api.keyFound = false; } })],
  ["models, streaming, private mode", page({ pane: "models", set: (api) => Object.assign(api.settings, { taskModel: "gemini-live", privateMode: true, privateApp: "Mail" }) })],
  ["models, streaming, Gemini voice", page({ pane: "models", set: (api) => Object.assign(api.settings, { taskModel: "gemini-live", voiceSource: "gemini" }) })],
  ["models, streaming, another voice", page({ pane: "models", set: (api) => Object.assign(api.settings, { taskModel: "gemini-live", voiceSource: "openai" }) })],
  ["models, picked", page({ pane: "models", after: (root) => root.querySelector<HTMLInputElement>("input[name=taskModel][value=gemini-live]")?.click() })],
  ["models, Gemini key not kept", page({ pane: "models", set: (api) => { unset(api); api.storeKey = async () => { throw new Error("E1"); }; }, after: (root) => {
    typeIn(root, "[data-part=task-model-key] input", "k");
    pressNamed((text) => text.settings.modes.saveKey)(root);
  } })],
  ["models, Qwen saved", page({ pane: "models", set: unset, after: saveQwen("cn-beijing") })],
  ["models, Qwen key not kept", page({ pane: "models", set: (api) => { unset(api); api.storeKey = async () => { throw new Error("E1"); }; }, after: saveQwen("cn-beijing") })],
  ["models, Qwen key alone not kept", page({ pane: "models", set: (api) => { unset(api); api.storeKey = async () => { throw new Error("E1"); }; }, after: saveQwen("env") })],
  ["models, Qwen in private mode meanwhile", page({ pane: "models", set: unset, after: (root, api) => { api.settings.privateMode = true; saveQwen("cn-beijing")(root); } })],
  ["models, LM Studio", page({ pane: "models", set: (api) => (api.settings.model = { provider: "lmstudio", model: "m1" }) })],
  ["models, address set", page({ pane: "models", set: (api) => { custom(null, "m1")(api); api.keyStatus = async () => ({ variable: "V1", found: false, source: null, addressFound: true }); } })],
  ["models, example offered", page({ pane: "models", set: (api) => (api.settings.model = { provider: "openrouter", model: "" }) })],
  ["models, private mode", page({ pane: "models", set: (api) => Object.assign(api.settings, { privateMode: true, privateApp: "Mail" }) })],
  ["models, streaming", page({ pane: "models", set: (api) => (api.settings.taskModel = "gemini-live") })],
  ["models, Qwen", page({ pane: "models", set: (api) => Object.assign(api.settings, { taskModel: "qwen-omni", qwenWorkspace: { region: "cn-beijing", id: "ws" } }) })],
  ["models, demo", page({ pane: "models", set: (api) => (api.settings.model = { provider: "demo", model: "demo" }) })],
  ["models, own server", page({ pane: "models", set: (api) => Object.assign(api.settings, { model: { provider: "ollama", model: "m1" } }) })],
  ["models, ChatGPT plan, signed out", page({ pane: "models", set: onPlan(() => {}) })],
  ["models, ChatGPT plan, keychain refused", page({ pane: "models", set: onPlan((plan) => (plan.status = refuses("core.chatgpt.keychainRefused"))) })],
  ["models, ChatGPT plan, in the browser", page({ pane: "models", set: onPlan((plan) => (plan.waits = true)), after: pressNamed(CONTINUE) })],
  ["models, ChatGPT plan, first sign-in", page({ pane: "models", set: onPlan(() => {}), after: pressNamed(CONTINUE) })],
  ["models, ChatGPT plan, saved", page({ pane: "models", set: onPlan((plan) => (plan.now = plan.signedIn)), after: pressNamed(...SAVE) })],
  ["models, ChatGPT plan, signed in, models unread", page({ pane: "models", set: onPlan((plan) => { plan.now = plan.signedIn; plan.offered = new Error("E1"); }) })],
  ["models, ChatGPT plan, streaming", page({ pane: "models", set: (api) => { onPlan((plan) => (plan.now = plan.signedIn))(api); api.settings.taskModel = "gemini-live"; } })],
  ["models, ChatGPT plan, not allowed", page({ pane: "models", set: onPlan((plan) => (plan.now = { ...plan.signedIn, plan: false })) })],
  ["models, ChatGPT plan, signing out", page({ pane: "models", set: onPlan((plan) => { plan.now = plan.signedIn; plan.answers = new Promise(() => {}); }), after: pressNamed((text) => text.onboarding.chatgpt.signOut) })],
  ["models, ChatGPT plan, sign-out not confirmed", page({ pane: "models", set: onPlan((plan) => { plan.now = plan.signedIn; plan.confirms = false; }), after: pressNamed((text) => text.onboarding.chatgpt.signOut) })],
  ["models, several kept", page({ pane: "models", set: (api) => {
    api.settings.savedModels = [api.settings.model, { provider: "openai", model: "m2" }, { provider: "custom", model: "m3", address: "https://a.test/v1" }, { provider: "custom", model: "m4" }];
  } })],
  ["models, still checking", page({ pane: "models", set: (api) => { api.localModelStatus = () => new Promise(() => {}); api.brainStatus = async () => ({ ...(api.brains as Record<BrainId, BrainStatus>) }); } })],
  ["models, checks fail", page({ pane: "models", set: (api) => { api.brains = new Error("E1"); api.localModel = new Error("E2"); } })],
  ["models, saved", page({ pane: "models", after: pressNamed(...SAVE) })],
  ["models, saved, not in use", page({ pane: "models", set: (api) => (api.settings.taskModel = "gemini-live"), after: pressNamed(...SAVE) })],
  ["models, no address", page({ pane: "models", set: custom(null, "m1"), after: pressNamed(...SAVE) })],
  ["models, bad address", page({ pane: "models", set: custom("nowhere", "m1"), after: pressNamed(...SAVE) })],
  ["models, no model", page({ pane: "models", set: custom("http://localhost:1/v1", ""), after: pressNamed(...SAVE) })],
  ["models, no key", page({ pane: "models", set: (api) => (api.keyFound = false), after: pressNamed(...SAVE) })],
  ["models, key not kept", page({ pane: "models", set: (api) => { api.keyFound = false; api.storeKey = async () => { throw new Error("E1"); }; }, after: (root) => { typeIn(root, "fieldset input[type=password]", "k"); pressNamed(...SAVE)(root); } })],
  ["models, keys unread", page({ pane: "models", set: (api) => (api.keyStatus = async () => { throw new Error("E1"); }), after: pressNamed(...SAVE) })],
  ["models, Gemini key left empty", page({ pane: "models", set: unset, after: pressNamed((text) => text.settings.modes.saveKey) })],
  ["models, busy", page({ pane: "models", set: (api) => (api.settings.taskModel = "qwen-omni"), after: (_, _api, view) => view.voiceBusy(true) })],
  ["models, Qwen voice", page({ pane: "models", set: (api) => (api.settings.voiceSource = "qwen") })],
  ["models, connection verified", page({ pane: "models", set: (api) => (api.setupRows = [row("model_reply", "ok", "fine")]), after: checkOnline })],
  ["models, connection failed", page({ pane: "models", set: (api) => (api.setupRows = [row("model_reply", "missing", "refused")]), after: checkOnline })],
  ["models, connection not tested", page({ pane: "models", set: (api) => (api.setupRows = [row("model_reply", "warn", "skipped")]), after: checkOnline })],
  ["voice, on this Mac only", page({ pane: "voice", onDevice: true })],
  ["voice, busy", page({ pane: "voice", after: (_, _api, view) => view.voiceBusy(true) })],
  ["models, setup checked", page({
    pane: "models",
    set: (api) => (api.setupRows = [row("model_reply", "missing", "HTTP 401"), row("realtime", "missing", "HTTP 404"), row("model_key", "missing", "402"), row("model_reply", "missing", "timed out"), row("a", "ok", "fine"), row("b", "warn", "hm")]),
    after: pressNamed(CHECK),
  })],
  ["models, every line of the setup check", page({ pane: "models", set: (api) => (api.setupRows = everyOne("core.setup", "core.microphone").map((said) => row("a", "warn", said))), after: pressNamed(CHECK) })],
  ["models, every other sentence of the core", page({
    pane: "models",
    set: (api) => (api.setupRows = everyOne("core.checks", "core.permissions", "core.apps", "core.open", "core.keys", "core.notes", "core.settings", "core.dictation", "core.voice", "core.update", "core.device", "core.chatgpt").concat([...told("setup"), ...told("local"), ...told("chatgpt")].map(([, say]) => ({ text: "R1", say }))).map((said) => row("a", "warn", said))),
    after: pressNamed(CHECK),
  })],
  ["models, a check with its fix", page({
    pane: "models",
    set: (api) => {
      const fix = asCore("core.setup.localModel.fix", { guide: "docs/local-model.md" });
      api.setupRows = [{ ...row("model", "missing", asCore("core.setup.model.problem", { model: "maker/m1", problem: "HTTP 404" })), fix: asCore("core.setup.model.fix") }];
      api.localModel = { ...row("local_model", "warn", asCore("core.setup.localModel.off", { reason: asCore("core.setup.localModel.noReason") })), fix };
    },
    after: pressNamed(CHECK),
  })],
  ["voice, cannot dictate", page({ pane: "voice", voice: false })],
  ...(["gemini", "openai", "openrouter", "qwen", "gpt-live", "asr-chat"] as const).flatMap((source): [string, Screen][] => [
    [`voice, ${source}`, page({ pane: "voice", set: (api) => { api.settings.voiceSource = source; api.voiceSetup.source = source; api.voiceSetup.keys["asr-chat"] = { state: "found", variables: [], demo: false }; api.voiceSetup.keys["gpt-live"] = { state: "found", variables: ["OPENAI_API_KEY"], demo: false }; } })],
    [`voice, ${source}, ready`, page({ pane: "voice", set: (api) => {
      Object.assign(api.settings, { voiceSource: source, voiceOn: true });
      api.voiceSetup.source = source;
      api.voiceSetup.keys[source] = { state: "ready", variables: ["V1"], demo: false };
      api.voiceSetup.missing = { missingBytes: 0, problem: null };
    } })],
    [`voice, ${source}, missing`, page({ pane: "voice", set: (api) => {
      api.settings.voiceSource = source;
      api.voiceSetup.source = source;
      api.voiceSetup.keys[source] = { state: "missing", variables: ["V1"], demo: false };
    } })],
  ]),
  ["voice, picked but not set up", page({ pane: "voice", after: (root) => {
    const list = root.querySelector<HTMLSelectElement>("select[name=voiceSource]")!;
    list.value = "openai";
    list.dispatchEvent(new Event("change"));
  } })],
  ["voice, not kept", page({ pane: "voice", set: (api) => { readyVoice(api); api.voiceKeeper.on = async () => { throw new Error("E1"); }; }, after: (root) => root.querySelector<HTMLInputElement>("input[name=voiceOn]")?.click() })],
  ["voice, being tested", page({ pane: "voice", set: readyVoice, after: pressNamed((text) => text.settings.voice.test) })],
  ["voice, tested", page({ pane: "voice", set: readyVoice, after: async (root, api) => { pressNamed((text) => text.settings.voice.test)(root); await flush(); api.voiceSetup.endCheck(); } })],
  ...([["cn-beijing", ""], ["", "k"]] as const).map(([region, key]): [string, Screen] => [
    `voice, Qwen without ${region === "" ? "a region" : "a key"}`, page({ pane: "voice", set: (api) => {
      api.settings.voiceSource = "qwen";
      api.voiceSetup.source = "qwen";
      api.voiceSetup.keys["qwen"] = { state: "missing", variables: ["DASHSCOPE_API_KEY"], demo: false };
    }, after: (root) => {
      const item = root.querySelector<HTMLElement>("[data-part=voice-key]")!;
      typeIn(item, "input[type=password]", key);
      item.querySelector("select")!.value = region;
      pressNamed((text) => text.voiceSetup.save)(item);
    } }),
  ]),
  ["voice, set up a chat server", page({ pane: "voice", set: (api) => { api.voiceSetup.source = "asr-chat"; api.voiceSetup.keys["asr-chat"] = { state: "missing", variables: [], demo: false }; } })],
  ["voice, edit a saved chat server", page({ pane: "voice", set: (api) => {
    api.voiceSetup.source = "asr-chat";
    api.voiceSetup.keys["asr-chat"] = { state: "ready", variables: [], demo: false };
    api.voiceSetup.chat = { address: "https://your-server/v1", model: "qwen3.5:9b" };
  }, after: pressNamed((text) => text.voiceSetup.chat.edit) })],
  ["voice, own server found", page({ pane: "voice", set: (api) => { api.voiceSetup.source = "asr-chat"; api.voiceSetup.key = async () => ({ state: "found", variables: [], demo: false }); } })],
  ["voice, demo model", page({ pane: "voice", set: (api) => { api.settings.voiceSource = "openai"; api.voiceSetup.source = "openai"; api.voiceSetup.keys["openai"] = { state: "missing", variables: [], demo: true }; } })],
  ["voice, still checking", page({ pane: "voice", set: (api) => { api.settings.voiceSource = "openai"; api.voiceSetup.source = "openai"; api.voiceSetup.key = () => new Promise(() => {}); } })],
  ["voice, unknown", page({ pane: "voice", set: (api) => { api.settings.voiceSource = "openai"; api.voiceSetup.source = "openai"; api.voiceSetup.broken = true; } })],
  ["voice, private mode", page({ pane: "voice", set: (api) => Object.assign(api.settings, { privateMode: true, voiceSource: "openai" }) })],
  ["voice, downloading", page({ pane: "voice", set: (api) => { api.settings.voiceSource = "openai"; api.voiceSetup.source = "openai"; }, after: (_, api) => api.voiceSetup.progress(1, 4) })],
  ["appearance, no voice", page({ pane: "appearance", voice: false })],
  ["appearance, login item unread", page({ pane: "appearance", set: (api) => (api.loginItem = new Error("E1")) })],
  ["privacy, private mode", page({ pane: "privacy", set: (api) => Object.assign(api.settings, { privateMode: true, privateApp: "Gone" }) })],
  ["privacy, no apps", page({ pane: "privacy", set: (api) => { api.settings.privateMode = true; api.appsError = new Error("E1"); } })],
  ["shortcuts, one changed", page({ pane: "shortcuts", set: (api) => (api.settings.shortcuts = { pause: "Cmd+J" }) })],
  ["shortcuts, a key taken", page({ pane: "shortcuts", set: (api) => (api.bindings = async () => ({ ...defaultBindings("mac"), pause: "" })) })],
  ["shortcuts, open key lost", page({ pane: "shortcuts", set: (api) => (api.trouble = { open: { keys: "K8", instead: "K9" }, stop: false }) })],
  ["shortcuts, recording", page({ pane: "shortcuts", after: (root) => recorder(root, "pause").click() })],
  ["shortcuts, key in use", page({ pane: "shortcuts", after: (root) => record(root, "pause", { key: "d", code: "KeyD", metaKey: true }) })],
  ...(["mac", "windows"] as const).map((os): [string, Screen] => [
    `shortcuts, bare key, ${os}`, page({ pane: "shortcuts", set: (api) => (api.os = os), after: (root) => record(root, "toggle", { key: "F9", code: "F9" }) }),
  ]),
  ...([true, false] as const).map((on): [string, Screen] => [
    `appearance, login item stays ${on ? "on" : "off"}`, page({ pane: "appearance", set: (api) => { api.loginItem = on; api.loginItemKeeps = true; }, after: (root) => root.querySelector<HTMLElement>("[data-part=start-at-login] input")?.click() }),
  ]),
  ["a change refused on a page that is gone", page({ pane: "appearance", after: async (root, api, view) => {
    api.rejectWith = "E1";
    const refused = root.querySelector<HTMLInputElement>("input[type=checkbox]")!;
    await view.show("history");
    refused.click();
  } })],
  ["notes, some", page({ pane: "notes", set: (api) => (api.notes = { neverSend: false, apps: [{ app: "Mail", notes: ["n1"] }] }) })],
  ["notes, one refused", page({ pane: "notes", set: (api) => (api.addAppNote = refuses("core.notes.full")), after: pressNamed((text) => text.settings.notes.add) })],
  ["notes, unread", page({ pane: "notes", set: (api) => (api.unreadableNotes = "E1") })],
  ["history, some", page({ pane: "history", set: (api) => (api.entries = HISTORY), after: (root) => root.querySelectorAll(".when").forEach((when) => (when.textContent = "a time")) })], // in the computer's own time zone
  ["updates, just updated", page({ pane: "updated" })],
  ["updates, just updated, no key", page({ pane: "updated", set: (api) => (api.trouble = { open: { keys: "Alt+Space", instead: null }, stop: false }) })],
  ["updates, found", page({ pane: "updates", set: (api) => (api.update = { ...api.update, available: { version: "9.9.9", url: "u" } }) })],
  ["updates, found, can install", page({ pane: "updates", set: (api) => (api.update = { ...api.update, canInstall: true, available: { version: "9.9.9", url: "u" } }) })],
  ["updates, not yet", page({ pane: "updates", set: (api) => (api.update = { ...api.update, lastCheck: "notYet" }) })],
  ["updates, checking", page({ pane: "updates", set: (api) => (api.checkForUpdate = () => new Promise(() => {})), after: pressNamed((text) => text.settings.updates.checkNow) })],
  ["updates, GitHub not reached", page({ pane: "updates", set: (api) => (api.update = { ...api.update, lastCheck: { failed: asCore("core.update.unreachable", { detail: "timed out" }) } }) })],
  ["updates, downloaded, others open", page({ pane: "updates", set: (api) => (api.update = { ...api.update, canInstall: true, available: { version: "9.9.9", url: "u" }, install: { state: "ready", why: asCore("core.update.othersOpen") } }) })],
  ["updates, check failed", page({ pane: "updates", set: (api) => (api.update = { ...api.update, lastCheck: { failed: "E1" } }) })],
  ...([{ state: "downloading", percent: 40 }, { state: "downloading", percent: null }, { state: "ready", why: "W1" }, { state: "installing" }, { state: "failed", why: "W2" }] as const).map((install): [string, Screen] => [
    `updates, ${install.state}${"percent" in install && install.percent === null ? ", just begun" : ""}`, page({ pane: "updates", set: (api) => (api.update = { ...api.update, canInstall: true, available: { version: "9.9.9", url: "u" }, install }) }),
  ]),
  ["a change refused by the core", page({ pane: "privacy", set: (api) => (api.save = refuses("core.settings.anotherVoice")), after: (root) => root.querySelector<HTMLInputElement>("input[type=checkbox]")?.click() })],
  ["a change refused", page({ pane: "appearance", after: (root, api) => { api.rejectWith = "E1"; root.querySelector<HTMLInputElement>("input[type=checkbox]")?.click(); } })],
];

// ---- setup --------------------------------------------------------------------------------------

const recorder = (root: HTMLElement, action: string): HTMLElement => root.querySelector<HTMLElement>(`[data-action="${action}"]`)!;
const record = (root: HTMLElement, action: string, keys: KeyboardEventInit): void => {
  recorder(root, action).click();
  recorder(root, action).dispatchEvent(new KeyboardEvent("keydown", { ...keys, bubbles: true }));
};

/** Runs what waits when told, so a page can be drawn as it is after a while. */
class Waits {
  private readonly late: (() => void)[] = [];
  private repeated: () => void = () => {};
  every = (_ms: number, run: () => void): (() => void) => {
    this.repeated = run;
    return () => {};
  };
  tick(): void {
    this.repeated();
  }
  after = (_ms: number, run: () => void): void => void this.late.push(run);
  pass(): void {
    for (const run of this.late.splice(0)) run();
  }
}
const wizard = (set: (api: FakeWelcomeApi) => void, act: (root: HTMLElement, waits: Waits) => Promise<void> = async () => {}): Screen => async (root, tag) => {
  const api = new FakeWelcomeApi();
  const waits = new Waits();
  api.uiLanguage = tag as typeof api.uiLanguage;
  set(api);
  await createWelcomeView(root, api, waits);
  await flush();
  await act(root, waits);
  for (let i = 0; i < 3; i++) await flush();
};
/** Presses these one after the other. By their place, so that it works in every language. */
const go = (...selectors: string[]) => async (root: HTMLElement): Promise<void> => {
  for (const selector of selectors) {
    root.querySelector<HTMLElement>(selector)?.click();
    for (let i = 0; i < 4; i++) await flush();
  }
};
const NOT_NOW = ".actions button:not(.primary):not([hidden])";
const GO_ON = ".actions button.primary:not([hidden])";
const CONNECT = "form button[type=submit]";
const [CLOUD, OWN, DEMO] = [1, 2, 3].map((at) => `.start-card:nth-of-type(${at})`) as [string, string, string];
const offered = (id: string): string => `input[name=provider][value=${id}]`;

const granted = (api: FakeWelcomeApi): void => void (api.granted = { accessibility: true, screen: true });
const windows = (api: FakeWelcomeApi): void => { granted(api); api.platform = () => "windows"; };
const kept = (api: FakeWelcomeApi): void => { granted(api); api.keyFound = true; };
const talks = (source: VoiceSource) => (api: FakeWelcomeApi): void => {
  kept(api);
  api.voice = new FakeVoiceSetup();
  api.voice.source = source;
};
/** Connects a model on this computer, which needs no key; the check then answers like this. */
const answers = (status: LocalModelStatus["status"], set: (api: FakeWelcomeApi) => void = () => {}) => (api: FakeWelcomeApi): void => {
  windows(api);
  api.checkSetup = async () => [row("model_reply", status, "R1")];
  set(api);
};
const keyRefused = (...first: LocalModelStatus[]) => (api: FakeWelcomeApi): void => {
  windows(api);
  api.checkSetup = async () => [...first, row("model_reply", "missing", asCore("core.setup.model.problem", { model: "m1", problem: { text: "R1", say: { code: "failed.keyRefused", values: {} } } }))];
};
const connectsWithKey = async (root: HTMLElement): Promise<void> => {
  await go(CLOUD)(root);
  typeIn(root, "fieldset input[type=password]", "k");
  await go(CONNECT)(root);
};
const connects = (...then: string[]) => async (root: HTMLElement): Promise<void> => {
  await go(OWN, offered("ollama"))(root);
  typeIn(root, "[data-part=model-choice] + label input", "m1");
  await go(CONNECT, ...then)(root);
};
let grantLater: FakeWelcomeApi;

const WIZARD: [string, Screen][] = [
  ["permissions", wizard((api) => (api.keyFound = true))],
  ["permissions, one granted", wizard((api) => { api.keyFound = true; grantLater = api; }, async (_, waits) => { grantLater.granted.accessibility = true; waits.tick(); })],
  ["permissions, both granted", wizard((api) => { api.keyFound = true; grantLater = api; }, async (_, waits) => { granted(grantLater); waits.tick(); })],
  ["permissions, still waiting", wizard((api) => (api.keyFound = true), async (_, waits) => waits.pass())],
  ["permissions, reset", wizard((api) => (api.keyFound = true), async (root, waits) => { waits.pass(); await go(".stale button")(root); })],
  ["permissions, not set up", wizard((api) => (api.permissions = refuses("core.permissions.notSetUp")))],
  ["permissions unread", wizard((api) => (api.failCheck = true))],
  ["what runs the tasks", wizard(granted)],
  ["Demo refused", wizard((api) => { granted(api); api.failSave = true; }, go(DEMO))],
  ["a cloud model, mac", wizard(granted, go(CLOUD))],
  ["a cloud model, windows, a key found", wizard((api) => { windows(api); api.inEnvironment.add("OPENAI_API_KEY"); }, go(CLOUD))],
  ["a cloud model, its key in the environment", wizard((api) => { windows(api); api.inEnvironment.add("OPENROUTER_API_KEY"); }, go(CLOUD))],
  ["a cloud model, looking again", wizard((api) => { windows(api); api.recheckKeys = () => new Promise(() => {}); }, go(CLOUD, ".provider-list > p .inline-link"))],
  ["a cloud model, no key given", wizard(windows, go(CLOUD, CONNECT))],
  ["a ChatGPT plan", wizard(windows, go(CLOUD, offered("chatgpt")))],
  ["a ChatGPT plan, keychain refused", wizard((api) => { windows(api); api.chatgpt.signIn = refuses("core.chatgpt.keychain"); }, go(CLOUD, offered("chatgpt"), "[data-part=chatgpt] .btn"))],
  ["a ChatGPT plan, signed in", wizard((api) => { windows(api); api.chatgpt.now = api.chatgpt.signedIn; }, go(CLOUD, offered("chatgpt")))],
  ["another provider", wizard(windows, go(CLOUD, offered("custom")))],
  ["your own model", wizard(windows, go(OWN))],
  ["your own server", wizard(windows, go(OWN, offered("custom")))],
  ["your own server, its key kept", wizard((api) => { windows(api); api.keyFound = true; }, go(OWN, offered("custom")))],
  ["LM Studio", wizard(windows, go(OWN, offered("lmstudio")))],
  ["testing the connection", wizard(answers("ok", (api) => (api.checkSetup = () => new Promise(() => {}))), connects())],
  ["connected", wizard(answers("ok"), connects())],
  ["not connected", wizard(answers("missing"), connects())],
  ["not connected, no such model", wizard(answers("missing", (api) => (api.checkSetup = async () => [row("model_reply", "missing", "404")])), connects())],
  ["not connected, key refused", wizard(keyRefused(), connectsWithKey)],
  ["not connected, key refused and a Linux package missing", wizard(keyRefused({ ...row("linux_packages", "missing", { text: fill(messages.setup.mayNotPause, { names: "E1" }), say: { code: "setup.mayNotPause", values: { names: "E1" } } }), fix: asCore("core.setup.packages.fix", { guide: "docs/linux.md" }) }), connectsWithKey)],
  ["not tested", wizard(answers("warn"), connects())],
  ["the test failed", wizard(answers("ok", (api) => (api.checkSetup = async () => { throw new Error("E1"); })), connects())],
  ["connected, another model runs", wizard(answers("ok", (api) => (api.taskModel = "gemini-live")), connects())],
  ["ready, mac", wizard(talks("dictation"))],
  ["ready, mac, cloud voice", wizard(talks("gemini"))],
  ["ready, mac, no voice", wizard((api) => { kept(api); api.dictation = false; })],
  ["ready, windows", wizard((api) => { talks("dictation")(api); api.platform = () => "windows"; }, go(NOT_NOW))],
  ["ready, linux, asks before each", wizard((api) => { kept(api); api.confirmAll = true; api.platform = () => "linux"; api.dictation = false; }, go(NOT_NOW))],
  ["ready, safe mode", wizard((api) => { kept(api); api.confirmRisky = true; })],
  ["ready, does not pause", wizard((api) => { kept(api); api.pauseOnInput = false; })],
  ["ready, connected", wizard(answers("ok"), connects(GO_ON))],
  ["ready, not connected", wizard(answers("missing"), connects(NOT_NOW))],
  ["ready, nothing set up", wizard(() => {}, go(NOT_NOW, NOT_NOW))],
  ["ready, linux, nothing set up", wizard((api) => { windows(api); api.platform = () => "linux"; }, go(NOT_NOW))],
  ["ready, Demo", wizard(granted, go(DEMO))],
];

// ---- what rings ---------------------------------------------------------------------------------

const alarm = (ringing: Ringing, silent = false): Screen => async (root, tag) => {
  const tone = { finishRepeats: () => {}, repeating: () => false, play: () => { if (silent) throw new Error("audio"); }, stop: () => {} };
  createAlarmView(root, { answer: () => Promise.reject("E1"), tone, locale: () => tag, now: () => new Date(NOW) })(ringing);
  if (!silent) root.querySelector("button")?.click();
  await flush();
};
const dueNow = { due: NOW / 1000, text: "", late: false };
const ALARM: [string, Screen][] = [
  ["a timer, an alarm and a reminder ring", alarm({ revision: 1, rings: [{ ...dueNow, id: "a", kind: "timer" }, { ...dueNow, id: "b", kind: "alarm", late: true }, { ...dueNow, id: "c", kind: "reminder" }], unread: null })],
  ["the speaker is unavailable", alarm({ revision: 1, rings: [{ ...dueNow, id: "a", kind: "timer" }], unread: null }, true)],
  ["the alarm window cannot fetch its rows", (root, tag) => alarmRetry(root, tag, () => {})],
  ["the timers cannot be read", alarm({ revision: 1, rings: [], unread: "D1" })],
];

export const SCREENS: Record<string, [string, Screen][]> = { bar: BAR, settings: SETTINGS, setup: WIZARD, alarm: ALARM };
