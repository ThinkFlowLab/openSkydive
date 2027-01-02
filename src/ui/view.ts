import { starPrompt } from "./starPrompt";
import { Aim } from "./aim";
import { el, setAttr, setShown, setText } from "./dom";
import { HistoryDrawer, type ReadHistory } from "./historyDrawer";
import { FirstUse } from "./firstUse";
import { icon, type IconName } from "./icons";
import { alertText, elapsed, heardWords, inSentenceCase, shownRequest } from "../core/format";
import {
  asksInPanel,
  awaitsInvite,
  blocksDictation,
  canAllow,
  canRunForReal,
  sayOf,
  replaceableVoiceRequest,
  drawnInFull,
  followedUp,
  partsToSee,
  type AskPart,
  guideComplete,
  handsPause,
  guideFinished,
  showsSetupGaps,
  isDemoActive,
  isRunning,
  offered,
  resumable,
  PICK_APP,
  PICTURE_MAX_SIDE,
  endingOf,
  takesDictation,
  talksThrough,
  voiceActive,
  takesRequest,
  takesSteering,
  taskMode,
  voiceLink,
  type LiveVoice,
  type VoiceLink,
  type Ending,
  type OverlayState,
  type Phase,
} from "../core/overlayState";
import type { Intent } from "../core/intent";
import { isPreviewDataUrl, type OverlayMode, type VoiceProvider, type VoiceState } from "../core/protocol";
import { micIntent } from "../core/shortcutRouter";
import { openKeyLost } from "../core/keyTrouble";
import { forInputMethod, NO_KEY_LABELS, type KeyLabels, type Platform } from "../core/shortcuts";
import { counted, fill, listed, textIn, type OnboardingText, type UiLocale, type UiText } from "../i18n";
import { MODES, modeText } from "./modes";
import { wordsOf } from "../core/bridgeWords";
import { bridgeTextOf, messageWords, ownWords, questionOf, saidWords, titleOf } from "./ownWords";
import { picturesSeen, TalkLine } from "./talkLine";
import { CLOUD_SOURCES, makerOf, speechGoes, voiceName, type CloudSource } from "./voiceChecklist";
import type { VoiceInfo } from "./voice";
import { ConfirmLevelControl, type SaveConfirmation, type SheetOpenChange } from "./confirmLevel";

export type { Intent };

export type Emit = (intent: Intent) => void;
export type Show = (state: OverlayState) => void;

/**
 * How the view tells what is within the panel's visible scroll area: where an element's top and bottom edges are,
 * in one set of coordinates for every element, and a way to look again once the page is laid out. A page that
 * cannot be seen at all (`hidden`: its window minimised, covered or on another Space) sees nothing, wherever its
 * parts are laid out; `onShown` says when it can be seen again.
 */
export interface Seeing {
  edges(node: Element): { top: number; bottom: number };
  later(run: () => void): void;
  hidden?(): boolean;
  onShown?(run: () => void): void;
  /** Says when the page stops being visible. */
  onHidden?(run: () => void): void;
  /** Milliseconds on a clock that only goes forward. */
  now(): number;
  /** Runs `run` once, `ms` from now. */
  after(ms: number, run: () => void): void;
}

const pageHidden = (): boolean => typeof document !== "undefined" && document.hidden;

/** Calls `run` once, the next time the page can be seen. */
function onceShown(run: () => void): void {
  const shown = (): void => {
    if (pageHidden()) return;
    document.removeEventListener("visibilitychange", shown);
    run();
  };
  document.addEventListener("visibilitychange", shown);
}

/** Runs `run` on the next frame, or on a timer if no frame comes first; once. */
function nextFrame(run: () => void): void {
  if (typeof requestAnimationFrame !== "function") {
    queueMicrotask(run);
    return;
  }
  // WebKit runs no animation frames in a page that is not on screen (seen in WKWebView offscreen,
  // qa/overlay-webkit), so a timer looks again too: whichever comes first, once.
  let done = false;
  const once = (): void => {
    if (done) return;
    done = true;
    run();
  };
  requestAnimationFrame(once);
  setTimeout(once, LOOK_AGAIN_MS);
}

export const PAGE_SEEING: Seeing = {
  edges: (node) => {
    const { top, bottom } = node.getBoundingClientRect();
    return { top, bottom };
  },
  // A hidden page waits until it can be seen: the timer must not count a covered window's parts as looked at.
  later: (run) => (pageHidden() ? onceShown(() => nextFrame(run)) : nextFrame(run)),
  hidden: pageHidden,
  onShown: (run) => {
    if (typeof document === "undefined") return;
    document.addEventListener("visibilitychange", () => {
      if (!pageHidden()) run();
    });
  },
  onHidden: (run) => {
    if (typeof document === "undefined") return;
    document.addEventListener("visibilitychange", () => {
      if (pageHidden()) run();
    });
  },
  now: () => (typeof performance !== "undefined" ? performance.now() : Date.now()),
  after: (ms, run) => void setTimeout(run, ms),
};

/** How long an edge of a question's part must stay in view, without a break, before it counts as seen. */
export const SEEN_AFTER_MS = 500;

/** How long the panel waits for a frame before looking again without one. */
export const LOOK_AGAIN_MS = 100;

type Tone = "blue" | "amber" | "green" | "red" | "grey";

interface ButtonSpec {
  label: string;
  intent: Intent;
  primary?: boolean;
  /** Drawn as a small round button with this icon; the label becomes its accessible name. */
  icon?: IconName;
  /** The shortcut drawn on the button as a key cap. */
  key?: keyof KeyLabels;
  /** The question it answers: the same words under another question are another button. */
  answers?: string;
  /** Its tooltip: what it is called and does. */
  tooltip?: string;
  /** Greyed out: it keeps its place and does nothing. */
  off?: boolean;
  /** A microphone, and whether it is on. */
  listens?: boolean;
  /** It takes a pointer's click however short it has been there (`Aim`). */
  atOnce?: true;
}

type ButtonName = keyof UiText["bar"]["buttons"];

/** The buttons the bar has of its own, but for their words. The words on a question's buttons are the agent's. */
const BUTTONS: Record<ButtonName, Omit<ButtonSpec, "label" | "tooltip">> = {
  expand: { intent: { type: "open" }, icon: "expand", key: "toggle" },
  review: { intent: { type: "open" }, primary: true },
  pause: { intent: { type: "pause" }, icon: "pause", key: "pause" },
  /** Pause while the task is paused already, often by the hand on its way to press it: Resume never takes its place. */
  paused: { intent: { type: "pause" }, icon: "pause", key: "pause", off: true },
  stop: { intent: { type: "stop" }, icon: "stop", key: "stop", atOnce: true },
  resume: { intent: { type: "resume" }, icon: "resume", primary: true, key: "pause" },
  dismiss: { intent: { type: "dismiss" }, icon: "dismiss" },
  retry: { intent: { type: "retry" }, icon: "retry", key: "rerun" },
  runForReal: { intent: { type: "runForReal" }, primary: true },
};

const barText = ({ uiLocale }: OverlayState): UiText["bar"] => textIn(uiLocale).bar;
const tooltipOf = (state: OverlayState, name: string, help: string): string => fill(barText(state).tooltip, { name, help });
function own(state: OverlayState, name: ButtonName): ButtonSpec {
  const { label, help } = barText(state).buttons[name];
  return { label, tooltip: tooltipOf(state, label, help), ...BUTTONS[name] };
}

interface FailureRecovery {
  button: ButtonSpec;
  hint: string;
}

/** Those of a ChatGPT plan that a person can change something about in Settings → Models. None is about a key. */
const PLAN_FAILURES: ReadonlySet<string> = new Set([
  "chatgpt.limit", "chatgpt.notAccepted", "chatgpt.notAllowed", "chatgpt.notEligible", "chatgpt.planOff", "chatgpt.signInAgain", "chatgpt.unsupported",
  "core.chatgpt.damaged", "core.chatgpt.keychain", "core.chatgpt.keychainRefused", "core.chatgpt.planOff", "core.chatgpt.signedOut",
]);

/** The bridge's failures (messages.json) that a change in Settings → Models can mend. */
const MODEL_FAILURES: ReadonlySet<string> = new Set([...PLAN_FAILURES, ...[
  "busy", "contextFull", "gatewayUnsure", "gaveUp", "keyRefused", "keyRefusedMac", "localNoModel", "localNotRunning", "localOnly",
  "localRefused", "localRefusedSaid", "localStopped", "localStoppedSaid", "modelRefused", "noAddress", "noCredits", "noCreditsAt",
  "noGeminiKey", "notAvailable", "notAvailableSaid", "notOffered", "notOfferedSaid", "privateMode", "reasoningRefused", "setKey",
  "thinkingRefused", "tooLarge", "unknownProvider",
].map((key) => `failed.${key}`)]);

/** The code of the bridge's failure; "" for anyone else's words, and for a code this page does not know. */
const failureCode = (state: OverlayState): string => (bridgeTextOf(state, "message") === null ? "" : sayOf(state, "message")!.code);

const modelsHint = (state: OverlayState, t: OnboardingText): string => (PLAN_FAILURES.has(failureCode(state)) ? "" : t.recoveryModelsHint);

/** The words that say what failed, where no code does. */
const failureWords = (state: OverlayState): string => (failureCode(state) === "" ? `${state.message} ${state.detail}` : "");

/**
 * Maps a task failure to the most direct recovery destination and neutral hint: by the bridge's code, and for a provider's
 * own words considering both error keywords and
 * whether the failure happened before any desktop step ran (e.g., raw Gemini 404 before step 1), without assuming
 * every 404 is a wrong model name.
 */
function recoveryForFailure(state: OverlayState, t: OnboardingText): FailureRecovery | null {
  if (state.phase !== "failed") return null;
  if (state.message === PICK_APP) {
    return { button: { label: t.openPrivacy, intent: { type: "openPane", pane: "privacy" } }, hint: "" }; // the failure's own detail says it
  }
  const text = failureWords(state);
  if (/\b(accessibility|screen recording|screen capture|not trusted|tcc)\b|辅助功能|录屏/i.test(text)) {
    return { button: { label: t.openPermissions, intent: { type: "openWelcome" } }, hint: t.recoveryPermissionsHint };
  }
  if (/\b(microphone|mic|audio device|speech recognition|cloud voice|live voice)\b|麦克风|语音/i.test(text)) {
    return { button: { label: t.openVoice, intent: { type: "openPane", pane: "voice" } }, hint: t.recoveryVoiceHint };
  }
  const modelLike =
    /\b([a-z0-9_]*api[_ ]?key|keychain|provider|model|api version|endpoint|base_url|settings|unauthorized|authentication|invalid_api_key|connection refused|econnrefused|ollama|lm studio)\b|models\/|密钥|模型设置/i.test(
      text,
    );
  const preStepHttp =
    state.steps.length === 0 &&
    /(?:\b(?:http|error\s+code|status(?:\s+code)?)\s*[:=]?\s*(?:401|403|404)\b|\b(?:401|403|404)\s+(?:unauthorized|forbidden|not\s+found)\b|['"]code['"]\s*:\s*(?:401|403|404)\b)/i.test(
      text,
    );
  if (MODEL_FAILURES.has(failureCode(state)) || modelLike || preStepHttp) {
    return { button: { label: t.openModels, intent: { type: "openPane", pane: "models" } }, hint: modelsHint(state, t) };
  }
  return null;
}

const TONES: Record<Phase | Ending, Tone> = {
  idle: "blue",
  prompt: "blue",
  thinking: "blue",
  working: "blue",
  guiding: "amber",
  paused: "amber",
  confirm: "amber",
  done: "green",
  answered: "grey",
  failed: "red",
  stopped: "grey",
};

/** What an icon or a mode is called, and its key: hover shows it, since neither is printed on the bar. */
const setChip = (button: HTMLElement, name: string, key: string): void =>
  setAttr(button, "data-chip", key === "" ? name : `${name} · ${key}`);

/** Names an icon button for a screen reader, and says on hover what it does. */
function setHelp(button: HTMLElement, { label, help }: { label: string; help: string }, tooltip: string): void {
  setAttr(button, "aria-label", label);
  setAttr(button, "title", fill(tooltip, { name: label, help }));
}

const hintOf = (spec: ButtonSpec, labels: KeyLabels): string => (spec.key === undefined ? "" : labels[spec.key]);

/** What the stylesheet and `Aim` go by. */
function markButton(button: HTMLButtonElement, spec: ButtonSpec): void {
  const { type } = spec.intent;
  if (spec.listens !== undefined) {
    button.classList.add("mic");
    button.title = spec.label;
    setAttr(button, "aria-pressed", String(spec.listens));
  }
  setAttr(button, "data-at-once", spec.atOnce === true ? "true" : null);
  button.dataset["intent"] = type;
  setAttr(button, "data-pauses", type === "pause" && !button.disabled ? "true" : null);
  button.classList.toggle("fold", spec.icon === "expand");
}

function buttonFor(spec: ButtonSpec, emit: Emit, hint: string): HTMLButtonElement {
  const attrs: Record<string, string> = { type: "button", class: spec.primary === true ? "btn primary" : "btn" };
  if (spec.icon !== undefined) attrs["aria-label"] = spec.label;
  // The label of an answer can be a whole sentence: the button cuts it, and shows all of it on hover.
  if (spec.answers !== undefined) attrs["title"] = spec.label;
  else if (spec.tooltip !== undefined) attrs["title"] = spec.tooltip;
  const button = el("button", attrs, [spec.icon === undefined ? el("span", { class: "btn-label" }, [spec.label]) : icon(spec.icon)]);
  if (spec.icon !== undefined) button.classList.add("icon");
  if (spec.icon !== undefined) setChip(button, spec.label, hint);
  button.disabled = spec.off === true;
  markButton(button, spec);
  button.addEventListener("click", () => emit(spec.intent));
  return button;
}

const STARTS_TASK: readonly Intent["type"][] = ["submit", "replacePaused", "retry", "runForReal"];

/**
 * Whether the press lets the agent do what it could not before: it starts or replaces a task, or allows a step. Such a
 * button takes no pointer's click until it could have been aimed at (`Aim`). Resume goes on with what was allowed.
 */
const letsAgentAct = (intent: Intent): boolean =>
  STARTS_TASK.includes(intent.type) || (intent.type === "answer" && intent.allow) || (intent.type === "answerNumber" && intent.yes);

/** A button that has its place in the panel for good: only the panel coming in the pill's place brings it under the pointer. */
class FixedButton {
  constructor(
    private readonly node: HTMLButtonElement,
    private readonly aim: Aim,
    emit: Emit,
    intent: () => Intent | null,
  ) {
    node.addEventListener("click", () => {
      const now = intent();
      if (now === null) return;
      if (aim.meantFor(-Infinity, letsAgentAct(now))) emit(now);
      else aim.missed(node);
    });
  }

  /** Greys it while it takes no click yet. */
  settle(): void {
    this.aim.settle(this.node, () => -Infinity);
  }
}

/** A button in the page: `spot` is what decides where in its row it is, and `since` when it came there. */
interface PlacedButton {
  key: string;
  node: HTMLButtonElement;
  spot: string;
  since: number;
  waits: boolean;
}

/**
 * A row of buttons. A button that stays keeps its element, so a press on it is not lost when others come or go, and
 * one that lets the agent act takes no pointer's click until it could have been aimed at where it is (`Aim`).
 */
class ButtonRow {
  readonly node = el("span", { class: "actions" });
  private placed: PlacedButton[] = [];
  /** Where the row's fixed end was last seen, from the corner of the pill or panel. */
  private at = { x: 0, y: 0 };

  /** `fixed`: the end of the row that stays where it is as buttons come and go. */
  constructor(
    private readonly emit: Emit,
    private readonly aim: Aim,
    private readonly fixed: "left" | "right",
  ) {}

  update(specs: ButtonSpec[], labels: KeyLabels): void {
    const before = this.placed;
    const keys = specs.map((spec) => JSON.stringify(spec));
    // On the button it has: the click that gives the bar the keyboard, and so the keys their names, must not lose its button.
    specs.forEach((spec, i) => {
      const kept = before.find((button) => button.key === keys[i]);
      if (kept !== undefined && spec.icon !== undefined) setChip(kept.node, spec.label, hintOf(spec, labels));
    });
    if (keys.join() === before.map(({ key }) => key).join()) return this.settle(); // it may have come back with its pill or panel
    const spots = this.spots(specs);
    const since = spots.map((spot) => before.find((button) => button.spot === spot)?.since ?? this.aim.now());
    this.placed = specs.map((spec, i) => {
      const key = keys[i] as string;
      const now = { spot: spots[i] as string, since: since[i] as number };
      const kept = before.find((button) => button.key === key);
      return kept === undefined ? this.draw(spec, key, hintOf(spec, labels), now) : Object.assign(kept, now);
    });
    this.place(before);
    this.settle();
  }

  /** Looks where the row is now, once the page around it is drawn: if it moved, its buttons came there just now. */
  look(): void {
    const from = (this.node.closest(".glass") as HTMLElement).getBoundingClientRect();
    const { left, right, top } = this.node.getBoundingClientRect();
    const at = { x: (this.fixed === "right" ? right : left) - from.left, y: top - from.top };
    // Less than two pixels is rounding, as while the bar's opening animation runs.
    if (Math.hypot(at.x - this.at.x, at.y - this.at.y) < 2) return;
    this.at = at;
    for (const button of this.placed) button.since = this.aim.now();
    this.settle();
  }

  /** Greys the buttons that take no click yet. */
  private settle(): void {
    for (const button of this.placed) if (button.waits) this.aim.settle(button.node, () => button.since);
  }

  /** Where each button is: it stays there while it and all between it and the fixed end stay the same. */
  private spots(specs: ButtonSpec[]): string[] {
    const shown = specs.map((spec) => [spec.label, spec.answers]);
    return shown.map((_, i) => JSON.stringify(this.fixed === "right" ? shown.slice(i) : shown.slice(0, i + 1)));
  }

  private draw(spec: ButtonSpec, key: string, hint: string, now: Pick<PlacedButton, "spot" | "since">): PlacedButton {
    const send: Emit = (intent) => {
      if (this.aim.meantFor(button.since, button.waits)) this.emit(intent);
      else this.aim.missed(button.node);
    };
    const button: PlacedButton = { key, node: buttonFor(spec, send, hint), waits: letsAgentAct(spec.intent), ...now };
    return button;
  }

  /** Puts new buttons around those that stay, which never leave the page: a browser drops the press on one that does. */
  private place(before: PlacedButton[]): void {
    for (const button of before) if (!this.placed.includes(button)) button.node.remove();
    this.placed.forEach(({ node }, i) => {
      const at = this.node.children.item(i);
      if (at !== node) this.node.insertBefore(node, at);
    });
  }
}

/** A child that is in the page only while it has something to say, so tests and screen readers see none. */
class Optional {
  constructor(
    private readonly parent: HTMLElement,
    readonly node: HTMLElement,
    private readonly before: () => Node | null,
  ) {}

  update(text: string): void {
    if (text === "") {
      if (this.node.isConnected || this.node.parentNode !== null) this.node.remove();
      return;
    }
    setText(this.node, text);
    if (this.node.parentNode !== this.parent) this.parent.insertBefore(this.node, this.before());
  }
}


/** How much of the last visible page "Show the rest" keeps in view, so the reader does not lose their place. */
const PAGE_OVERLAP = 24;

/** The picture an open question may carry; nothing else ever becomes its `src`. */
function confirmPreview(state: OverlayState): string {
  const confirm = state.phase === "confirm" ? state.confirm : null;
  if (confirm === null || confirm.picture === "missing") return "";
  return isPreviewDataUrl(confirm.preview) ? confirm.preview : "";
}

const fitsOnScreen = (image: HTMLImageElement): boolean =>
  image.naturalWidth > 0 &&
  image.naturalHeight > 0 &&
  image.naturalWidth <= PICTURE_MAX_SIDE &&
  image.naturalHeight <= PICTURE_MAX_SIDE;

/**
 * A question's picture, under the question and never over its buttons. It says whether it could be drawn:
 * only a picture that loaded, at most `PICTURE_MAX_SIDE` pixels each way, counts as shown.
 * It is in the page only while the question is open; once it closes the picture is let go.
 */
class Preview {
  readonly node: HTMLElement;
  /** The picture drawn now, if any. */
  image: HTMLImageElement | null = null;
  private shown = "";

  constructor(
    private readonly parent: HTMLElement,
    private readonly before: () => Node | null,
    private readonly report: (id: string, shown: boolean) => void,
  ) {
    this.node = el("div", { class: "preview" });
  }

  /** What stands for the picture in the page: the picture, or its empty frame. */
  drawn(): HTMLElement {
    return this.image === null ? this.node : this.image;
  }

  update(source: string, id: string, alt: string): void {
    if (source === "") {
      this.node.remove();
      this.image?.removeAttribute("src");
      this.image = null;
      this.shown = "";
      return;
    }
    const key = `${id}\n${source}`;
    if (key !== this.shown) {
      this.image?.removeAttribute("src");
      // A new image for each question, so a late answer from an earlier one names that one's id.
      const image = el("img", { alt, "data-part": "preview", draggable: "false" });
      // A picture let go of since says nothing: only the one in the page now can be shown.
      image.addEventListener("load", () => this.image === image && this.report(id, fitsOnScreen(image)));
      image.addEventListener("error", () => this.image === image && this.report(id, false));
      image.setAttribute("src", source);
      this.node.replaceChildren(image);
      this.image = image;
      this.shown = key;
    }
    if (this.image !== null) setAttr(this.image, "alt", alt);
    if (this.node.parentNode !== this.parent) this.parent.insertBefore(this.node, this.before());
  }
}

/** A stretch of a part, in px from its top. */
type Stretch = { from: number; to: number };

/** What is left of `whole` outside all of `gone`, in order. */
function without(whole: Stretch[], gone: Stretch[]): Stretch[] {
  return gone.reduce(
    (left, { from, to }) =>
      left.flatMap((one) =>
        [
          { from: one.from, to: Math.min(one.to, from) },
          { from: Math.max(one.from, to), to: one.to },
        ].filter((rest) => rest.to - rest.from > 0.01),
      ),
    whole,
  );
}

/** The same stretches with those that touch made one, in order. */
function joined(all: Stretch[]): Stretch[] {
  const out: Stretch[] = [];
  for (const { from, to } of [...all].sort((a, b) => a.from - b.from)) {
    const last = out[out.length - 1];
    if (last !== undefined && from <= last.to + 0.01) last.to = Math.max(last.to, to);
    else out.push({ from, to });
  }
  return out;
}

/** Whether a part has kept its height, but for the rounding of a scroll position. */
const sameHeight = (a: number, b: number): boolean => Math.abs(a - b) < 0.5;

/** What was seen of a part of this height, and since when the rest that is in view has been so without a break. */
type Sight = { height: number; seen: Stretch[]; waiting: (Stretch & { since: number })[] };

/**
 * Which parts of a question have been within the panel's visible scroll area: a part counts once every stretch of it,
 * from its top to its bottom, has stayed inside for `SEEN_AFTER_MS` without a break, at the same time or as the person
 * scrolled. A part taller than the area counts once it was scrolled through; a jump from its top to its end leaves the
 * middle unseen. A stretch that leaves the area, or a page that stops being visible, starts its wait again; scrolling
 * that keeps it inside does not. A part whose height changes was laid out anew and starts from nothing. The question's
 * buttons, which stay at the bottom of the area, cover what is under them. A part, or an area, with no height is not
 * seen.
 */
class SeenParts {
  private id = "";
  private wanted: [AskPart, HTMLElement][] = [];
  private readonly sights = new Map<AskPart, Sight>();
  /** When the next look for a wait to end is due, if one is. */
  private dueAt: number | null = null;
  private waiting = false;
  /** The question whose parts were last looked for on a page that could be seen and was laid out. */
  private looked = "";

  constructor(
    private readonly scroller: HTMLElement,
    private readonly cover: HTMLElement,
    private readonly seeing: Seeing,
    private readonly report: (id: string, part: AskPart) => void,
    private readonly checked: () => void,
    /** Content may have moved, whether or not a part is watched. */
    private readonly moved: () => void,
  ) {
    scroller.addEventListener("scroll", () => this.check(), { passive: true });
    if (typeof ResizeObserver === "function") {
      // The area, what it holds (steps unfolding, a turn added) and the pinned footer: content can move with no scroll
      // and no change to the area's own size.
      const sizes = new ResizeObserver(() => this.check());
      for (const node of [scroller, cover, ...scroller.children]) sizes.observe(node);
    }
    seeing.onShown?.(() => this.check());
    seeing.onHidden?.(() => this.stopWaiting());
  }

  /** Watches these parts of the question `id`, those not seen yet; for another question, from the start. */
  watch(id: string, parts: [AskPart, HTMLElement][]): void {
    if (id !== this.id) {
      this.sights.clear();
      this.looked = "";
    }
    this.id = id;
    this.wanted = parts;
    if (id === "" || parts.length === 0 || this.waiting) return;
    this.waiting = true;
    this.seeing.later(() => {
      this.waiting = false;
      this.check();
    });
  }

  /** Looks now: the view moved content (steps folded or unfolded) and a part may have left the area or come in. */
  relook(): void {
    this.check();
  }

  /** The question left the panel: whatever was seen of it counts for nothing. */
  forget(): void {
    this.watch("", []);
  }

  /** True once the parts of the question `id` have been looked for at least once, on a page that could be seen. */
  hasLooked(id: string): boolean {
    return id !== "" && this.looked === id;
  }

  /**
   * The visible band: the scroll area above the footer pinned over its bottom. A footer that covers the whole area
   * leaves no band (null), as does an area with no height.
   */
  private band(): { top: number; bottom: number } | null {
    const area = this.seeing.edges(this.scroller);
    const cover = this.seeing.edges(this.cover);
    const covers = cover.bottom > cover.top && cover.bottom > area.top;
    const bottom = covers ? Math.min(area.bottom, Math.max(area.top, cover.top)) : area.bottom;
    return bottom - area.top > 0 ? { top: area.top, bottom } : null;
  }

  /**
   * How far to scroll, up (negative) or down, to bring the first part not yet seen, in the page's order, towards
   * view: at most one band's height less `overlap`, and within `room` (how far the area can scroll each way).
   * 0 when every part was seen or none can be brought nearer. It only measures: seeing is still `check`'s alone.
   */
  towardUnseen(room: { up: number; down: number }, overlap: number): number {
    const band = this.band();
    if (band === null) return 0;
    const page = Math.max(band.bottom - band.top - overlap, overlap);
    const margin = Math.min(8, (band.bottom - band.top) / 4);
    const parts = this.wanted
      .map(([part, node]) => ({ part, box: this.seeing.edges(node) }))
      .filter(({ box }) => box.bottom - box.top > 0)
      .sort((a, b) => a.box.top - b.box.top);
    for (const { part, box } of parts) {
      // The first stretch neither seen nor in view now.
      const [next] = without(this.unseen(part, box.bottom - box.top), [{ from: band.top - box.top - 1, to: band.bottom - box.top + 1 }]);
      if (next === undefined) continue;
      const from = box.top + next.from;
      const to = box.top + next.to;
      const delta =
        from >= band.bottom
          ? // Below: towards the part's bottom, but not past where the stretch begins.
            Math.min(box.bottom - band.bottom + margin, from - band.top - margin)
          : // Above: towards the part's top, but not past where the stretch ends.
            Math.max(box.top - band.top - margin, to - band.bottom + margin);
      const moved = Math.max(-Math.min(page, room.up), Math.min(delta, page, room.down));
      if (Math.abs(moved) >= 1) return moved;
    }
    return 0;
  }

  /** The stretches of a part of this height that do not count as seen yet. */
  private unseen(part: AskPart, height: number): Stretch[] {
    const sight = this.sights.get(part);
    return without([{ from: 0, to: height }], sight !== undefined && sameHeight(sight.height, height) ? sight.seen : []);
  }

  /** No wait goes on; what was seen stays seen. */
  private stopWaiting(): void {
    for (const sight of this.sights.values()) sight.waiting = [];
  }

  /** True while all that is not yet seen is inside the area, only waiting for its time: there is nothing to scroll to. */
  onlyWaiting(): boolean {
    const parts = this.wanted
      .map(([part]) => this.sights.get(part))
      .filter((sight) => sight === undefined || without([{ from: 0, to: sight.height }], sight.seen).length > 0);
    return (
      parts.length > 0 &&
      parts.every(
        (sight) =>
          sight !== undefined && without([{ from: 0, to: sight.height }], [...sight.seen, ...sight.waiting]).length === 0,
      )
    );
  }

  private check(): void {
    this.moved();
    if (this.id === "" || this.wanted.length === 0) return;
    // Nothing on a page that cannot be seen has been looked at, however it is laid out, and no wait goes on.
    if (this.seeing.hidden?.() === true) {
      this.stopWaiting();
      return;
    }
    const band = this.band();
    if (band === null) {
      this.stopWaiting();
      return;
    }
    this.looked = this.id;
    const now = this.seeing.now();
    let due: number | null = null;
    for (const [part, node] of this.wanted) {
      const { top, bottom } = this.seeing.edges(node);
      const height = bottom - top;
      if (height <= 0) {
        const sight = this.sights.get(part);
        if (sight !== undefined) sight.waiting = [];
        continue;
      }
      let sight = this.sights.get(part);
      if (sight === undefined || !sameHeight(sight.height, height)) sight = { height, seen: [], waiting: [] };
      this.sights.set(part, sight);
      const view = { from: Math.max(0, band.top - top - 1), to: Math.min(height, band.bottom - top + 1) };
      // What left the area did so at some moment since the last look: when is not known (a scroll event or a timer can
      // come late), so however long ago its wait began, it does not count, and its wait starts again.
      const stayed = sight.waiting
        .map(({ from, to, since }) => ({ from: Math.max(from, view.from), to: Math.min(to, view.to), since }))
        .filter(({ from, to }) => to > from);
      const come = view.to > view.from ? without([view], [...sight.seen, ...stayed]) : [];
      const waiting = [...stayed, ...come.map((one) => ({ ...one, since: now }))];
      sight.seen = joined([...sight.seen, ...waiting.filter(({ since }) => now - since >= SEEN_AFTER_MS)]);
      sight.waiting = waiting.filter(({ since }) => now - since < SEEN_AFTER_MS);
      for (const { since } of sight.waiting) due = Math.min(due ?? Infinity, since + SEEN_AFTER_MS);
      if (this.unseen(part, height).length === 0) this.report(this.id, part);
    }
    this.lookAgainAt(due);
    this.checked();
  }

  /** Looks again when the earliest wait in progress ends, unless a look is already due by then. */
  private lookAgainAt(due: number | null): void {
    if (due === null || (this.dueAt !== null && this.dueAt <= due)) return;
    this.dueAt = due;
    this.seeing.after(Math.max(0, due - this.seeing.now()), () => {
      if (this.dueAt === due) this.dueAt = null;
      this.check();
    });
  }
}

/** A labelled part of a question: who says it, then what is said, always as plain text. */
class AskBlock {
  readonly node: HTMLElement;
  private readonly label: HTMLElement;

  constructor(
    part: string,
    readonly body: HTMLElement,
  ) {
    this.label = el("span", { class: "ask-label" });
    this.node = el("div", { class: `ask-block ${part}`, "data-part": part }, [this.label, body]);
  }

  labelled(label: string): void {
    setText(this.label, label);
  }

  labelShown(shown: boolean): void {
    setShown(this.label, shown);
  }
}

const firstLine = (text: string): string => text.split("\n")[0] ?? "";

const guideTitle = ({ guide, uiLocale }: OverlayState): string => (guide === null ? "" : titleOf(guide, uiLocale));

/** How far the guide is. The panel says elsewhere that it is one. */
function guideMeta(state: OverlayState): string {
  const guide = state.guide;
  if (guide === null) return "";
  const text = barText(state).guide;
  return guide.total > 0 ? fill(text.of, { n: guide.n, total: guide.total }) : fill(text.step, { n: guide.n });
}

function isLastGuide(state: OverlayState): boolean {
  if (state.guide === null) return true;
  return guideComplete(state) && state.guideIndex >= state.guides.length - 1;
}

function guideButton(state: OverlayState): ButtonSpec {
  const { guide } = barText(state);
  const label = isLastGuide(state) ? guide.last : guide.next;
  return { label, intent: { type: "guideNext" }, primary: true, tooltip: tooltipOf(state, label, guide.help) };
}

/** Allow works only when the question may be allowed now; one without a picture shows it greyed out until then. */
function answerButtons(state: OverlayState): ButtonSpec[] {
  const { confirm } = state;
  if (confirm === null) return [];
  const skip: ButtonSpec = { label: barText(state).ask.skip, intent: { type: "answer", allow: false }, key: "skip", answers: confirm.id };
  const off = !canAllow(state);
  if (off && confirm.picture !== "none") return [skip];
  return [{ label: wordsOf(confirm, "allow", state.uiLocale), intent: { type: "answer", allow: true }, primary: true, key: "allow", answers: confirm.id, off }, skip];
}

function numberButtons(state: OverlayState): ButtonSpec[] {
  const { voiceNumber } = state;
  if (voiceNumber === null) return [];
  const { id } = voiceNumber;
  const { yes, no } = barText(state).number;
  return [
    { label: yes, intent: { type: "answerNumber", id, yes: true }, primary: true, answers: id },
    { label: no, intent: { type: "answerNumber", id, yes: false }, answers: id },
  ];
}

// ---- task model ----------------------------------------------------------------------------------

/** The realtime models that Settings offers, by how their names begin. */
const BRAINS: [start: string, name: "gemini" | "qwen"][] = [
  ["gemini-", "gemini"],
  ["qwen3.8-omni", "qwen"],
];

/**
 * The small label of the model a task asks, so the person can tell a realtime model from their configured one: the
 * mode's name, or the model's own (the part after its maker), with the whole name on hover. Empty until the bridge says.
 */
export function taskModelLabel(state: Pick<OverlayState, "taskModel" | "uiLocale">): { text: string; title: string } {
  const chosen = state.taskModel;
  if (chosen === null) return { text: "", title: "" };
  const name = chosen.model.split("/").pop() ?? chosen.model;
  if (!chosen.brain) return { text: name, title: chosen.model };
  const text = textIn(state.uiLocale).bar.model;
  const known = BRAINS.find(([start]) => name.startsWith(start));
  return { text: known === undefined ? name : text[known[1]], title: fill(text.realtime, { model: chosen.model }) };
}

// ---- cloud voice -------------------------------------------------------------------------------

const cloudText = ({ uiLocale }: OverlayState): UiText["cloudVoice"] => textIn(uiLocale).cloudVoice;

/** What stands on the bar for a few seconds. */
const alertWords = (state: OverlayState): string => alertText(saidWords(state, "alert"));

/** What voice could not pass on, first on the open panel's line; the pill has it as its title. */
function lostWords(state: OverlayState): string {
  const words = alertWords(state);
  return words === "" || /[.!?。！？]$/.test(words) ? words : fill(cloudText(state).sentence, { words });
}

/** The sentences there are, on one line; no space follows a Chinese full stop. */
const sentences = (...all: string[]): string => all.filter((each) => each !== "").join(" ").replace(/([。！？]) /g, "$1");

function picturesToo(state: OverlayState, provider: VoiceProvider): string {
  const seen = picturesSeen(state, provider);
  return seen === "none" ? "" : cloudText(state).picturesToo[seen];
}

/** Why voice is offline, what was heard and done since, and what to do. */
function offlineLine(state: OverlayState): string {
  const { phase, draft, liveVoice: { listening } } = state;
  const text = cloudText(state);
  const [failure, note] = [saidWords(state, "voiceFailure"), saidWords(state, "voiceNote")];
  return sentences(failure, note === failure ? "" : note, takesRequest(phase) && draft ? text.review : "", text.checkSetup, listening ? text.retry : "");
}

function gptLiveLine(state: OverlayState): string {
  const { liveVoice, sharing } = state;
  const text = cloudText(state);
  const status = sharing.kind !== "all" ? text.gptLiveOff
    : !liveVoice.listening ? text.gptLiveAccess
    : liveVoice.connected ? text.gptLiveOn
    : fill(text.gptLiveMicOn, { note: saidWords(state, "voiceNote") || text.gptLiveConnecting });
  const budget = liveVoice.spentUsd > 0 ? fill(text.gptLiveBudget, { amount: `$${liveVoice.spentUsd.toFixed(2)}` }) : "";
  return `GPT-Live · ${sentences(status, budget, picturesToo(state, "gpt-live"))}`;
}

/** Where speech goes, who pays, and how much it was so far. */
function costLine(state: OverlayState, source: CloudSource): string {
  const text = cloudText(state);
  const values = { goes: speechGoes(source, state.uiLocale), amount: `$${state.liveVoice.spentUsd.toFixed(2)}` };
  return source.keyName === "" ? fill(text.soFar, values) : fill(text.billedSoFar, { ...values, keyName: source.keyName });
}

/** The active destination and the provider's cost or budget reservation. */
export function cloudLine(state: OverlayState): string {
  const { liveVoice, uiLocale } = state;
  const text = cloudText(state);
  const note = saidWords(state, "voiceNote");
  if (liveVoice.opening) return sentences(fill(text.opening, { maker: makerOf(CLOUD_SOURCES[liveVoice.opening], uiLocale) }), note);
  if (!liveVoice.on) return sentences(lostWords(state), note);
  if (liveVoice.provider === "gpt-live") return gptLiveLine(state);
  const { provider = "gemini", failure } = liveVoice;
  const source = CLOUD_SOURCES[provider];
  const pictures = picturesToo(state, provider);
  if (failure !== undefined) return sentences(lostWords(state), offlineLine(state), costLine(state, source), pictures);
  if (!liveVoice.listening) return sentences(note || text.waitsForAccess, fill(text.sentence, { words: speechGoes(source, uiLocale) }), pictures);
  return sentences(lostWords(state), costLine(state, source), pictures, note);
}

const cloudBadge = (): HTMLElement => el("span", { class: "cloud-badge", "data-part": "cloud-badge" });

interface Badge {
  text: string;
  title: string;
  /** What the badge's colour shows. */
  voice: string | null;
}

function doing(provider: VoiceProvider, now: VoiceState, { uiLocale }: OverlayState): string {
  const text = textIn(uiLocale).cloudVoice;
  if (now !== "thinking") return text[now];
  return provider === "asr-chat" ? text.waiting : fill(text.waitingFor, { voice: voiceName(CLOUD_SOURCES[provider], uiLocale) });
}

function badgeOf(state: OverlayState): Badge {
  const { liveVoice } = state;
  const text = cloudText(state);
  const { provider = "gemini", activity, failure, listening } = liveVoice;
  if (failure !== undefined) return { text: text.offline, title: saidWords(state, "voiceFailure"), voice: "offline" };
  const link = voiceLink(liveVoice);
  if (!listening) return { text: text.starting, title: text.on, voice: null };
  if (provider === "gpt-live") return { text: text.gptLive, title: text.on, voice: null };
  if (link !== "open") return { text: text[link], title: fill(text.unconnected, { voice: voiceName(CLOUD_SOURCES[provider], state.uiLocale) }), voice: "connecting" };
  if (activity === undefined) return { text: text.on, title: text.on, voice: null };
  return { text: doing(provider, activity.state, state), title: text.on, voice: activity.state };
}

/** A badge cut for room still has all its words on hover: its own state, then what it is doing. */
function badgeTitle(title: string, text: string): string {
  return title === text || text === "" ? title : `${title} · ${text}`;
}

function updateBadge(badge: HTMLElement, state: OverlayState): void {
  const { liveVoice, phase } = state;
  const { text, title, voice } = badgeOf(state);
  setAttr(badge, "title", liveVoice.failure === undefined ? badgeTitle(title, text) : title);
  setAttr(badge, "data-voice", voice);
  // The microphone picks up speech, whether or not the provider gets it yet.
  setAttr(badge, "data-sound", (voice === "hearing" || voice === "connecting") && liveVoice.activity?.state === "hearing" ? "" : null);
  setText(badge, text);
  setShown(badge, phase !== "stopped" && (liveVoice.on || liveVoice.opening === "gpt-live"));
}

/** Where the pill has room for it: never beside a pause reason, a question or the click-through notice. */
const saysNotListening = (state: OverlayState): boolean =>
  (state.phase === "thinking" || state.phase === "working") && state.hands === null && state.handsNotice === "" && !voiceActive(state);

/** Pause has a button on Linux only, where a Wayland desktop does not tell of your mouse; elsewhere its key and voice pause. */
const onLinux = (): boolean => document.documentElement.dataset["platform"] === "linux";
const pauseWith = (pause: ButtonSpec): ButtonSpec[] => (onLinux() ? [pause] : []);

// ---- the pill ---------------------------------------------------------------------------------

/** The sentence being said so far; "" when none is, or no word was heard yet. */
const wordsSaid = ({ liveVoice: { activity } }: OverlayState): string => (activity?.state === "hearing" ? heardWords(activity.text) : "");

/** A line about the work gives way to the words being said. */
const orWordsSaid = (state: OverlayState, title: string): string => (wordsSaid(state) === "" ? title : quoted(wordsSaid(state)));

const quoted = (words: string): string => `“${words}”`;

/** Whether the newest words are written from the right: the last letter is, whatever digits or marks follow it. */
const endsLeftward = (words: string): boolean =>
  /(?=\p{L})[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Syriac}\p{Script=Thaana}\p{Script=Nko}]\P{L}*$/u.test(words);

/** What the agent was last asked, on one line: the newest change, unless it was given back, else the request. */
function lastAsked({ request, steering, instructions }: OverlayState): string {
  const change = steering?.state === "not_taken" ? instructions.at(-1) : steering;
  return inSentenceCase(change?.text ?? request).replace(/\s+/g, " ").trim();
}

function thinkingLine(state: OverlayState): string {
  const { line } = barText(state);
  const request = lastAsked(state);
  return request === "" ? line.thinking : fill(line.thinkingOf, { request });
}

/** Why the task is paused. A hold by voice shows the words being heard, and then how to go on. */
function pausedLine(state: OverlayState): string {
  const { liveVoice: { activity } } = state;
  const words = messageWords(state);
  const code = pauseCode(state);
  if (code === "paused.speaking") return orWordsSaid(state, words);
  // Until the sentence is decided, neither way to go on is certain.
  if (code !== "paused.byVoice" || activity === undefined || activity.state === "thinking") return words;
  return orWordsSaid(state, activity.resumes ? barText(state).line.pausedMayGoOn : barText(state).line.pausedByVoice);
}

interface PillLine {
  /** The whole of it, on hover, where the title is only its start or a word for it. */
  hover?: string;
  title: string;
  meta: string;
  tag: string;
  buttons: ButtonSpec[];
}

/** Which app the running task shares, when Private mode limits it to one. */
function sharingLabel(state: OverlayState): string {
  return state.shared === null || !isRunning(state.phase) ? "" : fill(barText(state).line.sharing, { app: state.shared });
}

/** The pill's tag names the shared app unless the line has a tag of its own. */
function withSharing(line: PillLine, state: OverlayState): PillLine {
  return line.tag === "" ? { ...line, tag: sharingLabel(state) } : line;
}

/** Whether a task runs that Esc Esc cannot stop. While clicks go through the bar, Esc is held or that mode does not start. */
const escLost = (state: OverlayState): boolean => state.keyTrouble.stop && isRunning(state.phase) && state.hands === null;

/** Beside the pill's words and its other tag, but not beside a question. */
const showsEscLost = (state: OverlayState): boolean => escLost(state) && state.phase !== "confirm";

const withEscLost = (line: PillLine, state: OverlayState): PillLine =>
  showsEscLost(state) ? { ...line, tag: [line.tag, barText(state).keyTrouble.stopShort].filter((tag) => tag !== "").join(" · ") } : line;

/** What the panel says of a global key that does not work, where that matters: Esc while a task runs, the open key before and after. */
function keyTroubleLine(state: OverlayState): string {
  if (state.phase === "confirm") return "";
  if (escLost(state)) return barText(state).keyTrouble.stop;
  const { open } = state.keyTrouble;
  if (open === null || isRunning(state.phase)) return "";
  return openKeyLost(open, (document.documentElement.dataset["platform"] || "mac") as Platform, state.uiLocale);
}

/** Whether the pill asks about the number read back. A question before a step goes first: only its own answers are there. */
const asksNumber = (state: OverlayState): boolean => state.voiceNumber !== null && state.phase !== "confirm";

function pillLine(state: OverlayState): PillLine {
  const line = phaseLine(state);
  // A failed restore is shown over everything, the bar may not take clicks; but a question keeps its title, the
  // notice going under it.
  if (state.handsNotice !== "") {
    const notice = saidWords(state, "handsNotice");
    return state.phase === "confirm" ? { ...line, meta: notice } : { ...line, title: notice, meta: "" };
  }
  // The pill cannot be clicked while the bar lets clicks through: it offers no buttons, only the stop key.
  if (state.hands !== null) return { title: barText(state).said.handsBusy, meta: alertWords(state), tag: "", buttons: [] };
  return asksNumber(state) ? numberLine(state) : withVoiceNews(state, line);
}

function numberLine(state: OverlayState): PillLine {
  const stop = isRunning(state.phase) ? [own(state, "stop")] : [];
  return { title: saidWords(state, "number"), meta: saidWords(state, "numberNote") || alertWords(state), tag: "", buttons: [...numberButtons(state), ...stop, own(state, "expand")] };
}

function withVoiceNews(state: OverlayState, line: PillLine): PillLine {
  // What voice could not pass on stays in sight for a few seconds; the line keeps its buttons (Resume, Stop).
  if (state.voiceAlert !== "") {
    return state.phase === "confirm" ? { ...line, meta: alertWords(state) } : { ...line, title: alertWords(state), meta: "" };
  }
  if (state.phase === "paused" && state.voiceNext !== null) {
    return { ...line, meta: barText(state).line.queued };
  }
  // The panel says which one waits.
  if (guideFinished(state) && state.voiceNext !== null) return { ...line, meta: barText(state).line.waitsForDone };
  return line;
}

function phaseLine(state: OverlayState): PillLine {
  switch (state.phase) {
    case "idle":
    case "prompt":
    case "thinking":
      return { title: orWordsSaid(state, thinkingLine(state)), meta: "", tag: "", buttons: [...pauseWith(own(state, "pause")), own(state, "stop"), own(state, "expand")] };
    case "working":
      return {
        title: orWordsSaid(state, state.step === null ? barText(state).line.working : titleOf(state.step, state.uiLocale)),
        meta: "",
        tag: state.step?.dry === true ? barText(state).line.dryRun : "",
        buttons: [...pauseWith(own(state, "pause")), own(state, "stop"), own(state, "expand")],
      };
    case "guiding":
      return { title: guideTitle(state), meta: `${statusText(state, "guiding")} · ${guideMeta(state)}`, tag: "", buttons: [guideButton(state), own(state, "stop"), own(state, "expand")] };
    case "paused":
      return { title: pausedLine(state), meta: "", tag: "", buttons: [...(state.resumable ? [own(state, "resume")] : []), ...pauseWith(own(state, "paused")), own(state, "stop"), own(state, "expand")] };
    case "confirm":
      // One with a picture, or too long for the pill, is allowed in the panel only: the pill can show neither it nor its allow.
      if (asksInPanel(state)) return { title: barText(state).ask.openToReview, meta: "", tag: "", buttons: [own(state, "review"), ...answerButtons(state).slice(-1), own(state, "stop"), own(state, "expand")] };
      return { title: questionOf(state), meta: "", tag: "", buttons: [...answerButtons(state), own(state, "stop"), own(state, "expand")] };
    case "done":
      return { title: firstLine(messageWords(state)), meta: "", tag: "", buttons: [...(canRunForReal(state) ? [own(state, "runForReal")] : []), own(state, "dismiss"), own(state, "expand")] };
    case "failed":
      return { title: firstLine(messageWords(state)), meta: detailWords(state), tag: "", buttons: failedButtons(state) };
    case "stopped":
      return { title: messageWords(state), meta: "", tag: "", buttons: stoppedButtons(state) };
  }
}

/**
 * The pauses that the person made just now, by hand or aloud. They warn of nothing, so the pill stays one line.
 */
const PLAIN_PAUSES: readonly string[] = [
  "paused.byButton", "paused.byHands", "paused.byHandsDuringVoice", "paused.whileYouWork", "paused.byVoice", "paused.speaking",
];

/** Which of the bridge's reasons for a pause the bar shows; "" for one it does not know. */
const pauseCode = (state: OverlayState): string => sayOf(state, "message")?.code ?? "";

/** A pause that says something to act on, such as a step that may have clicked Delete; so does one this page does not know. */
const warnsOnPause = (state: OverlayState): boolean => state.phase === "paused" && !PLAIN_PAUSES.includes(pauseCode(state));

/** Whether voice paused the task and says how to go on. The words of a person who speaks then stay one line, its newest in view. */
const asksToGoOn = (state: OverlayState): boolean =>
  voiceActive(state) && state.phase === "paused" && pauseCode(state) === "paused.byVoice" && wordsSaid(state) === "";

/** Whether the pill tells the person something to act on, which takes more than a line. After a task the microphone keeps its place. */
const tellsToAct = (state: OverlayState): boolean =>
  state.handsNotice !== "" || (isRunning(state.phase) && state.voiceAlert !== "") || asksToGoOn(state);

/** What must be read shows in full, on more lines if it needs them; so does a plan with its button to run it. */
const showsInFull = (state: OverlayState): boolean =>
  tellsToAct(state) || state.phase === "confirm" || asksNumber(state) || state.phase === "failed" || state.hands !== null || warnsOnPause(state) || (canRunForReal(state) && !folded(state));

/** A finished or stopped task's pill after its first seconds: how it ended, and a way back to the rest. */
const folded = (state: OverlayState): boolean =>
  !state.fresh && (state.phase === "done" || state.phase === "stopped") && state.voiceAlert === "" && !asksNumber(state) && state.handsNotice === "" && dictated(state) === "";

function statusText(state: OverlayState, phase: Phase | Ending): string {
  switch (phase) {
    case "idle":
    case "prompt": // the box says it all
      return "";
    default:
      return barText(state).status[phase];
  }
}

function foldedLine(state: OverlayState): PillLine {
  return { title: statusText(state, endingOf(state) ?? state.phase), hover: messageWords(state), meta: "", tag: "", buttons: [own(state, "expand")] };
}

type PillSize = "chip" | "short" | "wide";

/** Whether the pill has more to say than the step of a task. */
const saysMore = (state: OverlayState): boolean =>
  showsInFull(state) || state.phase === "done" || state.phase === "guiding" || state.voiceAlert !== "" || state.handsNotice !== "";

function pillSize(state: OverlayState): PillSize {
  if (folded(state)) return "chip";
  const tagged = sharingLabel(state) !== "" || taskMode(state) === "dry" || showsEscLost(state);
  return saysMore(state) || tagged || voiceActive(state) ? "wide" : "short";
}

const failedButtons = (state: OverlayState): ButtonSpec[] => [...retryOf(state), own(state, "dismiss"), own(state, "expand")];

/** Nothing was asked when the settings could not be read, so there is nothing to run again. */
const retryOf = (state: OverlayState): ButtonSpec[] => (state.request === "" ? [] : [own(state, "retry")]);

/** Resume says the mode it goes on in where that is not the person's: a plan that was run for real clicks again. */
function resumeStopped(state: OverlayState): ButtonSpec[] {
  const stopped = resumable(state);
  if (stopped === undefined) return [];
  const button = own(state, "resume");
  if (stopped.mode === state.mode) return [button];
  const text = textIn(state.uiLocale);
  const label = fill(text.bar.buttons.resume.inMode, { mode: modeText(stopped.mode, text).label });
  return [{ ...button, label, tooltip: tooltipOf(state, label, text.bar.buttons.resume.help) }];
}

const stoppedButtons = (state: OverlayState): ButtonSpec[] =>
  resumable(state) === undefined ? [own(state, "dismiss")] : [...resumeStopped(state), own(state, "dismiss"), own(state, "expand")];

/** How the task ended, on the node that shows it, and whether it just did: the stylesheet colours it from these. */
function markOutcome(node: Element, state: OverlayState): void {
  const ending = endingOf(state);
  setAttr(node, "data-outcome", ending);
  setAttr(node, "data-fresh", ending !== null && state.fresh ? "true" : null);
}

function resultButtons(state: OverlayState): ButtonSpec[] {
  if (state.phase === "failed") {
    const fix = recoveryForFailure(state, textIn(state.uiLocale).onboarding);
    return [...retryOf(state), ...(fix === null ? [] : [fix.button])];
  }
  return canRunForReal(state) ? [own(state, "runForReal")] : [];
}

/** Whether dictation listens now: it is wanted, and has not stopped on its own. */
const dictates = (state: OverlayState, voice: VoiceInfo): boolean => voice.available && !voice.stopped && takesDictation(state);

/** Keep the mic within reach after a task even if listening has stopped. */
function pillMic(state: OverlayState, voice: VoiceInfo): ButtonSpec[] {
  const cloud = voiceActive(state);
  if (followedUp(state) === "") return [];
  if (!cloud && !dictates(state, voice)) {
    if (state.fromAgent || state.typed || !state.talkRead) return [];
    const label = barText(state).notListening.click;
    if (picksCloud(state) && !takesDictation(state)) {
      const intent = micIntent(state);
      return intent?.type === "toggleLiveVoice" ? [{ label, intent, icon: "micOff", listens: false }] : [];
    }
    if (!state.keepListening || !voice.available) return [];
    return [{ label, intent: { type: "listen", restart: takesDictation(state) }, icon: "micOff", listens: false }];
  }
  return [{ label: barText(state).mic.on, intent: cloud ? { type: "toggleLiveVoice" } : { type: "listen" }, icon: "wave", listens: true }];
}

/** The words dictation hears for the next request, while the pill is all there is to show them. A notice goes over them. */
const dictated = (state: OverlayState): string =>
  takesDictation(state) && state.handsNotice === "" && state.voiceAlert === "" ? state.draft : "";

/** What the pill of this size says. */
function shownLine(state: OverlayState, size: PillSize): PillLine {
  if (size === "chip") return foldedLine(state);
  const line = withEscLost(withSharing(pillLine(state), state), state);
  // The person knows why. The whole of it is on hover.
  if (size === "short" && state.phase === "paused" && pauseCode(state) === "paused.byHands") return { ...line, title: barText(state).line.paused, hover: line.title };
  const words = dictated(state);
  return words === "" ? line : { ...line, title: quoted(words) };
}

/** The key that does what Stop does, unless another app has it. While clicks go through the bar it says so itself. */
const stopKey = (state: OverlayState): string =>
  isRunning(state.phase) && state.hands === null && !state.keyTrouble.stop ? barText(state).line.stopKey : "";

/** Whether the pill has nothing to say but a step, which may be cut: what tells the person to do something may not. */
const saysOnlyStep = (state: OverlayState): boolean =>
  ["thinking", "working"].includes(state.phase) && !showsInFull(state);

/** The same on the pill. The voice's badge leaves room for it only beside a step, and with Pause on Linux not even there. */
const pillStopKey = (state: OverlayState): string =>
  voiceActive(state) && (onLinux() || !saysOnlyStep(state)) ? "" : stopKey(state);

/** Why a task failed, below what failed: such as "nothing changed", which is a sentence of its own there. */
function detailWords(state: OverlayState): string {
  const words = saidWords(state, "detail");
  return sayOf(state, "detail")?.code.startsWith("after.") ? words.charAt(0).toUpperCase() + words.slice(1) : words;
}

/** What the person asked for, under a question about it. */
const askedLine = (state: OverlayState): string =>
  state.phase === "confirm" && state.request !== "" ? fill(barText(state).line.asked, { request: firstLine(inSentenceCase(state.request)) }) : "";

/** One steady line, more for a question or a failure, as wide in all of them: it is built once and only its words change. */
class Pill {
  private pressedWords = false;
  private redraw: () => void = () => {};
  readonly node: HTMLElement;
  private readonly confirm: ConfirmLevelControl;
  private readonly row: HTMLElement;
  private readonly dot: HTMLElement;
  private readonly title: HTMLElement;
  private readonly tag: Optional;
  private readonly meta: Optional;
  private readonly asked: Optional;
  private readonly keys: Optional;
  private readonly buttons: ButtonRow;
  private readonly cloud: HTMLElement;
  private readonly deaf = el("span", { class: "deaf", "data-part": "not-listening", role: "img" }, [icon("micOff")]);

  constructor(
    private readonly emit: Emit,
    private readonly voice: VoiceInfo,
    aim: Aim,
    root: HTMLElement,
    saveConfirmation?: SaveConfirmation,
    onConfirmSheet?: SheetOpenChange,
  ) {
    this.confirm = new ConfirmLevelControl(saveConfirmation, onConfirmSheet);
    this.cloud = cloudBadge();
    this.cloud.setAttribute("role", "status");
    this.dot = el("span", { class: "dot" });
    this.title = el("span", { class: "title", "data-part": "title" });
    this.buttons = new ButtonRow(emit, aim, "right");
    const grip = el("span", { class: "grip", "aria-hidden": "true" });
    this.row = el("div", { class: "pill-row" }, [grip, this.cloud, this.dot, this.title, this.deaf, this.confirm.trigger, this.buttons.node]);
    this.confirm.mountTrigger(this.row, this.buttons.node);
    this.tag = new Optional(this.row, el("span", { class: "tag", "data-part": "tag" }), () => this.title);
    this.meta = new Optional(this.row, el("span", { class: "meta", "data-part": "meta" }), () => this.deaf);
    this.keys = new Optional(this.row, el("span", { class: "keys", "aria-hidden": "true" }), () => this.deaf);
    this.asked = new Optional(this.row, el("span", { class: "asked", "data-part": "asked" }), () => this.deaf);
    this.node = el("div", { class: "glass pill", "data-part": "pill", role: "status" }, [this.row]);
    this.confirm.mountSheet(this.node);
    this.node.addEventListener("mouseleave", () => this.redraw());
    root.addEventListener("pointerdown", (event) => (this.pressedWords = event.target === this.title));
    root.addEventListener("click", this.openByWords);
  }

  /** A pill does not fold under the pointer, which may be on its way to a button: it does once the pointer has left. */
  update(state: OverlayState, labels: KeyLabels): void {
    const held = this.node.dataset["size"] !== "chip" && this.node.matches(":hover");
    this.redraw = () => this.draw(state, labels);
    this.draw(held && folded(state) ? { ...state, fresh: true } : state, labels);
  }

  /** The pill never has the keyboard, so it shows only the keys that work from any app. */
  private draw(state: OverlayState, labels: KeyLabels): void {
    const { short, why } = barText(state).notListening;
    setAttr(this.deaf, "aria-label", short);
    setAttr(this.deaf, "title", why);
    setChip(this.deaf, short, "");
    const size = pillSize(state);
    const line = shownLine(state, size);
    const saying = wordsSaid(state) || dictated(state);
    updateBadge(this.cloud, state);
    setShown(this.deaf, saysNotListening(state));
    setAttr(this.node, "data-size", size);
    // Words change several times a second: a screen reader hears the badge, not every word back.
    setAttr(this.node, "aria-live", saying === "" ? null : "off");
    setAttr(this.dot, "data-tone", TONES[endingOf(state) ?? state.phase]);
    markOutcome(this.node, state);
    setAttr(this.node, "data-full", showsInFull(state) ? "true" : null);
    setText(this.title, line.title);
    setAttr(this.title, "title", line.hover || line.title);
    this.tag.update(line.tag);
    setAttr(this.tag.node, "title", line.tag);
    const stopKey = pillStopKey(state);
    this.keys.update(stopKey);
    setAttr(this.keys.node, "title", stopKey || null);
    this.meta.update(line.meta);
    setAttr(this.meta.node, "title", line.meta || null);
    const asked = askedLine(state);
    this.asked.update(asked);
    setAttr(this.asked.node, "title", asked);
    this.buttons.update(this.withMic(state, line.buttons), { ...NO_KEY_LABELS, toggle: labels.toggle, stop: labels.stop });
    this.buttons.look();
    this.showNewest(line.title === quoted(saying));
    this.reportTall(state);
    this.confirm.update(state);
  }

  /** Closes the confirmation-level sheet when the bar opens into the panel. */
  closeConfirm(): void {
    this.confirm.close(false);
  }

  /** Before Dismiss and the arrow, which keep their places. */
  private withMic(state: OverlayState, buttons: ButtonSpec[]): ButtonSpec[] {
    const last = (each: ButtonSpec): boolean => each.icon === "dismiss" || each.icon === "expand";
    return [...buttons.filter((each) => !last(each)), ...pillMic(state, this.voice), ...buttons.filter(last)];
  }

  /** A click on the words opens the bar, where the arrow would. After a pointer capture its click goes to the root. */
  private readonly openByWords = (event: Event): void => {
    const onWords = this.pressedWords || event.target === this.title;
    this.pressedWords = false;
    if (onWords && this.node.isConnected) this.node.querySelector<HTMLElement>(".fold")?.click();
  };

  /** Sends a question the pill has no room for to the panel, after this draw. */
  private reportTall({ phase, confirm }: OverlayState): void {
    const tall = this.title.scrollHeight > this.title.clientHeight + 1;
    if (tall && phase === "confirm" && confirm !== null) queueMicrotask(() => this.emit({ type: "tallQuestion", id: confirm.id }));
  }

  /** Words being said that are wider than their room lose their start, not their newest. Measured once all else is drawn. */
  private showNewest(saying: boolean): void {
    setAttr(this.title, "data-newest", null);
    setAttr(this.title, "dir", null);
    if (!saying || this.title.scrollWidth <= this.title.clientWidth) return;
    setAttr(this.title, "data-newest", "true");
    if (endsLeftward(this.title.textContent) && this.newestIsOut()) setAttr(this.title, "dir", "rtl");
  }

  /** Whether the last letter of the words being said is outside the line. */
  private newestIsOut(): boolean {
    const words = this.title.firstChild as Text;
    const at = words.data.search(/\p{L}\P{L}*$/u);
    const letter = this.title.ownerDocument.createRange();
    letter.setStart(words, at);
    letter.setEnd(words, at + 1);
    const { left, right } = letter.getBoundingClientRect();
    const line = this.title.getBoundingClientRect();
    return left < line.left || right > line.right;
  }
}

// ---- the panel --------------------------------------------------------------------------------

/** Another agent's stopped task cannot be followed up. */
function notTaken(state: OverlayState): string {
  const text = barText(state).change;
  return state.fromAgent ? text.notTakenAgent : text.notTaken;
}

/** What the panel says of the last new instruction typed while the task works. */
export function steerNote(state: OverlayState): string {
  const { steering } = state;
  const text = barText(state).change;
  if (steering?.state === "ended") return text.ended;
  if (steering === null || !isRunning(state.phase)) return "";
  switch (steering.state) {
    case "sending":
      return text.sending;
    case "taken":
      return state.phase === "paused" ? text.takenPaused : text.taken;
    case "read":
      return text.read;
    case "not_taken":
      return notTaken(state);
  }
}

const picksCloud = (state: OverlayState): boolean => talksThrough(state).source !== "dictation";

/** Whether dictation is the voice of this bar now: neither missing, nor in the place of a cloud voice. */
const mayListen = (state: OverlayState, voice: VoiceInfo): boolean =>
  voice.available && !blocksDictation(state.liveVoice) && (!picksCloud(state) || takesDictation(state));

/** The box before the first task gives one thing to try, where it would only say that it takes words. */
function withExample(state: OverlayState, hint: string): string {
  const { first, listening, speak, typing } = barText(state).placeholder;
  switch (hint) {
    case listening:
      return first.listening;
    case speak:
      return first.speak;
    case typing:
      return first.type;
    default:
      return hint;
  }
}

/** What the empty box says while dictation, or no voice, is the one in use. */
function placeholder(state: OverlayState, voice: boolean, listening: boolean): string {
  const text = barText(state).placeholder;
  if (isRunning(state.phase)) return text.change;
  if (followedUp(state) !== "") return listening ? text.followUpListening : text.followUp;
  if (listening) return text.listening;
  if (picksCloud(state)) return state.talk.ready ? text.cloud : text.typing;
  if (!voice) return text.noVoice;
  return state.micOn ? text.typing : text.cloud;
}

/** Whether the box has words, and the agent has answered for the change before them. */
const canSend = (state: OverlayState): boolean => state.draft.trim() !== "" && state.steering?.state !== "sending";

/** Why dictation does not listen and how to talk; "" while it listens, which the box and the microphone show. */
function dictationLine(state: OverlayState, voice: VoiceInfo, labels: KeyLabels): string {
  if (!takesRequest(state.phase) || !mayListen(state, voice)) return "";
  const text = barText(state).notListening;
  if (!state.micOn) return ""; // its button shows that
  if (state.typed) return text.typed;
  if (!awaitsInvite(state)) return "";
  // The mic's own key reaches only a panel with the keyboard.
  const key = state.focused ? labels.mic : labels.toggle;
  return key === "" ? text.click : fill(text.clickOrPress, { key });
}

/**
 * Listening that stopped on its own says why, where the person is looking; so does a spoken task held back because it
 * is short. Otherwise the line says who listens, and so it does once a click on the mic would start dictation again.
 */
function voiceLine(state: OverlayState, voice: VoiceInfo, labels: KeyLabels): string {
  if (isRunning(state.phase))
    return state.micOn && mayListen(state, voice) ? barText(state).notListening.running : "";
  const line = dictationLine(state, voice, labels);
  return awaitsInvite(state) && line !== "" ? line : (voice.stopped ?? voice.held ?? line);
}

/** How far this step is. The last one is cut short by a pause; one that has another after it is done. */
function stepState(state: OverlayState, step: number | null): "current" | "held" | "done" {
  if (step !== state.steps.length - 1) return "done";
  if (state.phase === "paused") return "held";
  return state.phase === "working" ? "current" : "done";
}

interface StepLine {
  title: string;
  dry: boolean;
  /** Which step this is; `null` for a new instruction the agent read. */
  step: number | null;
}

/** The steps, with each new instruction the agent read after the steps that came before it. */
export function stepLines(state: OverlayState): StepLine[] {
  const lines: StepLine[] = [];
  const read = state.instructions.filter((given) => given.after !== null);
  const instructionsAfter = (count: number): void => {
    for (const given of read) if (given.after === count) lines.push({ title: fill(barText(state).change.asStep, { request: inSentenceCase(given.text) }), dry: false, step: null });
  };
  instructionsAfter(0);
  state.steps.forEach((step, i) => {
    lines.push({ title: titleOf(step, state.uiLocale), dry: step.dry, step: i });
    instructionsAfter(i + 1);
  });
  return lines;
}

/** What the empty input says while Cloud voice is on or starting. */
function cloudPlaceholder(state: OverlayState): string {
  const { liveVoice, voiceSound } = state;
  const text = barText(state).placeholder;
  if (!liveVoice.listening) return liveVoice.opening === "gpt-live" ? text.waitsForGptLive : text.waitsForMic;
  if (liveVoice.provider === "gpt-live") return liveVoice.connected ? text.gptLive : text.gptLiveConnecting;
  if (liveVoice.failure !== undefined) return text.speakToRetry;
  if (liveVoice.activity === undefined) return text.waitsForMic; // told once a sentence would be taken
  return voiceSound ? text.speak : text.speakMuted;
}

/** A press on these leaves the keyboard in the box. */
function keepKeyboard(event: MouseEvent): void {
  if (event.target instanceof Element && event.target.closest(".tools, .mics, .sound") !== null) event.preventDefault();
}

/** The whole task: the input on top, then the conversation so far, the steps and the answer. */
class Panel {
  readonly node: HTMLElement;
  private readonly confirm: ConfirmLevelControl;
  private readonly promptConfirm: HTMLElement;
  private readonly dot: HTMLElement;
  private readonly status: HTMLElement;
  /** Buttons built once, whose keys follow the bindings; each is called by its accessible name. */
  private readonly keyed: [HTMLElement, keyof KeyLabels][] = [];
  private readonly input: HTMLTextAreaElement;
  private readonly following = el("span", { class: "following-text", "data-part": "following" });
  private readonly newTask = el("button", { type: "button", class: "context-link", "data-part": "new-task" });
  /** Resume, for the task the person stopped. */
  private readonly goOn: ButtonRow;
  /** Run, and the one that runs the next request in the paused task's place. */
  private readonly startButtons: readonly FixedButton[];
  /** The words being said, over the empty box, and under one with words of its own. */
  private readonly heard = el("div", { class: "heard", "data-part": "heard" });
  private readonly saying = el("p", { class: "saying", "data-part": "saying" });
  private readonly askRow: HTMLElement;
  private readonly mic: HTMLButtonElement;
  private readonly badge = cloudBadge();
  private readonly sound: HTMLButtonElement;
  private readonly settingsButton: HTMLButtonElement;
  private readonly historyButton: HTMLButtonElement;
  private readonly collapse: HTMLButtonElement;
  private readonly talkLine: TalkLine;
  private readonly historyDrawer: HistoryDrawer;
  private readonly cloudStatus: HTMLElement;
  private readonly cloudNote: HTMLElement;
  private readonly cloudNext: HTMLElement;
  private readonly cloudNextText: HTMLElement;
  private readonly replyLabel = el("strong");
  private readonly replyText = el("div", { "data-part": "voice-reply", dir: "auto" });
  private readonly reply = el("div", { class: "voice-reply", role: "status" }, [this.replyLabel, this.replyText]);
  private readonly number: HTMLElement;
  private readonly numberQuestion = el("p", { class: "number-question", "data-part": "number-question", dir: "auto" });
  private readonly numberNote = el("p", { class: "number-note", "data-part": "number-note" });
  private readonly numberButtons: ButtonRow;
  private readonly replaceNext = el("button", { type: "button", class: "btn", "data-part": "replace-paused" });
  private readonly cancelNext = el("button", { type: "button", class: "cloud-next-cancel", "data-part": "cloud-next-cancel" }, ["×"]);
  private readonly modeRow: HTMLElement;
  private readonly run: HTMLButtonElement;
  private readonly modeKeys = new Map<OverlayMode, keyof KeyLabels>();
  private readonly modes = new Map<OverlayMode, HTMLButtonElement>();
  private readonly demoBanner: HTMLElement;
  private readonly demoBannerText: HTMLElement;
  private readonly demoSwitch: HTMLButtonElement;
  private readonly setupBanner: HTMLElement;
  private readonly keyTroubleText = el("span", { class: "setup-banner-text" });
  private readonly keyTroubleFix = el("button", { type: "button", class: "btn cloud-off", "data-part": "key-trouble-fix" });
  private readonly keyTrouble = el("div", { class: "setup-banner", "data-part": "key-trouble", role: "status" }, [this.keyTroubleText, this.keyTroubleFix]);
  private readonly setupBannerText: HTMLElement;
  private readonly setupPermBtn: HTMLButtonElement;
  private readonly setupModelBtn: HTMLButtonElement;
  private readonly setupDemoBtn: HTMLButtonElement;
  private readonly starters: HTMLElement;
  private readonly starterLabel: HTMLElement;
  private readonly starterChips: HTMLElement;
  private shownStarterKey = "";
  private readonly head: HTMLElement;
  /** Said by a screen reader: the box shows it only while it is empty. */
  private readonly listeningSaid = el("p", { class: "sr-only", "data-part": "listening-said", role: "status" });
  private readonly tools: HTMLElement;
  /** That what dictation hears runs by itself. */
  private readonly runsNote = el("span", { class: "runs-note", "data-part": "runs-note" });
  /** The mode the task runs in, while the row of modes is away. */
  private readonly runMode = el("span", { class: "tag", "data-part": "run-mode" });
  private readonly voiceNote: HTMLElement;
  private readonly steerNote: HTMLElement;
  private readonly turns: HTMLOListElement;
  private readonly now: HTMLElement;
  /** The task's request, time, Pause and Stop: over the part that scrolls while the task runs, else with its steps. */
  private readonly nowHead: HTMLElement;
  private readonly request: HTMLElement;
  private readonly elapsed: HTMLElement;
  private readonly model: HTMLElement;
  private readonly sharing: HTMLElement;
  private readonly nowButtons: ButtonRow;
  private readonly keys = el("span", { class: "keys", "aria-hidden": "true" });
  private readonly steps: HTMLOListElement;
  private readonly ask: HTMLElement;
  private readonly question: HTMLElement;
  private readonly questionBlock: AskBlock;
  private readonly askPreview: Preview;
  private readonly pictureMissing: HTMLElement;
  private readonly screenText: AskBlock;
  private readonly target: AskBlock;
  private readonly askButtons: ButtonRow;
  /** Under the panel body, which scrolls: the buttons of a question, a pause, a guide or a result, a scroll hint over them. */
  private readonly askFoot: HTMLElement;
  private readonly scrollHint: HTMLElement;
  private readonly scrollHintText: HTMLElement;
  /**
   * What a screen reader is told about scrolling: a live region that stays in the footer, so the hint coming and going
   * with the same words (a part only waiting in view, then leaving) is not said again; only new words are.
   */
  private readonly scrollHintSaid: HTMLElement;
  /** The question the words in `scrollHintSaid` are about. */
  private scrollHintSaidFor = "";
  /**
   * The question whose Show the rest had the keyboard focus when its hint went for a while: it gets the focus back when
   * the hint comes back for that same question, never for another.
   */
  private showRestFocusLentFor = "";
  private readonly showRest: HTMLButtonElement;
  private readonly body: HTMLElement;
  private readonly seenParts: SeenParts;
  /** The requests in the history the person unfolded while this question is open. */
  private readonly unfolded = new Set<number>();
  /** Each history row's "Show all", in the page only while its request is cut off or unfolded. */
  private readonly more: HTMLButtonElement[] = [];
  private unfoldedFor = "";
  /** "Show all steps" under the last step while a question is open, and the question it was unfolded for. */
  private readonly stepsMore: HTMLButtonElement;
  private stepsUnfoldedFor = "";
  private last: OverlayState | null = null;
  private readonly result: HTMLElement;
  private readonly answer: HTMLElement;
  private readonly detail: HTMLElement;
  private readonly recoveryHint: HTMLElement;
  private readonly resultButtons: ButtonRow;
  private shownTurns = -1;
  private turnsLocale: UiLocale = "en";
  /** The height the bar had room for when it was last drawn (`barRoom.ts`). */
  private room = "";
  /** The question or failure last scrolled to. */
  private broughtFor = "";

  constructor(
    private readonly emit: Emit,
    private readonly voice: VoiceInfo,
    readHistory: ReadHistory,
    private readonly seeing: Seeing,
    aim: Aim,
    starRow: HTMLElement,
    private readonly firstUse: FirstUse,
    saveConfirmation?: SaveConfirmation,
    onConfirmSheet?: SheetOpenChange,
  ) {
    this.confirm = new ConfirmLevelControl(saveConfirmation, onConfirmSheet);
    this.promptConfirm = el("div", { class: "panel-confirm", hidden: "" });
    this.dot = el("span", { class: "dot" });
    this.status = el("span", { class: "status", "data-part": "status" });
    const headButton = (spec: ButtonSpec & { key: keyof KeyLabels }): HTMLButtonElement => {
      const button = buttonFor(spec, emit, "");
      this.keyed.push([button, spec.key]);
      return button;
    };
    this.settingsButton = headButton({ label: "", intent: { type: "openPane", pane: "models" }, icon: "settings", key: "settings" });
    this.historyButton = headButton({ label: "", intent: { type: "toggleDrawer", drawer: "history" }, icon: "history", key: "history" });
    this.collapse = headButton({ label: "", intent: { type: "close" }, icon: "collapse", key: "toggle" });
    this.collapse.classList.add("fold");
    this.goOn = new ButtonRow(emit, aim, "left");
    this.sound = el("button", { type: "button", class: "btn icon sound", "data-part": "voice-sound" }, [icon("sound"), icon("muted")]);
    this.sound.addEventListener("click", () => emit({ type: "toggleVoiceSound" }));
    this.head = el("div", { class: "panel-head" }, [this.dot, this.status, this.following, this.goOn.node, this.newTask, this.runMode, this.confirm.trigger]);

    this.input = el("textarea", { class: "field", rows: "1", "data-part": "input", autocomplete: "off", spellcheck: "false" });
    this.input.addEventListener("input", () => {
      emit({ type: "typed", text: this.input.value });
      this.fitInput();
    });
    this.input.addEventListener("keydown", (event) => {
      if (forInputMethod(event)) return; // Enter chooses its words, Esc drops them.
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        emit({ type: "submit", text: this.input.value });
      }
      if (event.key === "Escape") this.pressEscape(emit);
    });
    this.mic = el("button", { type: "button", class: "btn icon mic" }, [icon("mic"), icon("wave")]);
    this.mic.addEventListener("click", () => this.pressMic(emit));
    this.newTask.addEventListener("click", () => emit(this.switches));
    this.voiceNote = el("p", { class: "voice-note", "data-part": "voice-note", role: "status" });
    this.steerNote = el("p", { class: "voice-note", "data-part": "steer-note", role: "status" });
    this.talkLine = new TalkLine(emit);
    this.historyDrawer = new HistoryDrawer(readHistory, (text) => {
      emit({ type: "reuse", text });
      this.focus();
    });
    this.cloudNote = el("p", { class: "cloud-note", "data-part": "cloud-note", role: "status" });
    this.cloudStatus = el("div", { class: "cloud-status", "data-part": "cloud-status" }, [this.badge, this.cloudNote, this.sound]);
    this.cloudNextText = el("span", { class: "cloud-next-text", "data-part": "cloud-next-text" });
    this.cancelNext.addEventListener("click", () => emit({ type: "cancelVoiceQueue" }));
    const replace = new FixedButton(this.replaceNext, aim, emit, () => {
      const state = this.last;
      return state?.task && state.voiceNext && replaceableVoiceRequest(state) ? { type: "replacePaused", task: state.task, text: state.voiceNext.text } : null;
    });
    this.cloudNext = el("p", { class: "cloud-note cloud-next", "data-part": "cloud-next" }, [this.cloudNextText, this.replaceNext, this.cancelNext]);
    this.numberButtons = new ButtonRow(emit, aim, "left");
    this.number = el("div", { class: "number", "data-part": "number", role: "status" }, [this.numberQuestion, this.numberNote, this.numberButtons.node]);
    this.run = el("button", { type: "button", class: "btn primary run", "data-part": "run" }, [icon("send")]);
    this.startButtons = [replace, new FixedButton(this.run, aim, emit, () => ({ type: "submit", text: this.input.value }))];
    const segments = MODES.map(({ mode, key }) => {
      const button = el("button", { type: "button", class: "segment" }, [icon(mode), el("span")]);
      button.addEventListener("click", () => emit({ type: "setMode", mode }));
      this.modes.set(mode, button);
      this.modeKeys.set(mode, key);
      return button;
    });
    this.demoBannerText = el("span", { class: "demo-banner-text" });
    this.demoSwitch = el("button", { type: "button", class: "btn cloud-off", "data-part": "demo-switch" });
    this.demoSwitch.addEventListener("click", () => emit({ type: "openPane", pane: "models" }));
    this.demoBanner = el("div", { class: "demo-banner", "data-part": "demo-banner", role: "status" }, [
      this.demoBannerText,
      this.demoSwitch,
    ]);
    this.setupBannerText = el("span", { class: "setup-banner-text" });
    this.setupPermBtn = el("button", { type: "button", class: "btn cloud-off", "data-part": "setup-permissions" });
    this.setupPermBtn.addEventListener("click", () => emit({ type: "openWelcome" }));
    this.setupModelBtn = el("button", { type: "button", class: "btn cloud-off", "data-part": "setup-model" });
    this.setupModelBtn.addEventListener("click", () => emit({ type: "openPane", pane: "models" }));
    this.setupDemoBtn = el("button", { type: "button", class: "btn cloud-off", "data-part": "setup-demo" });
    this.setupDemoBtn.addEventListener("click", () => emit({ type: "useDemo" }));
    this.keyTroubleFix.addEventListener("click", () => emit({ type: "openPane", pane: "shortcuts" }));
    this.setupBanner = el("div", { class: "setup-banner", "data-part": "setup-banner", role: "status" }, [
      this.setupBannerText,
      el("span", { class: "setup-banner-actions" }, [this.setupPermBtn, this.setupModelBtn, this.setupDemoBtn]),
    ]);
    this.starterLabel = el("span", { class: "starter-label" });
    this.starterChips = el("div", { class: "starter-chips" });
    this.starters = el("div", { class: "starters", "data-part": "starters" }, [
      el("div", { class: "starter-row" }, [this.starterLabel, this.starterChips]),
    ]);

    this.turns = el("ol", { class: "turns", "data-part": "turns" });
    this.request = el("span", { class: "request", "data-part": "request" });
    this.elapsed = el("span", { class: "elapsed", "data-part": "elapsed" });
    this.sharing = el("span", { class: "tag", "data-part": "sharing" });
    this.model = el("span", { class: "tag model-tag", "data-part": "task-model" });
    this.nowButtons = new ButtonRow(emit, aim, "right");
    this.steps = el("ol", { class: "steps", "data-part": "steps" });
    this.stepsMore = el("button", { type: "button", class: "turn-more steps-more", "data-part": "steps-more", "aria-expanded": "false" });
    this.stepsMore.addEventListener("click", () => {
      const id = this.last?.phase === "confirm" ? (this.last.confirm?.id ?? "") : "";
      this.stepsUnfoldedFor = this.stepsUnfoldedFor === id ? "" : id;
      if (this.last !== null) this.updateSteps(this.last);
      this.seenParts.relook();
    });
    // Focusable only from code: where the keyboard focus goes when Show the rest goes, never an answer button.
    this.question = el("p", { class: "question", "data-part": "question", tabindex: "-1" });
    this.questionBlock = new AskBlock("question-block", this.question);
    this.pictureMissing = el("p", { class: "picture-missing", "data-part": "picture-missing", role: "alert" });
    this.screenText = new AskBlock("screen-text", el("ul", { class: "screen-lines" }));
    this.target = new AskBlock("target", el("p", { class: "target-text" }));
    this.askButtons = new ButtonRow(emit, aim, "left");
    // "Show the rest" only scrolls: it sits in the hint's own line, above the answer buttons and at the opposite
    // end from where Allow appears, and the line goes when Allow comes, so pressing it again never lands on Allow.
    this.showRest = el("button", { type: "button", class: "btn show-rest", "data-part": "show-rest" });
    this.showRest.addEventListener("click", () => this.showUnseen());
    // The visible words are hidden from screen readers, which hear them from `scrollHintSaid` instead.
    this.scrollHintText = el("span", { class: "scroll-hint-text", "aria-hidden": "true" });
    this.scrollHint = el("div", { class: "scroll-hint", "data-part": "scroll-hint" }, [this.scrollHintText, this.showRest]);
    this.scrollHintSaid = el("p", { class: "sr-only", "data-part": "scroll-hint-said", role: "status" });
    this.resultButtons = new ButtonRow(emit, aim, "left");
    this.askFoot = el("div", { class: "ask-foot", "data-part": "ask-foot" }, [this.askButtons.node, this.resultButtons.node, this.scrollHintSaid]);
    this.ask = el("div", { class: "ask", "data-part": "ask" }, [
      this.questionBlock.node,
      this.pictureMissing,
      this.screenText.node,
      this.target.node,
    ]);
    this.askPreview = new Preview(this.ask, () => this.pictureMissing, (id, shown) => emit({ type: "picture", id, shown }));
    this.answer = el("p", { class: "answer", "data-part": "answer" });
    this.detail = el("p", { class: "detail", "data-part": "detail" });
    this.recoveryHint = el("p", { class: "recovery-hint", "data-part": "recovery-hint" });
    this.result = el("div", { class: "result" }, [this.answer, this.detail, this.recoveryHint]);
    this.nowHead = el("div", { class: "now-head", "data-part": "now-head" }, [this.request, this.sharing, this.model, this.elapsed, el("span", { class: "controls" }, [this.keys, this.nowButtons.node])]);
    this.now = el("section", { class: "now", "data-part": "now" }, [
      this.nowHead,
      this.steps,
      this.stepsMore,
      this.ask,
      this.result,
      starRow,
    ]);
    const body = el("div", { class: "panel-body", "data-part": "panel-body" }, [this.turns, this.now]);
    this.body = body;
    this.seenParts = new SeenParts(
      body,
      this.askFoot,
      seeing,
      (id, part) => emit({ type: "seen", id, part }),
      () => this.updateScrollHint(),
      () => this.askButtons.look(),
    );
    body.addEventListener("scroll", () => this.updateScrollHint(), { passive: true });

    this.node = el("div", { class: "glass panel", "data-part": "panel" }, [
      this.head,
      this.promptConfirm,
      this.askRow = el("div", { class: "ask-row" }, [el("div", { class: "box" }, [this.input, this.heard]), el("span", { class: "mics" }, [this.mic]), this.run]),
      this.saying,
      this.tools = el("div", { class: "tools" }, [
        this.modeRow = el("div", { class: "modes", role: "group" }, segments),
        el("span", { class: "gap" }),
        this.runsNote,
        this.historyButton,
        this.settingsButton,
      ]),
      this.demoBanner,
      this.setupBanner,
      this.keyTrouble,
      this.talkLine.node,
      this.cloudStatus,
      this.number,
      this.reply,
      this.cloudNext,
      this.listeningSaid,
      this.voiceNote,
      this.steerNote,
      this.starters,
      this.historyDrawer.node,
      body,
      this.askFoot,
      this.collapse,
    ]);
    this.confirm.mountSheet(this.node, this.askRow);
    this.node.addEventListener("mousedown", keepKeyboard);
  }

  /** What the link beside the task that ended does: go on from it, or start fresh. */
  private get switches(): Intent {
    return this.last === null || offered(this.last) === undefined ? { type: "newTask" } : { type: "open", followUp: true };
  }

  /** What lies over the task closes before the bar does. */
  private pressEscape(emit: Emit): void {
    const drawer = this.last === null ? null : this.last.drawer;
    emit(drawer === null ? { type: "close" } : { type: "toggleDrawer", drawer });
  }

  private fillStarters(uiLocale: UiLocale): void {
    if (this.shownStarterKey === uiLocale) return;
    this.shownStarterKey = uiLocale;
    const { starterLabel, demoStarter } = textIn(uiLocale).onboarding;
    setText(this.starterLabel, starterLabel);
    const chip = el("button", { type: "button", class: "starter-chip", "data-part": "starter-chip" }, [demoStarter]);
    chip.addEventListener("click", () => {
      this.emit({ type: "typed", text: demoStarter });
      this.setInput(demoStarter);
      this.focus();
    });
    this.starterChips.replaceChildren(chip);
  }

  private updateKeyTrouble(state: OverlayState): void {
    const line = keyTroubleLine(state);
    setText(this.keyTroubleText, line);
    setText(this.keyTroubleFix, barText(state).keyTrouble.change);
    setShown(this.keyTroubleFix, !escLost(state)); // Esc is fixed
    setShown(this.keyTrouble, line !== "");
  }

  private updateSetupBanner(state: OverlayState, t: OnboardingText): void {
    const gaps = state.setupGaps;
    const show = showsSetupGaps(state);
    setShown(this.setupBanner, show);
    if (!show) return;
    const perms = listed([
      ...(gaps.accessibility ? [t.missingNames.accessibility] : []),
      ...(gaps.screen ? [t.missingNames.screen] : []),
    ], state.uiLocale);
    const text = gaps.model && perms
      ? fill(t.setupNeededBoth, { permissions: perms })
      : gaps.model
        ? t.setupNeededModel
        : fill(t.setupNeededPermissions, { names: perms });
    setText(this.setupBannerText, text);
    setText(this.setupPermBtn, t.finishPermissions);
    setText(this.setupModelBtn, t.setUpModel);
    setText(this.setupDemoBtn, t.tryDemoFirst);
    setShown(this.setupPermBtn, perms !== "");
    setShown(this.setupModelBtn, gaps.model);
    setShown(this.setupDemoBtn, gaps.model);
  }

  update(state: OverlayState, labels: KeyLabels): void {
    const as = state.earlier === null ? endingOf(state) ?? state.phase : state.earlier.as; // the line is about the task that ended
    setAttr(this.dot, "data-tone", TONES[as]);
    const status = statusText(state, as);
    setText(this.status, status);
    setAttr(this.status, "title", status || null);
    // Before a task the box says it all; the confirmation control still has a small top row of its own.
    const headShown = state.phase !== "prompt" || state.earlier !== null;
    setShown(this.head, headShown);
    setShown(this.promptConfirm, !headShown);
    this.confirm.mountTrigger(headShown ? this.head : this.promptConfirm);
    this.confirm.update(state);
    const running = isRunning(state.phase);
    setAttr(this.node, "data-running", running ? "true" : null);
    setShown(this.tools, !running);
    setText(this.runMode, modeText(taskMode(state), textIn(state.uiLocale)).label);
    setShown(this.runMode, running && state.phase !== "guiding"); // the status says that one
    this.last = state;
    this.updateInput(state, labels);
    for (const [button, key] of this.keyed) setChip(button, String(button.getAttribute("aria-label")), labels[key]);
    this.updateCloudStatus(state);
    this.updateDrawers(state);
    this.updateTurns(state);
    this.updateNow(state, labels);
    this.askButtons.look();
    for (const button of this.startButtons) button.settle();
    this.bringIntoView(state);
  }

  /**
   * Scrolls once to a question, again when its picture is drawn or a spoken yes came too early, and to a failure:
   * earlier turns and steps above it can fill the panel. From there on the person scrolls.
   */
  private bringIntoView(state: OverlayState): void {
    const { phase, confirm, task } = state;
    if (phase === "confirm" && confirm !== null) {
      // A panel that just opened shows it from where it begins: paging on at once would pass over its first page unseen.
      const more = confirm.unseenYes > 0 && this.broughtFor !== "";
      const show = more ? () => this.showMore() : () => this.scrollTo(this.ask);
      this.bringOnce(`${confirm.id} ${confirm.picture} ${confirm.unseenYes}`, show);
    } else if (phase === "failed") this.bringOnce(`failed ${task}`, () => this.scrollTo(this.result));
    else this.broughtFor = "";
    const room = this.node.ownerDocument.documentElement.style.getPropertyValue("--bar-height");
    if (room === this.room) return;
    this.room = room;
    const what = this.broughtFor;
    if (what !== "") this.seeing.later(() => what === this.broughtFor && this.keepInView(phase === "confirm" ? this.ask : this.result));
  }

  /** After a change of room: not where a person reads on in a question longer than the panel. */
  private keepInView(node: HTMLElement): void {
    const area = this.seeing.edges(this.body);
    const { top, bottom } = this.seeing.edges(node);
    if (bottom - top <= area.bottom - area.top || top >= area.bottom || bottom <= area.top) this.scrollTo(node);
  }

  private bringOnce(what: string, show: () => void): void {
    if (what === this.broughtFor) return;
    this.broughtFor = what;
    // Not if it has gone by the time the page is laid out.
    this.seeing.later(() => what === this.broughtFor && show());
  }

  /** The question if it is out of view, or the next page of one that is not: a person who only talks can read on. */
  private showMore(): void {
    const area = this.seeing.edges(this.body);
    const { top, bottom } = this.seeing.edges(this.ask);
    if (top >= area.bottom || bottom <= area.top) this.scrollTo(this.ask);
    else this.showUnseen();
  }

  /** Scrolls the least that shows the whole of `node`, or its start when it is taller than the area. */
  private scrollTo(node: HTMLElement): void {
    const area = this.seeing.edges(this.body);
    const { top, bottom } = this.seeing.edges(node);
    const above = top - area.top;
    this.body.scrollTop += Math.min(above, Math.max(0, bottom - area.bottom));
  }

  focus(): void {
    this.input.focus();
  }

  /** Closes the confirmation-level sheet when the bar folds back to the pill. */
  closeConfirm(): void {
    this.confirm.close(false);
  }

  private setInput(text: string): void {
    this.input.value = text;
    this.fitInput();
  }

  /** As tall as its text; the stylesheet says where it stops growing and scrolls. */
  private fitInput(): void {
    this.input.style.height = "auto";
    this.input.style.height = `${this.input.scrollHeight}px`;
    this.askButtons.look();
  }

  /** Lets go of a question's picture while the panel is not on screen, where it also loses its scroll position. */
  dropPreview(): void {
    this.broughtFor = "";
    this.askPreview.update("", "", "");
    this.seenParts.forget();
  }

  private updateHelp(state: OverlayState): void {
    const { panel, microphone, modeRow, queue, tooltip } = barText(state);
    setHelp(this.historyButton, panel.history, tooltip);
    setHelp(this.settingsButton, panel.settings, tooltip);
    setHelp(this.collapse, panel.collapse, tooltip);
    setAttr(this.mic, "aria-label", microphone);
    setAttr(this.modeRow, "aria-label", modeRow);
    setAttr(this.cancelNext, "aria-label", queue.cancel);
    setAttr(this.cancelNext, "title", queue.cancel);
  }

  private updateModes(state: OverlayState, steers: boolean, labels: KeyLabels): void {
    // While a task runs, the mode it runs in; after that, the one the person's next request runs in.
    const shown = isRunning(state.phase) ? taskMode(state) : state.mode;
    const text = textIn(state.uiLocale);
    setAttr(this.input, "aria-label", text.bar.box);
    for (const [mode, button] of this.modes) {
      const info = modeText(mode, text);
      setText(button.lastElementChild!, info.label);
      setChip(button, info.label, isRunning(state.phase) ? "" : labels[this.modeKeys.get(mode)!]);
      setAttr(button, "title", info.more ? `${info.hint} ${info.more}` : info.hint);
      setAttr(button, "aria-pressed", String(mode === shown));
      button.disabled = isRunning(state.phase);
    }
    const { hint, run } = modeText(shown, text);
    const { change } = text.bar.panel;
    setAttr(this.run, "aria-label", steers ? change.label : run);
    setChip(this.run, steers ? change.label : run, labels.run);
    setAttr(this.run, "title", steers ? change.help : hint);
  }

  private updateDrawers(state: OverlayState): void {
    setAttr(this.historyButton, "aria-expanded", String(state.drawer === "history"));
    this.historyButton.disabled = state.phase === "confirm";
    this.historyDrawer.update(state.drawer === "history", isRunning(state.phase), state.uiLocale);
  }

  /** Stays in sight whichever drawer is open: where speech goes. The microphone's button stops it. */
  private updateCloudStatus(state: OverlayState): void {
    this.talkLine.update(state);
    updateBadge(this.badge, state);
    const { sound, queue, unsaved } = barText(state);
    const voiceSound = state.voiceSound ? sound.mute : sound.unmute;
    setAttr(this.sound, "aria-label", voiceSound);
    setChip(this.sound, voiceSound, "");
    setAttr(this.sound, "title", voiceSound);
    setAttr(this.sound, "data-muted", String(!state.voiceSound));
    setShown(this.sound, voiceActive(state));
    const line = sentences(cloudLine(state), state.unsaved && fill(unsaved, { reason: state.unsaved }));
    setText(this.cloudNote, line);
    setAttr(this.cloudNote, "data-on", String(state.liveVoice.on));
    setShown(this.cloudStatus, line !== "");
    this.updateNumber(state);
    this.updateReply(state);
    const next = state.liveVoice.on ? state.voiceNext : null;
    const paused = state.phase === "paused";
    const more = next !== null && next.count > 1 ? ` (+${next.count - 1})` : "";
    setText(this.cloudNextText, next === null ? "" : fill(paused ? queue.paused : queue.next, { request: `${paused ? next.text : inSentenceCase(next.text)}${more}` }));
    setShown(this.replaceNext, replaceableVoiceRequest(state));
    setText(this.replaceNext, queue.replace);
    setShown(this.cloudNext, next !== null);
  }

  private updateReply(state: OverlayState): void {
    const { reply = "" } = state.liveVoice;
    setShown(this.reply, reply !== "" && !state.voiceNumber && !state.confirm);
    setText(this.replyLabel, cloudText(state).localVoice);
    setText(this.replyText, reply);
  }

  private updateNumber(state: OverlayState): void {
    const note = saidWords(state, "numberNote");
    setShown(this.number, state.voiceNumber !== null);
    setText(this.numberQuestion, saidWords(state, "number"));
    setText(this.numberNote, note);
    setShown(this.numberNote, note !== "");
    this.numberButtons.update(numberButtons(state), NO_KEY_LABELS);
  }

  /** Says which task the words in the box go on from, and offers one that does not. */
  private updateFollowing(state: OverlayState): void {
    const { following } = barText(state);
    const may = offered(state);
    const request = may === undefined ? followedUp(state) : may.request;
    const line = firstLine(shownRequest(request, state.uiLocale));
    const [mark, link, help] = may === undefined
      ? ["↳ ", following.newTask, following.newTaskHelp]
      : ["", `↪ ${following.followUp}`, following.followUpHelp];
    setText(this.following, `${mark}${line}`);
    setAttr(this.following, "title", request);
    setText(this.newTask, link);
    setAttr(this.newTask, "title", help);
    for (const part of [this.following, this.newTask]) setShown(part, line !== "");
    this.updateGoOn(state);
  }

  private updateGoOn(state: OverlayState): void {
    // Typed words are a request of their own, which Resume would leave out.
    this.goOn.update(state.draft.trim() === "" ? resumeStopped(state) : [], NO_KEY_LABELS);
  }

  private updateInput(state: OverlayState, labels: KeyLabels): void {
    this.updateFollowing(state);
    const takes = takesRequest(state.phase);
    const steers = takesSteering(state);
    this.updateSteering(state);
    const cloud = blocksDictation(state.liveVoice);
    const voice = this.voice.available && !cloud;
    this.updatePlaceholder(state, cloud ? cloudPlaceholder(state) : placeholder(state, voice, this.dictates(state)));
    const typing = takes || steers;
    if (this.input.disabled === typing) this.input.disabled = !typing;
    const runs = typing && canSend(state);
    if (this.run.disabled === runs) this.run.disabled = !runs;
    this.updateHeard(state, typing);
    this.updateModes(state, steers, labels);
    this.updateHelp(state);
    this.updateMic(state, labels);
    this.updateMain(state);
    const t = textIn(state.uiLocale).onboarding;
    const demo = isDemoActive(state);
    setText(this.demoBannerText, state.demoForced ? t.demoForcedBanner : t.demoSavedBanner);
    setText(this.demoSwitch, t.switchRealModel);
    setShown(this.demoSwitch, !state.demoForced);
    setShown(this.demoBanner, demo && !isRunning(state.phase) && state.phase !== "confirm");
    this.updateSetupBanner(state, t);
    this.updateKeyTrouble(state);
    this.fillStarters(state.uiLocale);
    this.updateStarters(state);
    const note = voiceLine(state, this.voice, labels);
    setText(this.voiceNote, note);
    setShown(this.voiceNote, note !== "");
    if (this.input.value !== state.draft) this.setInput(state.draft);
  }

  private updatePlaceholder(state: OverlayState, hint: string): void {
    setAttr(this.input, "placeholder", this.firstUse.now ? withExample(state, hint) : hint);
    // Why there is no microphone beside it.
    setAttr(this.input, "title", this.voice.available || !this.voice.reason ? null : this.voice.reason);
  }

  private updateHeard(state: OverlayState, typing: boolean): void {
    const words = wordsSaid(state);
    const inBox = words !== "" && typing && state.draft === "";
    setText(this.heard, inBox ? words : "");
    setShown(this.heard, inBox);
    setAttr(this.input, "data-under", inBox ? "true" : null);
    if (inBox) this.heard.scrollTop = this.heard.scrollHeight;
    setText(this.saying, fill(barText(state).saying, { words }));
    setShown(this.saying, words !== "" && !inBox);
    setShown(this.askRow, !guideFinished(state));
  }

  /** The scripted task of Demo, before the first task and over an empty box. */
  private updateStarters(state: OverlayState): void {
    const untouched = state.draft.trim() === "" && state.turns.length === 0 && state.request === "";
    setShown(this.starters, isDemoActive(state) && this.firstUse.now && state.phase === "prompt" && untouched && state.drawer === null);
  }

  private pressMic(emit: Emit): void {
    const intent = this.last && micIntent(this.last);
    if (intent) emit(intent);
  }

  private dictates(state: OverlayState): boolean {
    return dictates(state, this.voice);
  }

  /** The one button that starts and stops listening, with the voice picked in Settings. */
  private updateMic(state: OverlayState, labels: KeyLabels): void {
    setText(this.listeningSaid, this.dictates(state) ? barText(state).mic.listens : "");
    this.updateRunsNote(state);
    const on = voiceActive(state) ? "cloud" : this.dictates(state) ? "dictation" : null;
    const usable = micIntent(state) !== null && (on === "cloud" || picksCloud(state) || this.voice.available);
    if (this.mic.disabled === usable) this.mic.disabled = !usable;
    setAttr(this.mic, "title", on === null ? this.talkTitle(state) : this.stopTitle(state, on));
    setAttr(this.mic, "aria-pressed", String(on !== null));
    setAttr(this.mic, "data-on", on);
    this.nameMic(state, on !== null, labels);
  }

  /** Not where the words wait in the box: the end of a sentence begun before, and those the line below tells of. */
  private updateRunsNote(state: OverlayState): void {
    const runs = this.dictates(state) && !state.midSentence && !this.voice.held ? barText(state).mic.runs : "";
    setText(this.runsNote, runs);
    setAttr(this.runsNote, "title", runs);
  }

  private nameMic(state: OverlayState, on: boolean, labels: KeyLabels): void {
    const { mic } = barText(state);
    setChip(this.mic, on ? mic.on : mic.off, this.mic.disabled ? "" : labels.mic);
  }

  /** One main button: the microphone over an empty box, Run over words. A microphone that is on never hides. */
  private updateMain(state: OverlayState): void {
    const words = state.draft.trim() !== "";
    const wanted = takesDictation(state) || this.mic.getAttribute("aria-pressed") === "true"; // also while it connects again
    const mic = !this.mic.disabled && (!words || wanted);
    setShown(this.mic, mic);
    setShown(this.run, words || (this.mic.disabled && !isRunning(state.phase)));
  }

  private stopTitle(state: OverlayState, on: "cloud" | "dictation"): string {
    const { name } = this.voice;
    const { mic } = barText(state);
    return on === "cloud" || name === undefined ? mic.on : fill(mic.onNamed, { name });
  }

  /** What a click on the mic would start. */
  private talkTitle(state: OverlayState): string {
    const { source } = talksThrough(state);
    const { mic } = barText(state);
    return source === "dictation" ? mic.start : fill(mic.talk, { goes: speechGoes(CLOUD_SOURCES[source], state.uiLocale) });
  }

  private updateSteering(state: OverlayState): void {
    const note = steerNote(state);
    setText(this.steerNote, note);
    setShown(this.steerNote, note !== "");
  }

  private updateTurns(state: OverlayState): void {
    setShown(this.turns, state.turns.length > 0);
    if (state.turns.length !== this.shownTurns || state.uiLocale !== this.turnsLocale) {
      this.shownTurns = state.turns.length;
      this.turnsLocale = state.uiLocale;
      this.turns.replaceChildren(
        ...state.turns.map((turn, i) => {
          const more = el("button", { type: "button", class: "turn-more", "data-part": "turn-more", "aria-expanded": "false" });
          more.addEventListener("click", () => {
            if (this.unfolded.has(i)) this.unfolded.delete(i);
            else this.unfolded.add(i);
            if (this.last !== null) this.foldTurns(this.last);
            this.seenParts.relook();
          });
          this.more[i] = more;
          return el("li", {}, [
            el("span", { class: "turn-request", "data-part": "turn-request" }, [shownRequest(turn.request, state.uiLocale)]),
            el("span", { class: "turn-summary" }, [ownWords(wordsOf(turn, "summary", state.uiLocale), state.uiLocale)]),
          ]);
        }),
      );
      this.more.length = state.turns.length;
    }
    this.foldTurns(state);
  }

  /**
   * While a question is open, each request in the history is folded to two lines, so the question below stays near
   * the top; a "Show all" under a request that does not fit unfolds it. The question itself is never folded.
   */
  private foldTurns(state: OverlayState): void {
    const asking = state.phase === "confirm" && state.confirm !== null;
    const id = asking ? (state.confirm?.id ?? "") : "";
    if (id !== this.unfoldedFor) {
      this.unfolded.clear();
      this.unfoldedFor = id;
    }
    const { ask } = barText(state);
    let measure = false;
    [...this.turns.children].forEach((row, i) => {
      const request = row.querySelector<HTMLElement>(".turn-request");
      const more = this.more[i];
      if (request === null || more === undefined) return;
      const open = this.unfolded.has(i);
      const folded = asking && !open;
      if (folded && request.getAttribute("data-folded") === null) measure = true;
      setAttr(request, "data-folded", folded ? "true" : null);
      setAttr(more, "aria-expanded", String(open));
      setText(more, open ? ask.showLess : ask.showAll);
      // In the page only while it has something to unfold, so the row reads as it did when there is nothing to fold.
      if (asking && (open || request.getAttribute("data-overflows") === "true")) {
        if (more.parentNode !== row) request.after(more);
      } else if (more.parentNode !== null) more.remove();
    });
    if (measure) this.seeing.later(() => this.measureFolds());
  }

  /** Marks which folded requests are cut off, once laid out, so only those offer "Show all". */
  private measureFolds(): void {
    for (const request of this.turns.querySelectorAll<HTMLElement>(".turn-request[data-folded]")) {
      setAttr(request, "data-overflows", request.scrollHeight > request.clientHeight + 1 ? "true" : null);
    }
    if (this.last !== null) this.foldTurns(this.last);
    this.askButtons.look();
  }

  /** Pause and Stop stay in view however far the panel scrolls. */
  private placeHead(running: boolean): void {
    if ((this.nowHead.parentNode === this.node) === running) return;
    if (running) this.body.before(this.nowHead);
    else this.now.prepend(this.nowHead);
  }

  private updateNow(state: OverlayState, labels: KeyLabels): void {
    const shown = state.request !== "" || state.phase === "failed";
    setShown(this.now, shown);
    setShown(this.askFoot, shown);
    const running = isRunning(state.phase);
    this.placeHead(running);
    if (!shown) return;
    setText(this.request, inSentenceCase(state.request));
    setAttr(this.request, "title", this.request.textContent);
    setText(this.elapsed, state.request === "" ? "" : elapsed(state.elapsedMs));
    const sharing = sharingLabel(state);
    setText(this.sharing, sharing);
    setAttr(this.sharing, "title", sharing);
    setShown(this.sharing, sharing !== "");
    const model = taskModelLabel(state);
    setText(this.model, model.text);
    setAttr(this.model, "title", model.title || null);
    setAttr(this.model, "data-brain", String(state.taskModel?.brain === true));
    setShown(this.model, model.text !== "");
    const controls = running ? [...(state.phase === "paused" || guideFinished(state) ? [] : pauseWith(own(state, "pause"))), own(state, "stop")] : [];
    this.nowButtons.update(controls, labels);
    const stopKeyText = stopKey(state);
    setText(this.keys, stopKeyText);
    setAttr(this.keys, "title", stopKeyText || null);
    this.updateSteps(state);
    this.updateAsk(state, labels);
    this.updateResult(state, labels);
  }

  /**
   * Rows are added as steps come; earlier rows are kept, never drawn again. A new instruction the agent read shows
   * among them, after the steps that came before it.
   */
  private updateSteps(state: OverlayState): void {
    const rows = this.steps.children;
    const lines = stepLines(state);
    while (rows.length > lines.length) rows[rows.length - 1]?.remove();
    lines.forEach((line, i) => {
      let row = rows[i];
      if (row === undefined) {
        row = el("li");
        this.steps.append(row);
      }
      setText(row, line.title);
      const how = stepState(state, line.step);
      setAttr(row, "data-state", how);
      setAttr(row, "aria-current", how === "current" ? "step" : null);
      setAttr(row, "data-dry", line.dry ? barText(state).dryStep : null);
      setAttr(row, "data-kind", line.step === null ? "instruction" : null);
    });
    setShown(this.steps, lines.length > 0);
    this.foldSteps(state);
  }

  /**
   * While a question is open, the steps are folded to the last one, so the question opens near the top of the panel
   * instead of under them; "Show all N steps" unfolds them. Nothing is scrolled, and what counts as seen is unchanged.
   */
  private foldSteps(state: OverlayState): void {
    const id = state.phase === "confirm" ? (state.confirm?.id ?? "") : "";
    const rows = [...this.steps.children] as HTMLElement[];
    const foldable = id !== "" && rows.length > 1;
    const open = foldable && this.stepsUnfoldedFor === id;
    rows.forEach((row, i) => setShown(row, !foldable || open || i === rows.length - 1));
    setShown(this.stepsMore, foldable);
    const { ask } = barText(state);
    setText(this.stepsMore, open ? ask.showLess : counted(ask.allSteps, rows.length, state.uiLocale));
    setAttr(this.stepsMore, "aria-expanded", String(open));
  }

  private updateAsk(state: OverlayState, labels: KeyLabels): void {
    let text = "";
    let buttons: ButtonSpec[] = [];
    if (state.phase === "confirm") {
      text = questionOf(state);
      buttons = answerButtons(state);
    } else if (state.phase === "paused") {
      text = pausedLine(state);
      buttons = state.resumable ? [own(state, "resume")] : [];
    } else if (state.phase === "guiding") {
      text = [guideTitle(state), guideMeta(state)].filter((part) => part !== "").join(" · ");
      buttons = [guideButton(state)];
    }
    setShown(this.ask, text !== "");
    setText(this.question, text);
    this.updateConfirmParts(state);
    this.askButtons.update(buttons, labels);
    this.updateScrollHint();
  }

  /**
   * While Allow is withheld only because parts of a question have not been in view, says to scroll and offers
   * "Show the rest"; never while Allow is offered, before the parts were first looked for, or on a page that cannot
   * be seen.
   */
  private updateScrollHint(): void {
    const state = this.last;
    const confirm = state?.phase === "confirm" ? state.confirm : null;
    const withheld =
      state !== null &&
      confirm !== null &&
      drawnInFull(confirm) &&
      !canAllow(state) &&
      partsToSee(confirm).some((part) => !confirm.seen.includes(part));
    // Not while every part not yet seen is in view and only waiting out SEEN_AFTER_MS: there is nothing to scroll to.
    const shown =
      withheld && this.seenParts.hasLooked(confirm.id) && this.seeing.hidden?.() !== true && !this.seenParts.onlyWaiting();
    // Nothing about scrolling is left to read once Allow is offered or the question has gone.
    if (!withheld || confirm.id !== this.scrollHintSaidFor) {
      setText(this.scrollHintSaid, "");
      this.scrollHintSaidFor = withheld ? confirm.id : "";
      this.showRestFocusLentFor = "";
    }
    if (!shown) {
      if (this.scrollHint.parentNode !== null) {
        const focused = this.scrollHint.contains(this.node.ownerDocument.activeElement);
        this.scrollHint.remove();
        // Not left on the page, and not moved to an answer button: a second Enter must not answer. preventScroll, as
        // a scroll would change what is in view.
        if (focused) this.question.focus({ preventScroll: true });
        this.showRestFocusLentFor = focused && withheld ? confirm.id : "";
      }
      return;
    }
    const delta = this.towardUnseen();
    const { ask } = barText(state);
    // A question without a picture has its allow button there, greyed out; one with a picture draws it only once seen.
    const hint = confirm.picture === "none" ? ask.turnOn : ask.scroll;
    const words = fill(hint[delta < 0 ? "up" : delta > 0 ? "down" : "any"], { allow: wordsOf(confirm, "allow", state.uiLocale) || ask.allow });
    setText(this.scrollHintText, words);
    setText(this.scrollHintSaid, words);
    if (this.scrollHint.parentNode !== this.askFoot) {
      this.askFoot.insertBefore(this.scrollHint, this.askButtons.node);
      if (this.showRestFocusLentFor === confirm.id && this.node.ownerDocument.activeElement === this.question) {
        this.showRest.focus({ preventScroll: true });
      }
      this.showRestFocusLentFor = "";
    }
    // Disabled only when nothing can be scrolled towards a part not yet seen.
    if (this.showRest.disabled !== (delta === 0)) this.showRest.disabled = delta === 0;
  }

  private towardUnseen(): number {
    const { scrollTop, scrollHeight, clientHeight } = this.body;
    return this.seenParts.towardUnseen({ up: scrollTop, down: Math.max(0, scrollHeight - clientHeight - scrollTop) }, PAGE_OVERLAP);
  }

  /**
   * Scrolls the panel body towards the first part not yet seen, up or down, one visible page at most. What counts as
   * seen is still only what the visibility check finds in view after the scroll.
   */
  private showUnseen(): void {
    this.body.scrollTop += this.towardUnseen();
  }

  /** The parts only a question has: who asks, its picture, the text in the area and the assistant's words. */
  private updateConfirmParts(state: OverlayState): void {
    const confirm = state.phase === "confirm" ? state.confirm : null;
    this.questionBlock.labelShown(confirm !== null);
    setAttr(this.ask, "data-picture", confirm === null || confirm.picture === "none" ? null : confirm.picture);
    const { ask } = barText(state);
    this.questionBlock.labelled(ask.from);
    this.screenText.labelled(ask.screenText);
    this.target.labelled(ask.target);
    setText(this.pictureMissing, ask.pictureMissing);
    setText(this.showRest, ask.showRest);
    this.askPreview.update(confirmPreview(state), confirm?.id ?? "", ask.pictureAlt);
    setShown(this.pictureMissing, confirm?.picture === "missing");
    const lines = confirm?.screenText ?? [];
    const list = this.screenText.body;
    if (JSON.stringify(lines) !== JSON.stringify([...list.children].map((item) => item.textContent))) {
      // textContent only: what was read from a window is shown as it is, never taken as markup.
      list.replaceChildren(
        ...lines.map((line) => {
          const item = el("li");
          item.textContent = line;
          return item;
        }),
      );
    }
    setShown(this.screenText.node, lines.length > 0);
    const target = confirm?.target ?? null;
    setText(this.target.body, target === null ? "" : `\u201c${target}\u201d`);
    setShown(this.target.node, target !== null);
    this.watchSeen(state);
  }

  /** Watches for the parts of a question the person has not yet had in view, once its picture, if any, is drawn. */
  private watchSeen(state: OverlayState): void {
    const confirm = state.phase === "confirm" ? state.confirm : null;
    if (confirm === null || !drawnInFull(confirm)) return this.seenParts.forget();
    const nodes: Record<AskPart, HTMLElement> = { picture: this.askPreview.drawn(), question: this.question, screenText: this.screenText.node };
    const unseen = partsToSee(confirm).filter((part) => !confirm.seen.includes(part));
    this.seenParts.watch(confirm.id, unseen.map((part) => [part, nodes[part]]));
  }

  private updateResult(state: OverlayState, labels: KeyLabels): void {
    const finished = endingOf(state) !== null;
    setShown(this.result, finished);
    markOutcome(this.result, state);
    setText(this.answer, finished ? messageWords(state) : "");
    setText(this.detail, state.phase === "failed" ? detailWords(state) : "");
    setShown(this.detail, state.phase === "failed" && state.detail !== "");
    const recovery = recoveryForFailure(state, textIn(state.uiLocale).onboarding);
    const hint = recovery === null ? "" : recovery.hint;
    setText(this.recoveryHint, hint);
    setShown(this.recoveryHint, hint !== "");
    this.resultButtons.update(resultButtons(state), labels);
  }
}

/**
 * A press on Stop whose button this draw took away stops the task: the browser drops the rest of that press. One on
 * Pause, when the press itself had paused the task as your hand on the mouse, still counts as Pause.
 */
function finishPress(aim: Aim, state: OverlayState, emit: Emit): void {
  // After this draw, so the state it changes is not drawn over by this one.
  const lost = aim.lost();
  if (lost === "stop" && isRunning(state.phase)) queueMicrotask(() => emit({ type: "stop" }));
  if (lost === "pause" && state.phase === "paused") queueMicrotask(() => emit({ type: "pause" }));
}

/**
 * Draws the overlay for a state. All behaviour lives in the reducer; this only shows it. `keys` is read on every draw;
 * `voice` says whether speech recognition works here, read on every draw: without it the mic is greyed out, its
 * tooltip says why, and listening that stopped on its own says so under the input. `true` or `false` is a fixed answer.
 */
export function createView(
  root: HTMLElement,
  emit: Emit,
  keys: () => KeyLabels,
  voice: boolean | VoiceInfo,
  readHistory: ReadHistory,
  seeing: Seeing = PAGE_SEEING,
  openRepository?: () => Promise<void>,
  saveConfirmation?: SaveConfirmation,
  onConfirmSheet?: SheetOpenChange,
): Show {
  const stars = starPrompt(openRepository);
  const firstUse = new FirstUse(localStorage);
  const info: VoiceInfo = typeof voice === "boolean" ? { available: voice } : voice;
  let pill: Pill | null = null;
  let panel: Panel | null = null;
  let focused = false;
  const aim = new Aim(root, () => seeing.now(), (ms, run) => seeing.after(ms, run));
  const put = (node: HTMLElement): void => {
    if (root.firstChild === node) return;
    const swaps = root.firstChild !== null;
    if (swaps) aim.swapped();
    root.toggleAttribute("data-swapped", swaps); // the bar does not come in again
    root.replaceChildren(node);
  };

  return (state) => {
    setAttr(root, "lang", state.uiLocale);
    stars.update(state);
    firstUse.update(state);
    if (root.dataset["phase"] !== state.phase) root.dataset["phase"] = state.phase;
    if (state.phase === "idle") {
      if (root.firstChild !== null) root.replaceChildren();
      pill?.closeConfirm();
      panel?.closeConfirm();
      panel?.dropPreview();
      focused = false;
      return;
    }
    if (state.phase === "prompt" || state.view === "panel") {
      panel ??= new Panel(emit, info, readHistory, seeing, aim, stars.node, firstUse, saveConfirmation, onConfirmSheet);
      pill?.closeConfirm();
      put(panel.node);
      panel.update(state, keys());
      if (state.focused && !focused) panel.focus();
    } else {
      pill ??= new Pill(emit, info, aim, root, saveConfirmation, onConfirmSheet);
      panel?.closeConfirm();
      put(pill.node);
      pill.update(state, keys());
      panel?.dropPreview();
    }
    focused = state.focused;
    finishPress(aim, state, emit);
  };
}
