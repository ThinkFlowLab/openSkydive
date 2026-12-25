import { starPrompt } from "./starPrompt";
import { Aim } from "./aim";
import { el, setAttr, setShown, setText } from "./dom";
import { HistoryDrawer, type ReadHistory } from "./historyDrawer";
import { FirstUse } from "./firstUse";
import { icon, type IconName } from "./icons";
import { alertText, elapsed, heardWords, inSentenceCase } from "../core/format";
import {
  asksInPanel,
  awaitsInvite,
  blocksDictation,
  canAllow,
  canRunForReal,
  replaceableVoiceRequest,
  drawnInFull,
  followedUp,
  partsToSee,
  type AskPart,
  guideComplete,
  handsPause,
  guideFinished,
  HANDS_BUSY,
  hasSetupGaps,
  isDemoActive,
  isRunning,
  offersKeepListening,
  PICK_APP,
  PICTURE_MAX_SIDE,
  takesDictation,
  talksThrough,
  voiceActive,
  takesRequest,
  takesSteering,
  taskMode,
  voiceLink,
  type LiveVoice,
  type VoiceLink,
  type OverlayState,
  type Phase,
} from "../core/overlayState";
import type { Intent } from "../core/intent";
import { isPreviewDataUrl, type OverlayMode, type VoiceProvider, type VoiceState } from "../core/protocol";
import { micIntent } from "../core/shortcutRouter";
import { forInputMethod, NO_KEY_LABELS, type KeyLabels } from "../core/shortcuts";
import { onboardingCopy, type OnboardingCopy, type UiLocale } from "../core/uiLocale";
import { MODES, modeInfo } from "./modes";
import { picturesSeen, TalkLine } from "./talkLine";
import { billedTo, CLOUD_SOURCES, speechGoes } from "./voiceChecklist";
import { VOICE_UNAVAILABLE, type VoiceInfo } from "./voice";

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
  /** What it does, said on hover. */
  help?: string;
  /** Greyed out: it keeps its place and does nothing. */
  off?: boolean;
  /** A microphone, and whether it is on. */
  listens?: boolean;
  /** It takes a pointer's click however short it has been there (`Aim`). */
  atOnce?: true;
}

const EXPAND: ButtonSpec = { label: "Expand", intent: { type: "open" }, icon: "expand", key: "toggle", help: "Shows the result, and takes what you ask next." };
/** Without its key, which would only crowd the pill of a task that runs. */
const SHOW_STEPS: ButtonSpec = { label: "Show steps", intent: { type: "open" }, icon: "expand", help: "What was done so far, and a box to change the task." };
const UNFOLD: ButtonSpec = { label: "Show Follow up", intent: { type: "unfold" }, icon: "expand", help: "Lets you go on from the stopped task." };
const PAUSE: ButtonSpec = { label: "Pause", intent: { type: "pause" }, icon: "pause", key: "pause", help: "Holds the task until you resume it." };
/** Pause while the task is paused already, often by the hand on its way to press it: Resume never takes its place. */
const PAUSED: ButtonSpec = { ...PAUSE, off: true };
const STOP: ButtonSpec = { label: "Stop", intent: { type: "stop" }, key: "stop", atOnce: true, help: "Ends the task at once. Its key works in any app." };
const RESUME: ButtonSpec = { label: "Resume", intent: { type: "resume" }, primary: true, key: "pause", help: "Goes on from where it paused." };
const DISMISS: ButtonSpec = { label: "Dismiss", intent: { type: "dismiss" }, icon: "dismiss", help: "Closes this. A finished task stays in History." };
const RETRY: ButtonSpec = { label: "Retry", intent: { type: "retry" }, key: "rerun", help: "Runs the same request again." };
const RUN_FOR_REAL: ButtonSpec = { label: "Run it for real", intent: { type: "runForReal" }, primary: true, help: "Does the same request in Act mode." };
const FOLLOW_UP: ButtonSpec = { label: "Follow up", intent: { type: "open" }, key: "toggle", help: "Ask for more. It remembers this task." };
/** No key: the shortcut opens the bar for a new request. */
const FOLLOW_UP_STOPPED: ButtonSpec = { label: "Follow up", intent: { type: "open", followUp: true }, help: "Go on from the stopped task." };

// Translate only built-in controls. Confirmation wording supplied by the agent stays intact.
const ruButtons = new Map<ButtonSpec, [label: string, help: string]>([
  [PAUSE, ["Пауза", "Останавливает задачу до нажатия «Продолжить»."]], [PAUSED, ["Пауза", "Задача на паузе."]],
  [STOP, ["Стоп", "Заканчивает задачу сразу. Клавиша работает в любом приложении."]],
  [RESUME, ["Продолжить", "Продолжает с места паузы."]], [DISMISS, ["Убрать", "Закрывает это. Завершённая задача остаётся в Истории."]],
  [RETRY, ["Повторить", "Выполняет тот же запрос снова."]], [RUN_FOR_REAL, ["Выполнить по-настоящему", "Делает тот же запрос в режиме Действия."]],
  [FOLLOW_UP, ["Продолжить разговор", "Спросите ещё. Он помнит эту задачу."]],
  [FOLLOW_UP_STOPPED, ["Продолжить разговор", "Идти дальше от остановленной задачи."]],
  [EXPAND, ["Развернуть", "Показывает результат и принимает следующее указание."]],
  [SHOW_STEPS, ["Показать шаги", "Что уже сделано, и поле для изменения задачи."]],
  [UNFOLD, ["Показать продолжение", "Позволяет идти дальше от остановленной задачи."]],
]);
const zhButtons = new Map<ButtonSpec, [label: string, help: string]>([
  [PAUSE, ["暂停", "暂停任务，直到你点击继续。"]], [PAUSED, ["暂停", "任务已暂停。"]], [STOP, ["停止", "立即结束任务，快捷键在任何应用中都有效。"]],
  [RESUME, ["继续", "从暂停处继续。"]], [DISMISS, ["关闭", "关闭提示，已完成的任务保留在历史中。"]], [RETRY, ["重试", "再次执行同一请求。"]],
  [RUN_FOR_REAL, ["实际执行", "在前台执行模式下执行同一请求。"]], [FOLLOW_UP, ["追问", "继续提出要求，会记住此任务。"]],
  [FOLLOW_UP_STOPPED, ["追问", "从已停止的任务继续。"]], [EXPAND, ["展开", "查看结果并提出后续要求。"]],
  [SHOW_STEPS, ["查看步骤", "查看已完成的步骤，并可修改任务。"]], [UNFOLD, ["显示追问", "可从已停止的任务继续。"]],
]);

function localizedButtons(buttons: ButtonSpec[], locale: UiLocale): ButtonSpec[] {
  const table = locale === "zh-CN" ? zhButtons : locale === "ru" ? ruButtons : undefined;
  if (table === undefined) return buttons;
  return buttons.map((spec) => {
    const hit = table.get(spec);
    return hit === undefined ? spec : { ...spec, label: hit[0], help: hit[1] };
  });
}

interface FailureRecovery {
  button: ButtonSpec;
  hint: string;
}

/**
 * Maps a task failure to the most direct recovery destination and neutral hint, considering both error keywords and
 * whether the failure happened before any desktop step ran (e.g., raw Gemini 404 before step 1), without assuming
 * every 404 is a wrong model name.
 */
function recoveryForFailure(state: OverlayState, t: OnboardingCopy): FailureRecovery | null {
  if (state.phase !== "failed") return null;
  if (state.message === PICK_APP) {
    return { button: { label: t.openPrivacy, intent: { type: "openPane", pane: "privacy" } }, hint: t.recoveryPrivacyHint };
  }
  const text = `${state.message} ${state.detail}`;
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
  if (modelLike || preStepHttp) {
    return { button: { label: t.openModels, intent: { type: "openPane", pane: "models" } }, hint: t.recoveryModelsHint };
  }
  return null;
}

/** One-line control reminder that matches the effective mode and pauseOnInput setting. */
function quickTipsText(mode: OverlayMode, pauseOnInput: boolean, t: OnboardingCopy): string {
  if (!pauseOnInput) return t.quickTipsBase;
  if (mode === "act") return `${t.quickTipsBase} · ${t.quickTipsActPause}`;
  if (mode === "background") return `${t.quickTipsBase} · ${t.quickTipsBgPause}`;
  return t.quickTipsBase;
}

type Help = [name: string, does: string];
/** What the panel's buttons are called and do. `change` is Run while a task runs. */
const PANEL_HELP: Record<UiLocale, Record<"history" | "settings" | "collapse" | "keep" | "change", Help>> = {
  en: {
    history: ["History", "Your finished tasks. Open one to see it or run it again."],
    settings: ["Settings", "Models, voice, privacy and shortcuts."],
    collapse: ["Collapse", "Puts the panel away. The same keys open it again."],
    keep: ["Keep listening", "Listens again after each task, and runs what you say."],
    change: ["Change", "Gives the running task your change."],
  },
  "zh-CN": {
    history: ["历史", "已完成的任务，可再次查看或执行。"],
    settings: ["设置", "模型、语音、隐私和快捷键。"],
    collapse: ["收起", "收起面板，同一快捷键可再次打开。"],
    keep: ["持续听写", "每个任务结束后继续听写，并执行你说的内容。"],
    change: ["修改", "把新指令交给正在执行的任务。"],
  },
  ru: {
    history: ["История", "Ваши выполненные задачи. Откройте, чтобы посмотреть или повторить."],
    settings: ["Настройки", "Модели, голос, конфиденциальность и горячие клавиши."],
    collapse: ["Свернуть", "Убирает панель; те же клавиши открывают её снова."],
    keep: ["Слушать дальше", "После каждой задачи слушает снова и выполняет сказанное."],
    change: ["Изменить", "Передаёт идущей задаче ваше новое указание."],
  },
};

const TONES: Record<Phase, Tone> = {
  idle: "blue",
  prompt: "blue",
  thinking: "blue",
  working: "blue",
  guiding: "amber",
  paused: "amber",
  confirm: "amber",
  undone: "amber",
  done: "green",
  failed: "red",
  stopped: "grey",
};

const STATUS_ZH: Record<Phase, string> = {
  idle: "", prompt: "准备就绪", thinking: "思考中", working: "执行中", guiding: "引导中",
  paused: "已暂停", confirm: "等待确认", undone: "已撤销", done: "已完成", failed: "失败", stopped: "已停止",
};

const STATUS_RU: Record<Phase, string> = {
  idle: "", prompt: "Готова", thinking: "Думает", working: "Работает", guiding: "Подсказка",
  paused: "Пауза", confirm: "Ждёт вас", undone: "Отменено", done: "Готово", failed: "Ошибка", stopped: "Остановлено",
};

const STATUS: Record<Phase, string> = {
  idle: "",
  prompt: "Ready",
  thinking: "Thinking",
  working: "Working",
  guiding: "Guide",
  paused: "Paused",
  confirm: "Waiting for you",
  undone: "Undone",
  done: "Done",
  failed: "Failed",
  stopped: "Stopped",
};

/** Puts a key cap on a button, changes it, or takes it off; hidden from screen readers, which read the label. */
function setHint(button: HTMLElement, hint: string): void {
  let cap = button.querySelector("kbd");
  if (hint === "") return void cap?.remove();
  if (cap === null) {
    cap = el("kbd", { class: "key-hint", "aria-hidden": "true" });
    button.append(cap);
  }
  setText(cap, hint);
}

/** Names an icon button for a screen reader, and says on hover what it does. */
function setHelp(button: HTMLElement, name: string, does: string): void {
  setAttr(button, "aria-label", name);
  setAttr(button, "title", `${name}: ${does}`);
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
  setAttr(button, "data-pauses", type === "pause" && !button.disabled ? "true" : null);
  setAttr(button, "data-aside", spec.listens !== undefined || type === "stop" || type === "dismiss" ? "true" : null);
}

function buttonFor(spec: ButtonSpec, emit: Emit, hint: string): HTMLButtonElement {
  const attrs: Record<string, string> = { type: "button", class: spec.primary === true ? "btn primary" : "btn" };
  if (spec.icon !== undefined) attrs["aria-label"] = spec.label;
  // The label of an answer can be a whole sentence: the button cuts it, and shows all of it on hover.
  if (spec.answers !== undefined) attrs["title"] = spec.label;
  else if (spec.help !== undefined) attrs["title"] = `${spec.label}: ${spec.help}`;
  const button = el("button", attrs, [spec.icon === undefined ? el("span", { class: "btn-label" }, [spec.label]) : icon(spec.icon)]);
  if (spec.icon !== undefined) button.classList.add("icon");
  setHint(button, hint);
  button.disabled = spec.off === true;
  markButton(button, spec);
  button.addEventListener("click", () => emit(spec.intent));
  return button;
}

/** A button in the page: `spot` is what decides where in its row it is, and `since` when it came there. */
interface PlacedButton {
  key: string;
  node: HTMLButtonElement;
  spot: string;
  since: number;
}

/**
 * A row of buttons. A button that stays keeps its element, so a press on it is not lost when others come or go, and
 * one that comes or moves takes no pointer's click until it could have been aimed at (`Aim`).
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
    const keys = specs.map((spec) => JSON.stringify([spec, hintOf(spec, labels)]));
    if (keys.join() === before.map(({ key }) => key).join()) return;
    const spots = this.spots(specs, labels);
    const since = spots.map((spot) => before.find((button) => button.spot === spot)?.since ?? this.aim.now());
    this.placed = specs.map((spec, i) => {
      const key = keys[i] as string;
      const now = { spot: spots[i] as string, since: since[i] as number };
      const kept = before.find((button) => button.key === key);
      return kept === undefined ? this.draw(spec, key, hintOf(spec, labels), now) : Object.assign(kept, now);
    });
    this.place(before);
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
  }

  /** Where each button is: it stays there while it and all between it and the fixed end stay the same. */
  private spots(specs: ButtonSpec[], labels: KeyLabels): string[] {
    const shown = specs.map((spec) => [spec.label, hintOf(spec, labels), spec.answers]);
    return shown.map((_, i) => JSON.stringify(this.fixed === "right" ? shown.slice(i) : shown.slice(0, i + 1)));
  }

  private draw(spec: ButtonSpec, key: string, hint: string, now: Pick<PlacedButton, "spot" | "since">): PlacedButton {
    const send: Emit = (intent) => {
      if (this.aim.meantFor(button.since)) this.emit(intent);
    };
    const button: PlacedButton = { key, node: buttonFor(spec, send, hint), ...now };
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

const PREVIEW_ALT = "The area the clicks are limited to";
export const PICTURE_MISSING = "No picture of the area could be shown, so this cannot be allowed.";
export const OPEN_TO_REVIEW = "Open the panel to review";
const BRIDGE_LABEL = "openSkydive";
const SCREEN_TEXT_LABEL = "Text in the area, as read from your window";
const TARGET_LABEL = "The assistant describes it as";
type Way = "up" | "down" | "";

/** The scroll hint, naming the question's own allow button, which a picture question draws only once it was seen. */
export const scrollHint = (allow: string, way: Way): string =>
  `Scroll${way === "" ? "" : ` ${way}`} to see the whole question; ${allow} appears once you have.`;

const TURN_ON: Record<Way, string> = { down: "Scroll to the end", up: "Scroll up", "": "See the whole question" };
/** The same for a question without a picture, whose allow button is there, greyed out. */
export const turnOnHint = (allow: string, way: Way): string => `${TURN_ON[way]} to turn on ${allow}.`;
export const SHOW_REST = "Show the rest";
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

  update(source: string, id: string): void {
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
      const image = el("img", { alt: PREVIEW_ALT, "data-part": "preview", draggable: "false" });
      // A picture let go of since says nothing: only the one in the page now can be shown.
      image.addEventListener("load", () => this.image === image && this.report(id, fitsOnScreen(image)));
      image.addEventListener("error", () => this.image === image && this.report(id, false));
      image.setAttribute("src", source);
      this.node.replaceChildren(image);
      this.image = image;
      this.shown = key;
    }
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
    label: string,
    readonly body: HTMLElement,
  ) {
    this.label = el("span", { class: "ask-label" }, [label]);
    this.node = el("div", { class: `ask-block ${part}`, "data-part": part }, [this.label, body]);
  }

  labelShown(shown: boolean): void {
    setShown(this.label, shown);
  }
}

const firstLine = (text: string): string => text.split("\n")[0] ?? "";

function guideMeta(state: OverlayState): string {
  const guide = state.guide;
  if (guide === null) return "";
  return guide.total > 0 ? `Guide · ${guide.n} of ${guide.total}` : `Guide · step ${guide.n}`;
}

function isLastGuide(state: OverlayState): boolean {
  if (state.guide === null) return true;
  return guideComplete(state) && state.guideIndex >= state.guides.length - 1;
}

const guideButton = (state: OverlayState): ButtonSpec => ({
  label: isLastGuide(state) ? (state.uiLocale === "ru" ? "Готово" : "Done") : state.uiLocale === "ru" ? "Дальше" : "Next",
  intent: { type: "guideNext" },
  primary: true,
  help: state.uiLocale === "zh-CN" ? "这一步已完成，继续。" : state.uiLocale === "ru" ? "Этот шаг сделан — продолжайте." : "You did this one: go on.",
});

/** Allow works only when the question may be allowed now; one without a picture shows it greyed out until then. */
function answerButtons(state: OverlayState): ButtonSpec[] {
  const { confirm } = state;
  if (confirm === null) return [];
  const skip: ButtonSpec = { label: state.uiLocale === "zh-CN" ? "跳过" : state.uiLocale === "ru" ? "Пропустить" : "Skip", intent: { type: "answer", allow: false }, key: "skip", answers: confirm.id };
  const off = !canAllow(state);
  if (off && confirm.picture !== "none") return [skip];
  return [{ label: confirm.allow, intent: { type: "answer", allow: true }, primary: true, key: "allow", answers: confirm.id, off }, skip];
}

// ---- task model ----------------------------------------------------------------------------------

/** The realtime models that Settings offers, by how their names begin. */
const BRAIN_LABELS: [string, string][] = [
  ["gemini-", "Streaming · Gemini Live"],
  ["qwen3.8-omni", "Qwen Omni · realtime"],
];

/**
 * The small label of the model a task asks, so the person can tell a realtime model from their configured one: the
 * mode's name, or the model's own (the part after its maker), with the whole name on hover. Empty until the bridge says.
 */
export function taskModelLabel(state: Pick<OverlayState, "taskModel">): { text: string; title: string } {
  const chosen = state.taskModel;
  if (chosen === null) return { text: "", title: "" };
  const name = chosen.model.split("/").pop() ?? chosen.model;
  if (!chosen.brain) return { text: name, title: chosen.model };
  const label = BRAIN_LABELS.find(([start]) => name.startsWith(start))?.[1] ?? name;
  return { text: label, title: `${chosen.model}: a realtime model decides each step` };
}

// ---- cloud voice -------------------------------------------------------------------------------

export const CLOUD_ON = "Cloud voice on";
const NOT_LISTENING: Record<UiLocale, { deaf: string; why: string }> = {
  en: { deaf: "Not listening", why: "Not listening while this task runs. Show the steps to type a change." },
  "zh-CN": { deaf: "未在监听", why: "任务执行期间不监听。查看步骤后可输入修改。" },
  ru: { deaf: "Не слушает", why: "Не слушает, пока идёт задача. Покажите шаги, чтобы ввести изменение." },
};

/** What voice could not pass on, first on the open panel's line; the pill has it as its title. */
const lostWords = (state: OverlayState): string => state.voiceAlert && `${alertText(state.voiceAlert)}. `;

const openingLine = (provider: NonNullable<LiveVoice["opening"]>, waits: string): string => `Starting cloud voice with ${CLOUD_SOURCES[provider].maker}. ${waits}`.trimEnd();

const picturesToo = (state: OverlayState, provider: VoiceProvider): string => {
  const seen = picturesSeen(state, provider);
  return seen === "" ? "" : ` Pictures of ${seen} go too.`;
};

/** Why voice is offline, what was heard and done since, and what to do. */
function offlineLine({ phase, draft, liveVoice: { note, listening } }: OverlayState, failure: string): string {
  const said = note === "" || note === failure ? failure : `${failure} ${note}`;
  const review = takesRequest(phase) && draft ? " Review the text before pressing Run." : "";
  return `${said}${review} Settings → Models → Check setup.${listening ? " Mic on. Speak to retry." : ""}`;
}

/** The active destination and the provider's cost or budget reservation. */
export function cloudLine(state: OverlayState): string {
  const { liveVoice } = state;
  if (liveVoice.opening) return openingLine(liveVoice.opening, liveVoice.note);
  if (!liveVoice.on) return `${lostWords(state)}${liveVoice.note}`.trim();
  if (liveVoice.provider === "gpt-live") {
    const status = state.sharing.kind !== "all" ? "Turning off cloud voice for Private mode."
      : !liveVoice.listening ? "Waiting for microphone access."
      : liveVoice.connected ? "OpenAI receives all microphone audio."
      : `Microphone on. ${liveVoice.note || "Connecting to OpenAI…"}`;
    const budget = liveVoice.spentUsd > 0 ? ` $${liveVoice.spentUsd.toFixed(2)} reserved in your voice budget.` : "";
    return `GPT-Live · ${status}${budget}${picturesToo(state, liveVoice.provider)}`;
  }
  const spent = `$${liveVoice.spentUsd.toFixed(2)} so far`;
  const { provider = "gemini", note, failure } = liveVoice;
  const source = CLOUD_SOURCES[provider];
  if (failure !== undefined) {
    return `${lostWords(state)}${offlineLine(state, failure)} ${speechGoes(source)}${billedTo(source)}, ${spent}.${picturesToo(state, provider)}`;
  }
  const waits = note || "Please wait for microphone access. Allow it in System Settings if prompted.";
  if (!liveVoice.listening) return `${waits} ${speechGoes(source)}.${picturesToo(state, provider)}`;
  return `${lostWords(state)}${CLOUD_ON}: your microphone is on. ${speechGoes(source)}${billedTo(source)}, ${spent}.${picturesToo(state, provider)}${note && ` ${note}`}`;
}

const cloudBadge = (): HTMLElement => el("span", { class: "cloud-badge", "data-part": "cloud-badge" }, [CLOUD_ON]);

interface BadgeWords {
  on: string;
  starting: string;
  offline: string;
  link: Record<Exclude<VoiceLink, "open">, string>;
  unconnected: (name: string) => string;
  activity: Record<Exclude<VoiceState, "thinking">, string>;
  waiting: (name: string) => string;
  /** In the panel, which has room to say what the words are about. */
  inFull: (words: string) => string;
}

const BADGE: Record<UiLocale, BadgeWords> = {
  en: {
    on: CLOUD_ON,
    starting: "Starting voice…",
    offline: "Voice offline",
    link: { connecting: "Connecting…", reconnecting: "Reconnecting…" },
    unconnected: (name) => `Your microphone is on. ${name} is not connected.`,
    activity: { listening: "Listening", hearing: "Hearing you", speaking: "Speaking" },
    waiting: (name) => `Waiting for ${name || "a reply"}…`,
    inFull: (words) => `Cloud voice: ${words.charAt(0).toLowerCase()}${words.slice(1)}`,
  },
  "zh-CN": {
    on: "云端语音已开启",
    starting: "正在启动语音…",
    offline: "语音离线",
    link: { connecting: "正在连接…", reconnecting: "正在重新连接…" },
    unconnected: (name) => `麦克风已开启，${name} 未连接。`,
    activity: { listening: "正在听", hearing: "听到你说话", speaking: "正在说话" },
    waiting: (name) => `等待${name === "" ? "" : ` ${name} `}回复…`,
    inFull: (words) => `云端语音：${words}`,
  },
  ru: {
    on: "Облачный голос включён",
    starting: "Запускаю голос…",
    offline: "Голос не в сети",
    link: { connecting: "Соединяюсь…", reconnecting: "Переподключаюсь…" },
    unconnected: (name) => `Микрофон включён, но ${name} не подключён.`,
    activity: { listening: "Слушаю", hearing: "Слышу вас", speaking: "Говорю" },
    waiting: (name) => `Ожидаю${name === "" ? "" : ` ${name} `}ответа…`,
    inFull: (words) => `Облачный голос: ${words.charAt(0).toLowerCase()}${words.slice(1)}`,
  },
};

interface Badge {
  text: string;
  title: string;
  /** What the badge's colour shows. */
  voice: string | null;
}

function doing(provider: VoiceProvider, state: VoiceState, words: BadgeWords): string {
  if (state !== "thinking") return words.activity[state];
  return words.waiting(provider === "asr-chat" ? "" : CLOUD_SOURCES[provider].label);
}

/** `short`: on the pill, the badge leaves the room to the step's title. */
function badgeOf({ liveVoice, uiLocale }: OverlayState, short: boolean): Badge {
  const words = BADGE[uiLocale];
  const { provider = "gemini", activity, failure, listening } = liveVoice;
  const inFull = short ? (text: string): string => text : words.inFull;
  if (failure !== undefined) return { text: words.offline, title: failure, voice: "offline" };
  const link = voiceLink(liveVoice);
  if (!listening) return { text: words.starting, title: words.on, voice: null };
  if (provider === "gpt-live") return { text: "OpenAI · live mic", title: words.on, voice: null };
  if (link !== "open") return { text: inFull(words.link[link]), title: words.unconnected(CLOUD_SOURCES[provider].label), voice: "connecting" };
  if (activity === undefined) return { text: words.on, title: words.on, voice: null };
  return { text: inFull(doing(provider, activity.state, words)), title: words.on, voice: activity.state };
}

function updateBadge(badge: HTMLElement, state: OverlayState, short: boolean): void {
  const { liveVoice, phase } = state;
  const { text, title, voice } = badgeOf(state, short);
  setAttr(badge, "title", title);
  setAttr(badge, "data-voice", voice);
  // The microphone picks up speech, whether or not the provider gets it yet.
  setAttr(badge, "data-sound", (voice === "hearing" || voice === "connecting") && liveVoice.activity?.state === "hearing" ? "" : null);
  setText(badge, text);
  setShown(badge, phase !== "stopped" && (liveVoice.on || liveVoice.opening === "gpt-live"));
}

/** Where the pill has room for it: never beside a pause reason, a question or the click-through notice. */
const saysNotListening = (state: OverlayState): boolean =>
  (state.phase === "thinking" || state.phase === "working") && state.hands === null && state.handsNotice === "" && !voiceActive(state);

/** Pause, unless your mouse pauses the task before you reach it. Linux: a Wayland desktop does not tell of your mouse. */
const pauseWith = (state: OverlayState, pause: ButtonSpec): ButtonSpec[] =>
  handsPause(state) && document.documentElement.dataset["platform"] !== "linux" ? [] : [pause];

// ---- the pill ---------------------------------------------------------------------------------

// The reasons of the bridge's own voice holds, word for word (arbiter.py).
export const SPEAKING_HOLD = "Holding…";
export const VOICE_PAUSE = "Paused by voice";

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

const thinkingLine = (state: OverlayState): string => ["Thinking", lastAsked(state)].filter(Boolean).join(": ");

/** Why the task is paused. A hold by voice shows the words being heard, and then how to go on. */
function pausedLine(state: OverlayState): string {
  const { message, liveVoice: { activity } } = state;
  if (message === SPEAKING_HOLD) return orWordsSaid(state, message);
  // Until the sentence is decided, neither way to go on is certain.
  if (message !== VOICE_PAUSE || activity === undefined || activity.state === "thinking") return message;
  return orWordsSaid(state, activity.resumes ? "Paused. Say “continue” or press Resume" : "Paused. Repeat your change, or Resume");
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
  return state.shared === null || !isRunning(state.phase) ? "" : `Sharing: ${state.shared}`;
}

/** The pill's tag names the shared app unless the line has a tag of its own. */
function withSharing(line: PillLine, state: OverlayState): PillLine {
  return line.tag === "" ? { ...line, tag: sharingLabel(state) } : line;
}

function pillLine(state: OverlayState): PillLine {
  const line = phaseLine(state);
  // A failed restore is shown over everything, the bar may not take clicks; but a question keeps its title, the
  // notice going under it.
  if (state.handsNotice !== "") {
    return state.phase === "confirm" ? { ...line, meta: state.handsNotice } : { ...line, title: state.handsNotice, meta: "" };
  }
  // The pill cannot be clicked while the bar lets clicks through: it offers no buttons, only the stop key.
  if (state.hands !== null) return { title: HANDS_BUSY, meta: alertText(state.voiceAlert), tag: "", buttons: [] };
  // What voice could not pass on stays in sight for a few seconds; the line keeps its buttons (Resume, Stop).
  if (state.voiceAlert !== "") {
    return state.phase === "confirm" ? { ...line, meta: alertText(state.voiceAlert) } : { ...line, title: alertText(state.voiceAlert), meta: "" };
  }
  if (state.phase === "paused" && state.voiceNext !== null) {
    return { ...line, meta: state.uiLocale === "zh-CN" ? "新指令正在排队，展开面板查看" : state.uiLocale === "ru" ? "Новое указание в очереди. Разверните панель для вариантов." : "Request queued. Open the panel for options." };
  }
  // The panel says which one waits.
  if (guideFinished(state) && state.voiceNext !== null) return { ...line, meta: "Request waits for Done" };
  return line;
}

const questionOf = ({ confirm }: OverlayState): string => (confirm === null ? "" : confirm.question);

function phaseLine(state: OverlayState): PillLine {
  switch (state.phase) {
    case "idle":
    case "prompt":
    case "thinking":
      return { title: orWordsSaid(state, thinkingLine(state)), meta: "", tag: "", buttons: [SHOW_STEPS, ...pauseWith(state, PAUSE), STOP] };
    case "working":
      return {
        title: orWordsSaid(state, state.step?.title ?? "Working"),
        meta: "",
        tag: state.step?.dry === true ? (state.uiLocale === "ru" ? "Пробный" : "Dry run") : "",
        buttons: [SHOW_STEPS, ...pauseWith(state, PAUSE), STOP],
      };
    case "guiding":
      return { title: state.guide?.title ?? "", meta: guideMeta(state), tag: "", buttons: [guideButton(state), STOP] };
    case "paused":
      return { title: pausedLine(state), meta: "", tag: "", buttons: [...(state.resumable ? [RESUME] : []), SHOW_STEPS, ...pauseWith(state, PAUSED), STOP] };
    case "confirm":
      // One with a picture, or too long for the pill, is allowed in the panel only: the pill can show neither it nor its allow.
      if (asksInPanel(state)) return { title: OPEN_TO_REVIEW, meta: "", tag: "", buttons: [EXPAND, ...answerButtons(state).slice(-1), STOP] };
      return { title: questionOf(state), meta: "", tag: "", buttons: [...answerButtons(state), STOP] };
    case "undone":
      return { title: state.message, meta: "Undone", tag: "", buttons: [SHOW_STEPS, STOP] };
    case "done":
      return { title: firstLine(state.message), meta: "", tag: "", buttons: [...(canRunForReal(state) ? [RUN_FOR_REAL] : []), FOLLOW_UP, DISMISS] };
    case "failed":
      return { title: firstLine(state.message), meta: state.detail, tag: "", buttons: failedButtons(state) };
    case "stopped":
      return { title: state.message, meta: "", tag: "", buttons: stoppedButtons(state) };
  }
}

const HANDS_PAUSED = "Paused: you used the mouse or keyboard";
/**
 * What the bridge says of a pause that the person made just now, by hand or aloud. The pill keeps its size for these:
 * the hand that made one may be on its way to Stop.
 */
const PLAIN_PAUSES: readonly string[] = [
  "Paused",
  HANDS_PAUSED,
  `${HANDS_PAUSED} while voice held the task. Say 继续 or press Resume`,
  "Waiting until you stop using the mouse and keyboard",
  VOICE_PAUSE,
  SPEAKING_HOLD,
];

/** A pause that says something to act on, such as a step that may have clicked Delete. */
const warnsOnPause = (state: OverlayState): boolean => state.phase === "paused" && !PLAIN_PAUSES.includes(state.message);

/** What must be read shows in full, on more lines if it needs them; so does a plan with its button to run it. */
const showsInFull = (state: OverlayState): boolean =>
  state.phase === "confirm" || state.phase === "failed" || state.hands !== null || warnsOnPause(state) || (canRunForReal(state) && !folded(state));

/** A finished or stopped task's pill after its first seconds: how it ended, and a way back to the rest. */
const folded = (state: OverlayState): boolean =>
  !state.fresh && (state.phase === "done" || state.phase === "stopped") && state.voiceAlert === "" && state.handsNotice === "" && dictated(state) === "";

function foldedLine(state: OverlayState): PillLine {
  const zh = state.uiLocale === "zh-CN";
  return { title: (zh ? STATUS_ZH : state.uiLocale === "ru" ? STATUS_RU : STATUS)[state.phase], hover: state.message, meta: "", tag: "", buttons: [state.phase === "done" ? EXPAND : UNFOLD] };
}

type PillSize = "chip" | "short" | "wide";

/** Whether the pill has more to say than the step of a task. */
const saysMore = (state: OverlayState): boolean =>
  showsInFull(state) || state.phase === "done" || state.phase === "guiding" || state.voiceAlert !== "" || state.handsNotice !== "";

function pillSize(state: OverlayState): PillSize {
  if (folded(state)) return "chip";
  const tagged = sharingLabel(state) !== "" || taskMode(state) === "dry";
  return saysMore(state) || tagged || voiceActive(state) ? "wide" : "short";
}

/** Private mode fails a request before any task starts: there is nothing to follow up. */
const failedButtons = (state: OverlayState): ButtonSpec[] => [...retryOf(state), state.task === null ? EXPAND : FOLLOW_UP, DISMISS];

/** Nothing was asked when the settings could not be read, so there is nothing to run again. */
const retryOf = (state: OverlayState): ButtonSpec[] => (state.request === "" ? [] : [RETRY]);

/** Another agent's stopped task keeps no turns, so only the person's own can be followed up. */
const stoppedButtons = (state: OverlayState): ButtonSpec[] => (state.turns.length > 0 ? [FOLLOW_UP_STOPPED, DISMISS] : [DISMISS]);

const ENDED: readonly Phase[] = ["done", "failed", "stopped"];

/** How the task ended, on the node that shows it, and whether it just did: the stylesheet colours it from these. */
function markOutcome(node: Element, state: OverlayState): void {
  const ended = ENDED.includes(state.phase);
  setAttr(node, "data-outcome", ended ? state.phase : null);
  setAttr(node, "data-fresh", ended && state.fresh ? "true" : null);
}

function resultButtons(state: OverlayState): ButtonSpec[] {
  if (state.phase === "failed") {
    const fix = recoveryForFailure(state, onboardingCopy(state.uiLocale));
    return [...retryOf(state), ...(fix === null ? [] : [fix.button]), DISMISS];
  }
  if (canRunForReal(state)) return [RUN_FOR_REAL, DISMISS];
  return ENDED.includes(state.phase) ? [DISMISS] : [];
}

/** Whether dictation listens now: it is wanted, and has not stopped on its own. */
const dictates = (state: OverlayState, voice: VoiceInfo): boolean => voice.available && !voice.stopped && takesDictation(state);

/** What the microphone of a finished task's pill does with dictation: listen there, or open the panel, which alone says what is wrong. */
function dictationIntent(state: OverlayState, voice: VoiceInfo): Intent | null {
  if (!voice.available) return null;
  const stopped = takesDictation(state) && !dictates(state, voice);
  return state.typed || stopped ? { type: "open" } : { type: "listen" };
}

/** GPT-Live asks for consent first, in the panel. */
const cloudIntent = (state: OverlayState): Intent | null =>
  talksThrough(state).source === "gpt-live" && !voiceActive(state) ? { type: "open" } : micIntent(state);

const MIC_LABELS: Record<UiLocale, Record<"on" | "off" | "start" | "listens", string>> = {
  en: { on: "Stop listening", off: "Say what’s next", start: "Start listening", listens: "Listening" },
  "zh-CN": { on: "停止监听", off: "说出后续要求", start: "开始监听", listens: "正在监听" },
  ru: { on: "Остановить слушание", off: "Скажите, что дальше", start: "Начать слушать", listens: "Слушаю" },
};

/** The microphone of a finished task's pill; none where no voice can follow up. */
function pillMic(state: OverlayState, voice: VoiceInfo): ButtonSpec[] {
  if (followedUp(state) === "") return [];
  const cloud = picksCloud(state) || voiceActive(state);
  const intent = cloud ? cloudIntent(state) : dictationIntent(state, voice);
  if (intent === null) return [];
  const on = voiceActive(state) || dictates(state, voice);
  return [{ label: MIC_LABELS[state.uiLocale][on ? "on" : "off"], intent, icon: on ? "wave" : "mic", listens: on }];
}

/** The words dictation hears for the next request, while the pill is all there is to show them. A notice goes over them. */
const dictated = (state: OverlayState): string =>
  takesDictation(state) && state.handsNotice === "" && state.voiceAlert === "" ? state.draft : "";

/** What the pill of this size says. */
function shownLine(state: OverlayState, size: PillSize): PillLine {
  if (size === "chip") return foldedLine(state);
  const line = withSharing(pillLine(state), state);
  // Its room is the running task's, so that Stop stays where it is.
  if (size === "short" && state.phase === "paused" && state.message === HANDS_PAUSED) return { ...line, title: "Paused", hover: line.title };
  const words = dictated(state);
  return words === "" ? line : { ...line, title: quoted(words) };
}

/** One steady line, more for a question or a failure, in one of three widths: it is built once and only its words change. */
class Pill {
  private redraw: () => void = () => {};
  readonly node: HTMLElement;
  private readonly row: HTMLElement;
  private readonly dot: HTMLElement;
  private readonly title: HTMLElement;
  private readonly tag: Optional;
  private readonly meta: Optional;
  private readonly buttons: ButtonRow;
  private readonly cloud: HTMLElement;
  private readonly deaf = el("span", { class: "deaf", "data-part": "not-listening", role: "img" }, [icon("micOff")]);

  constructor(
    private readonly emit: Emit,
    private readonly voice: VoiceInfo,
    aim: Aim,
  ) {
    this.cloud = cloudBadge();
    this.cloud.setAttribute("role", "status");
    this.dot = el("span", { class: "dot" });
    this.title = el("span", { class: "title", "data-part": "title" });
    this.buttons = new ButtonRow(emit, aim, "right");
    const grip = el("span", { class: "grip", "aria-hidden": "true" });
    this.row = el("div", { class: "pill-row" }, [grip, this.cloud, this.dot, this.title, this.deaf, this.buttons.node]);
    this.tag = new Optional(this.row, el("span", { class: "tag", "data-part": "tag" }), () => this.title);
    this.meta = new Optional(this.row, el("span", { class: "meta", "data-part": "meta" }), () => this.deaf);
    this.node = el("div", { class: "glass pill", "data-part": "pill", role: "status" }, [this.row]);
    this.node.addEventListener("mouseleave", () => this.redraw());
  }

  /** A pill does not fold under the pointer, which may be on its way to a button: it does once the pointer has left. */
  update(state: OverlayState, labels: KeyLabels): void {
    const held = this.node.dataset["size"] !== "chip" && this.node.matches(":hover");
    this.redraw = () => this.draw(state, labels);
    this.draw(held && folded(state) ? { ...state, fresh: true } : state, labels);
  }

  /** The pill never has the keyboard, so it shows only the keys that work from any app. */
  private draw(state: OverlayState, labels: KeyLabels): void {
    const { deaf, why } = NOT_LISTENING[state.uiLocale];
    setAttr(this.deaf, "aria-label", deaf);
    setAttr(this.deaf, "title", why);
    const size = pillSize(state);
    const line = shownLine(state, size);
    const saying = wordsSaid(state) || dictated(state);
    updateBadge(this.cloud, state, true);
    setShown(this.deaf, saysNotListening(state));
    setAttr(this.node, "data-size", size);
    // Words change several times a second: a screen reader hears the badge, not every word back.
    setAttr(this.node, "aria-live", saying === "" ? null : "off");
    setAttr(this.dot, "data-tone", TONES[state.phase]);
    markOutcome(this.node, state);
    setAttr(this.node, "data-full", showsInFull(state) ? "true" : null);
    setText(this.title, line.title);
    setAttr(this.title, "title", line.hover || line.title);
    this.tag.update(line.tag);
    this.meta.update(line.meta);
    this.buttons.update(this.withMic(state, localizedButtons(line.buttons, state.uiLocale)), { ...NO_KEY_LABELS, toggle: labels.toggle, stop: labels.stop });
    this.buttons.look();
    this.showNewest(line.title === quoted(saying));
    this.reportTall(state);
  }

  /** Beside Dismiss; on a chip only while it listens. */
  private withMic(state: OverlayState, buttons: ButtonSpec[]): ButtonSpec[] {
    const mic = pillMic(state, this.voice).filter(({ listens }) => listens === true || !folded(state));
    const dismiss = buttons.filter(({ intent }) => intent.type === "dismiss");
    return [...buttons.filter((each) => !dismiss.includes(each)), ...mic, ...dismiss];
  }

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

/** Another agent's stopped task has no Follow up to press (`stoppedButtons`). */
function notTaken({ fromAgent }: OverlayState): string {
  const rerun = fromAgent ? "stop the task and run them" : "stop the task, press Follow up and run them";
  return `The agent didn't take this change: it can't change course while it works, or it was finishing. Your words are back in the box: ${rerun}, or send them once it ends.`;
}

/** What the panel says of the last new instruction typed while the task works. */
export function steerNote(state: OverlayState): string {
  const { steering } = state;
  if (steering?.state === "ended") return "The task ended before your change reached it. Press Enter to send it as a follow-up.";
  if (steering === null || !isRunning(state.phase)) return "";
  switch (steering.state) {
    case "sending":
      return "Sending your change…";
    case "taken":
      return state.phase === "paused"
        ? "Got it. The agent reads this once it goes on."
        : "Got it. The agent changes course before its next step.";
    case "read":
      return "The agent has your change.";
    case "not_taken":
      return notTaken(state);
  }
}

const cloudOffer = ({ talk }: OverlayState): string => (talk.ready ? "Type what to do, or click the mic to talk" : "Type what to do");

const picksCloud = (state: OverlayState): boolean => talksThrough(state).source !== "dictation";

/** Whether dictation is the voice of this bar now: neither missing, nor in the place of a cloud voice. */
const mayListen = (state: OverlayState, voice: VoiceInfo): boolean =>
  voice.available && !blocksDictation(state.liveVoice) && (!picksCloud(state) || takesDictation(state));

/** What the empty box of a bar that has done nothing yet says. */
function firstWords(state: OverlayState, voice: boolean, listening: boolean): string {
  if (!listening && picksCloud(state)) return cloudOffer(state);
  if (!voice) return "Type what to do (voice is not available here)";
  if (!state.micOn) return "Type what to do (mic is off, click the mic to turn it on)";
  return listening ? "Listening… say or type what to do" : "Type what to do";
}

function placeholder(state: OverlayState, voice: boolean, listening: boolean): string {
  if (state.uiLocale === "zh-CN") {
    if (isRunning(state.phase)) return takesSteering(state) ? "输入新的指令，按回车修改任务" : "执行中…";
    if (state.phase !== "prompt" || state.turns.length > 0) return listening ? "正在听… 说出或输入后续要求" : "输入后续要求";
    if (!listening && picksCloud(state)) return state.talk.ready ? "输入任务，或点击麦克风说话" : "输入任务";
    if (!voice) return "输入任务（语音不可用）";
    if (!state.micOn) return "输入任务，或点击麦克风开启语音";
    return listening ? "正在听… 说出或输入任务" : "输入任务";
  }
  if (state.uiLocale === "ru") {
    if (isRunning(state.phase)) return takesSteering(state) ? "Напишите новое указание и нажмите Enter" : "Работает…";
    if (state.phase !== "prompt" || state.turns.length > 0) return listening ? "Слушаю… скажите или напишите продолжение" : "Продолжение";
    if (!listening && picksCloud(state)) return state.talk.ready ? "Напишите задачу или нажмите микрофон, чтобы говорить" : "Напишите задачу";
    if (!voice) return "Напишите задачу (голос недоступен)";
    if (!state.micOn) return "Напишите задачу или нажмите микрофон, чтобы включить голос";
    return listening ? "Слушаю… скажите или напишите задачу" : "Напишите задачу";
  }
  if (isRunning(state.phase)) return takesSteering(state) ? "Change course: type and press Enter" : "Working…";
  if (state.phase !== "prompt" || state.turns.length > 0) return listening ? "Listening… say or type a follow-up" : "Follow up";
  return firstWords(state, voice, listening);
}

/** The key that starts dictation: the mic's own reaches only a panel with the keyboard. */
function pressToTalk(state: OverlayState, labels: KeyLabels): string {
  const key = state.focused ? labels.mic : labels.toggle;
  return key === "" ? "" : ` or press ${key}`;
}

/** Why dictation does not listen and how to talk; "" while it listens, which the box and the microphone show. */
function dictationLine(state: OverlayState, voice: VoiceInfo, labels: KeyLabels): string {
  if (!takesRequest(state.phase) || !mayListen(state, voice)) return "";
  if (state.uiLocale === "zh-CN") {
    if (!state.micOn) return "麦克风已关闭，未在监听。";
    if (state.typed) return "输入框内有手动输入的文字，已暂停监听。";
    if (awaitsInvite(state)) {
      const key = state.focused ? labels.mic : labels.toggle;
      return `未在监听。点击麦克风${key ? `或按 ${key}` : ""}开始说话。`;
    }
    return "";
  }
  if (state.uiLocale === "ru") {
    if (!state.micOn) return "Не слушаю. Микрофон выключен.";
    if (state.typed) return "Не слушаю, пока в поле есть набранный текст.";
    if (awaitsInvite(state)) return `Не слушаю. Нажмите микрофон${pressToTalk(state, labels)}, чтобы говорить.`;
    return "";
  }
  if (!state.micOn) return "Not listening. The mic is off.";
  if (state.typed) return "Not listening while the box has text you typed.";
  if (awaitsInvite(state)) return `Not listening. Click the mic${pressToTalk(state, labels)} to talk.`;
  return "";
}

/**
 * Listening that stopped on its own says why, where the person is looking; so does a spoken task held back because it
 * is short. Otherwise the line says who listens, and so it does once a click on the mic would start dictation again.
 */
function voiceLine(state: OverlayState, voice: VoiceInfo, labels: KeyLabels): string {
  if (isRunning(state.phase))
    return state.micOn && mayListen(state, voice) ? (state.uiLocale === "zh-CN" ? "任务执行期间暂停监听。" : state.uiLocale === "ru" ? "Не слушаю, пока идёт задача." : "Not listening while the task runs.") : "";
  const line = dictationLine(state, voice, labels);
  return awaitsInvite(state) && line !== "" ? line : (voice.stopped ?? voice.held ?? line);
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
    for (const given of read) if (given.after === count) lines.push({ title: `New instruction: ${inSentenceCase(given.text)}`, dry: false, step: null });
  };
  instructionsAfter(0);
  state.steps.forEach((step, i) => {
    lines.push({ title: step.title, dry: step.dry, step: i });
    instructionsAfter(i + 1);
  });
  return lines;
}

/** What the empty input says while Cloud voice is on or starting. */
function cloudPlaceholder({ liveVoice, voiceSound, uiLocale }: OverlayState): string {
  if (uiLocale === "ru") {
    if (!liveVoice.listening) return liveVoice.opening === "gpt-live" ? "Жду подключения GPT-Live, или напишите" : "Жду включения микрофона, или напишите";
    if (liveVoice.provider === "gpt-live") return liveVoice.connected ? "Говорите с GPT-Live; текстом тоже можно" : "Жду подключения GPT-Live";
    if (!liveVoice.activity) return "Жду включения микрофона, или напишите";
    if (liveVoice.activity.state === "hearing" && liveVoice.activity.text) return liveVoice.activity.text;
    return voiceSound ? "Скажите или напишите задачу. Речь прерывает ответ." : "Скажите или напишите задачу. Ответ беззвучный.";
  }
  if (!liveVoice.listening)
    return liveVoice.opening === "gpt-live" ? "Wait for GPT-Live to connect or type" : "Wait for the microphone or type";
  if (liveVoice.provider === "gpt-live")
    return liveVoice.connected ? "Talk to GPT-Live. Type to control the desktop." : "Wait for GPT-Live to connect";
  if (liveVoice.activity === undefined) return "Wait for the microphone or type"; // told once a sentence would be taken
  if (liveVoice.activity.state === "hearing" && liveVoice.activity.text !== "") return heardWords(liveVoice.activity.text);
  return voiceSound ? "Speak or type. Speak over a reply to interrupt." : "Speak or type. Replies are muted.";
}

/** The whole task: the input on top, then the conversation so far, the steps and the answer. */
class Panel {
  readonly node: HTMLElement;
  private readonly dot: HTMLElement;
  private readonly status: HTMLElement;
  /** Buttons built once, whose key caps follow the bindings. */
  private readonly hinted: [HTMLElement, keyof KeyLabels][] = [];
  private readonly input: HTMLTextAreaElement;
  private readonly following = el("span", { class: "following-text", "data-part": "following" });
  private readonly newTask = el("button", { type: "button", class: "btn", "data-part": "new-task" });
  private readonly followingRow = el("div", { class: "following" }, [this.following, this.newTask]);
  private readonly mic: HTMLButtonElement;
  private readonly badge = cloudBadge();
  private readonly sound: HTMLButtonElement;
  private readonly settingsButton: HTMLButtonElement;
  private readonly historyButton: HTMLButtonElement;
  private readonly collapse: HTMLButtonElement;
  /** The same in the status row while a task runs, when the row under the box is away. */
  private readonly collapseRunning: HTMLButtonElement;
  private readonly talkLine: TalkLine;
  private readonly historyDrawer: HistoryDrawer;
  private readonly cloudStatus: HTMLElement;
  private readonly cloudNote: HTMLElement;
  private readonly cloudNext: HTMLElement;
  private readonly cloudNextText: HTMLElement;
  private readonly replaceNext = el("button", { type: "button", class: "btn", "data-part": "replace-paused" });
  private readonly run: HTMLButtonElement;
  private readonly modes = new Map<OverlayMode, HTMLButtonElement>();
  private readonly demoBanner: HTMLElement;
  private readonly demoBannerText: HTMLElement;
  private readonly demoSwitch: HTMLButtonElement;
  private readonly setupBanner: HTMLElement;
  private readonly setupBannerText: HTMLElement;
  private readonly setupPermBtn: HTMLButtonElement;
  private readonly setupModelBtn: HTMLButtonElement;
  private readonly setupDemoBtn: HTMLButtonElement;
  private readonly starters: HTMLElement;
  private readonly starterLabel: HTMLElement;
  private readonly starterChips: HTMLElement;
  private readonly screenPrivacyNote: HTMLElement;
  private readonly quickTips: HTMLElement;
  private shownStarterKey = "";
  private readonly head: HTMLElement;
  /** Said by a screen reader: the box shows it only while it is empty. */
  private readonly listeningSaid = el("p", { class: "sr-only", "data-part": "listening-said", role: "status" });
  private readonly tools: HTMLElement;
  /** The mode the task runs in, while the row of modes is away. */
  private readonly runMode = el("span", { class: "tag", "data-part": "run-mode" });
  private readonly keep = el("button", { type: "button", class: "btn icon keep", "data-part": "continuous" }, [icon("loop")]);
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
  ) {
    this.dot = el("span", { class: "dot" });
    this.status = el("span", { class: "status", "data-part": "status" });
    const headButton = (spec: ButtonSpec & { key: keyof KeyLabels }): HTMLButtonElement => {
      const button = buttonFor(spec, emit, "");
      this.hinted.push([button, spec.key]);
      return button;
    };
    this.settingsButton = headButton({ label: "Settings", intent: { type: "openPane", pane: "models" }, icon: "settings", key: "settings" });
    this.historyButton = headButton({ label: "History", intent: { type: "toggleDrawer", drawer: "history" }, icon: "history", key: "history" });
    const collapse = { label: "Collapse", intent: { type: "close" }, icon: "collapse", key: "toggle" } as const;
    this.collapse = headButton(collapse);
    this.collapseRunning = headButton(collapse);
    this.sound = el("button", { type: "button", class: "btn icon sound", "data-part": "voice-sound" }, [icon("sound"), icon("muted")]);
    this.sound.addEventListener("click", () => emit({ type: "toggleVoiceSound" }));
    this.head = el("div", { class: "panel-head" }, [this.dot, this.status, this.runMode, this.badge, this.sound, el("span", { class: "gap" }), this.collapseRunning]);

    this.input = el("textarea", { class: "field", rows: "1", "aria-label": "What to do", "data-part": "input", autocomplete: "off", spellcheck: "false" });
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
      if (event.key === "Escape") emit({ type: "close" });
    });
    this.mic = el("button", { type: "button", class: "btn icon mic", "aria-label": "Microphone" }, [icon("mic"), icon("wave")]);
    this.mic.addEventListener("click", () => this.pressMic(emit));
    this.hinted.push([this.mic, "mic"]);
    this.newTask.addEventListener("click", () => emit({ type: "newTask" }));
    this.keep.addEventListener("click", () => emit({ type: "toggleContinuous" }));
    this.voiceNote = el("p", { class: "voice-note", "data-part": "voice-note", role: "status" });
    this.steerNote = el("p", { class: "voice-note", "data-part": "steer-note", role: "status" });
    this.talkLine = new TalkLine(emit);
    this.historyDrawer = new HistoryDrawer(readHistory, (text) => {
      emit({ type: "reuse", text });
      this.focus();
    });
    this.cloudNote = el("p", { class: "cloud-note", "data-part": "cloud-note", role: "status" });
    this.cloudStatus = el("div", { class: "cloud-status", "data-part": "cloud-status" }, [this.cloudNote]);
    this.cloudNextText = el("span", { class: "cloud-next-text", "data-part": "cloud-next-text" });
    const cancelNext = el("button", { type: "button", class: "cloud-next-cancel", "data-part": "cloud-next-cancel", "aria-label": "Cancel next request", title: "Cancel next request" }, ["×"]);
    cancelNext.addEventListener("click", () => emit({ type: "cancelVoiceQueue" }));
    this.replaceNext.addEventListener("click", () => {
      const state = this.last;
      if (state?.task && state.voiceNext && replaceableVoiceRequest(state)) {
        emit({ type: "replacePaused", task: state.task, text: state.voiceNext.text });
      }
    });
    this.cloudNext = el("p", { class: "cloud-note cloud-next", "data-part": "cloud-next" }, [this.cloudNextText, this.replaceNext, cancelNext]);
    this.run = el("button", { type: "button", class: "btn primary run", "data-part": "run" }, ["Run"]);
    this.run.addEventListener("click", () => emit({ type: "submit", text: this.input.value }));
    const segments = MODES.map(({ mode, label, key }) => {
      const button = el("button", { type: "button", class: "segment" }, [el("span", {}, [label])]);
      button.addEventListener("click", () => emit({ type: "setMode", mode }));
      this.modes.set(mode, button);
      this.hinted.push([button, key]);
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
    this.setupBanner = el("div", { class: "setup-banner", "data-part": "setup-banner", role: "status" }, [
      this.setupBannerText,
      el("span", { class: "setup-banner-actions" }, [this.setupPermBtn, this.setupModelBtn, this.setupDemoBtn]),
    ]);
    this.starterLabel = el("span", { class: "starter-label" }, ["Try"]);
    this.starterChips = el("div", { class: "starter-chips" });
    this.screenPrivacyNote = el("p", { class: "screen-privacy-note", "data-part": "screen-privacy-note" });
    this.quickTips = el("p", { class: "quick-tips", "data-part": "quick-tips" });
    this.starters = el("div", { class: "starters", "data-part": "starters" }, [
      el("div", { class: "starter-row" }, [this.starterLabel, this.starterChips]),
      this.screenPrivacyNote,
      this.quickTips,
    ]);
    this.fillStarters(false, "en");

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
      if (this.last !== null) this.updateSteps(this.last, isRunning(this.last.phase));
      this.seenParts.relook();
    });
    // Focusable only from code: where the keyboard focus goes when Show the rest goes, never an answer button.
    this.question = el("p", { class: "question", "data-part": "question", tabindex: "-1" });
    this.questionBlock = new AskBlock("question-block", BRIDGE_LABEL, this.question);
    this.pictureMissing = el("p", { class: "picture-missing", "data-part": "picture-missing", role: "alert" }, [PICTURE_MISSING]);
    this.screenText = new AskBlock("screen-text", SCREEN_TEXT_LABEL, el("ul", { class: "screen-lines" }));
    this.target = new AskBlock("target", TARGET_LABEL, el("p", { class: "target-text" }));
    this.askButtons = new ButtonRow(emit, aim, "left");
    // "Show the rest" only scrolls: it sits in the hint's own line, above the answer buttons and at the opposite
    // end from where Allow appears, and the line goes when Allow comes, so pressing it again never lands on Allow.
    this.showRest = el("button", { type: "button", class: "btn show-rest", "data-part": "show-rest" }, [SHOW_REST]);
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
    this.nowHead = el("div", { class: "now-head", "data-part": "now-head" }, [this.request, this.sharing, this.model, this.elapsed, this.nowButtons.node]);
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
      this.followingRow,
      el("div", { class: "ask-row" }, [this.input, el("span", { class: "mics" }, [this.mic, this.keep]), this.run]),
      this.tools = el("div", { class: "tools" }, [
        el("div", { class: "modes", role: "group", "aria-label": "Mode" }, segments),
        el("span", { class: "gap" }),
        this.historyButton,
        this.settingsButton,
        this.collapse,
      ]),
      this.demoBanner,
      this.setupBanner,
      this.talkLine.node,
      this.cloudStatus,
      this.cloudNext,
      this.listeningSaid,
      this.voiceNote,
      this.steerNote,
      this.starters,
      this.historyDrawer.node,
      body,
      this.askFoot,
    ]);
  }

  private fillStarters(demo: boolean, uiLocale: UiLocale): void {
    const key = `${demo}:${uiLocale}`;
    if (this.shownStarterKey === key) return;
    this.shownStarterKey = key;
    const t = onboardingCopy(uiLocale);
    setText(this.starterLabel, t.starterLabel);
    setText(this.screenPrivacyNote, t.screenPrivacyNote);
    setShown(this.screenPrivacyNote, !demo);
    const prompts = demo ? [t.demoStarter] : t.starters;
    this.starterChips.replaceChildren(
      ...prompts.map((text) => {
        const chip = el("button", { type: "button", class: "starter-chip", "data-part": "starter-chip" }, [text]);
        chip.addEventListener("click", () => {
          this.emit({ type: "typed", text });
          this.setInput(text);
          this.focus();
        });
        return chip;
      }),
    );
  }

  private updateSetupBanner(state: OverlayState, demo: boolean, t: OnboardingCopy): void {
    const gaps = state.setupGaps;
    const show = !demo && hasSetupGaps(gaps) && !isRunning(state.phase) && state.phase !== "confirm";
    setShown(this.setupBanner, show);
    if (!show) return;
    const perms = [
      ...(gaps.accessibility ? [t.missingNames.accessibility] : []),
      ...(gaps.screen ? [t.missingNames.screen] : []),
    ].join(t.missingJoiner);
    const text = gaps.model && perms
      ? t.setupNeededBoth(perms)
      : gaps.model
        ? t.setupNeededModel
        : t.setupNeededPermissions(perms);
    setText(this.setupBannerText, text);
    setText(this.setupPermBtn, t.finishPermissions);
    setText(this.setupModelBtn, t.setUpModel);
    setText(this.setupDemoBtn, t.tryDemoFirst);
    setShown(this.setupPermBtn, perms !== "");
    setShown(this.setupModelBtn, gaps.model);
    setShown(this.setupDemoBtn, gaps.model);
  }

  update(state: OverlayState, labels: KeyLabels): void {
    setAttr(this.dot, "data-tone", TONES[state.phase]);
    setText(this.status, (state.uiLocale === "zh-CN" ? STATUS_ZH : state.uiLocale === "ru" ? STATUS_RU : STATUS)[state.phase]);
    // Before a task the box says it all; Cloud voice always says that it is on.
    setShown(this.head, state.phase !== "prompt" || voiceActive(state));
    const running = isRunning(state.phase);
    setAttr(this.node, "data-running", running ? "true" : null);
    setShown(this.tools, !running);
    setText(this.runMode, modeInfo(taskMode(state), state.uiLocale === "zh-CN", state.uiLocale === "ru").label);
    setShown(this.runMode, running);
    setShown(this.collapseRunning, running);
    // A mic that cannot listen carries no key cap.
    for (const [button, key] of this.hinted) setHint(button, button === this.mic && !this.voice.available ? "" : labels[key]);
    this.last = state;
    this.updateInput(state, labels);
    this.updateCloudStatus(state);
    this.updateDrawers(state);
    this.updateTurns(state);
    this.updateNow(state, labels);
    this.askButtons.look();
    this.bringIntoView(state);
  }

  /**
   * Scrolls once to a question, again when its picture is drawn or a spoken yes came too early, and to a failure:
   * earlier turns and steps above it can fill the panel. From there on the person scrolls.
   */
  private bringIntoView(state: OverlayState): void {
    const { phase, confirm, task } = state;
    if (phase === "confirm" && confirm !== null) {
      const show = confirm.unseenYes > 0 ? () => this.showMore() : () => this.scrollTo(this.ask);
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
    this.askPreview.update("", "");
    this.seenParts.forget();
  }

  private updateHelp({ uiLocale }: OverlayState): void {
    const { history, settings, collapse } = PANEL_HELP[uiLocale];
    setHelp(this.historyButton, ...history);
    setHelp(this.settingsButton, ...settings);
    setHelp(this.collapse, ...collapse);
    setHelp(this.collapseRunning, ...collapse);
  }

  private updateModes(state: OverlayState, steers: boolean): void {
    // While a task runs, the mode it runs in; after that, the one the person's next request runs in.
    const shown = isRunning(state.phase) ? taskMode(state) : state.mode;
    const zh = state.uiLocale === "zh-CN";
    const ruL = state.uiLocale === "ru";
    setAttr(this.input, "aria-label", zh ? "任务指令" : ruL ? "Что сделать" : "What to do");
    setAttr(this.mic, "aria-label", ruL ? "Микрофон" : "Microphone");
    for (const [mode, button] of this.modes) {
      const info = modeInfo(mode, zh, ruL);
      setText(button.firstElementChild!, info.label);
      setAttr(button, "title", info.more ? `${info.hint} ${info.more}` : info.hint);
      setAttr(button, "aria-pressed", String(mode === shown));
      button.disabled = isRunning(state.phase);
    }
    const { hint, run } = modeInfo(shown, zh, ruL);
    const change = PANEL_HELP[state.uiLocale].change;
    const [label, does] = steers ? change : [run, hint];
    setText(this.run, label);
    setAttr(this.run, "title", does);
  }

  private updateDrawers(state: OverlayState): void {
    setAttr(this.historyButton, "aria-expanded", String(state.drawer === "history"));
    this.historyButton.disabled = state.phase === "confirm";
    this.historyDrawer.update(state.drawer === "history", isRunning(state.phase), state.uiLocale === "zh-CN", state.uiLocale === "ru");
  }

  /** Stays in sight whichever drawer is open: where speech goes. The microphone's button stops it. */
  private updateCloudStatus(state: OverlayState): void {
    this.talkLine.update(state);
    updateBadge(this.badge, state, false);
    const voiceSound = state.uiLocale === "zh-CN"
      ? (state.voiceSound ? "关闭语音播报" : "开启语音播报")
      : state.uiLocale === "ru"
        ? (state.voiceSound ? "Выключить голосовые ответы" : "Включить голосовые ответы")
        : (state.voiceSound ? "Mute spoken replies" : "Turn spoken replies on");
    setAttr(this.sound, "aria-label", voiceSound);
    setAttr(this.sound, "title", voiceSound);
    setAttr(this.sound, "data-muted", String(!state.voiceSound));
    setShown(this.sound, voiceActive(state));
    const unsaved = state.unsaved && `Your choice was not saved: ${state.unsaved}`;
    const line = [cloudLine(state), unsaved].filter((part) => part !== "").join(" ");
    setText(this.cloudNote, line);
    setAttr(this.cloudNote, "data-on", String(state.liveVoice.on));
    setShown(this.cloudStatus, line !== "");
    const next = state.liveVoice.on ? state.voiceNext : null;
    const zh = state.uiLocale === "zh-CN";
    const ru = state.uiLocale === "ru";
    const paused = state.phase === "paused";
    const prefix = paused ? (zh ? "当前任务已暂停，等待执行：" : ru ? "Текущая задача на паузе, в очереди: " : "Paused. Queued: ") : (zh ? "下一条：" : ru ? "Дальше: " : "Next: ");
    setText(this.cloudNextText, next === null ? "" : `${prefix}${paused ? next.text : inSentenceCase(next.text)}${next.count > 1 ? ` (+${next.count - 1})` : ""}`);
    setShown(this.replaceNext, replaceableVoiceRequest(state));
    setText(this.replaceNext, zh ? "停止当前任务并执行这条" : ru ? "Остановить текущую задачу и выполнить эту" : "Stop current task and run this");
    setShown(this.cloudNext, next !== null);
  }

  /** Says which task the words in the box go on from, and offers one that does not. */
  private updateFollowing(state: OverlayState): void {
    const zh = state.uiLocale === "zh-CN";
    const last = firstLine(inSentenceCase(followedUp(state)));
    setText(this.following, zh ? `追问：${last}` : `Following up on: ${last}`);
    setAttr(this.following, "title", followedUp(state));
    setText(this.newTask, zh ? "新任务" : "New task");
    setAttr(this.newTask, "title", zh ? "重新开始，不带上一个任务的内容" : "Starts fresh. The last task is not passed on.");
    setShown(this.followingRow, last !== "");
  }

  private updateInput(state: OverlayState, labels: KeyLabels): void {
    this.updateFollowing(state);
    const takes = takesRequest(state.phase);
    const steers = takesSteering(state);
    this.updateSteering(state);
    const cloud = blocksDictation(state.liveVoice);
    const voice = this.voice.available && !cloud;
    setAttr(this.input, "placeholder", cloud ? cloudPlaceholder(state) : placeholder(state, voice, this.dictates(state)));
    const typing = takes || steers;
    if (this.input.disabled === typing) this.input.disabled = !typing;
    const runs = typing && state.draft.trim() !== "";
    if (this.run.disabled === runs) this.run.disabled = !runs;
    this.updateModes(state, steers);
    this.updateHelp(state);
    this.updateMic(state);
    const t = onboardingCopy(state.uiLocale);
    const demo = isDemoActive(state);
    setText(this.demoBannerText, state.demoForced ? t.demoForcedBanner : t.demoSavedBanner);
    setText(this.demoSwitch, t.switchRealModel);
    setShown(this.demoSwitch, !state.demoForced);
    setShown(this.demoBanner, demo && !isRunning(state.phase) && state.phase !== "confirm");
    this.updateSetupBanner(state, demo, t);
    this.fillStarters(demo, state.uiLocale);
    setText(this.quickTips, quickTipsText(state.mode, state.pauseOnInput, t));
    this.updateStarters(state);
    this.updateKeep(state);
    const note = voiceLine(state, this.voice, labels);
    setText(this.voiceNote, note);
    setShown(this.voiceNote, note !== "");
    if (this.input.value !== state.draft) this.setInput(state.draft);
  }

  /** Examples and tips, before the first task and over an empty box. */
  private updateStarters(state: OverlayState): void {
    const untouched = state.draft.trim() === "" && state.turns.length === 0 && state.request === "";
    setShown(this.starters, this.firstUse.now && state.phase === "prompt" && untouched && state.drawer === null && !state.asksGptLive);
  }

  private updateKeep(state: OverlayState): void {
    const [name, does] = PANEL_HELP[state.uiLocale].keep;
    setHelp(this.keep, name, does);
    setAttr(this.keep, "aria-pressed", String(state.continuous));
    setShown(this.keep, this.voice.available && offersKeepListening(state));
  }

  private pressMic(emit: Emit): void {
    const intent = this.last && micIntent(this.last);
    if (intent) emit(intent);
  }

  private dictates(state: OverlayState): boolean {
    return dictates(state, this.voice);
  }

  /** The one button that starts and stops listening, with the voice picked in Settings. */
  private updateMic(state: OverlayState): void {
    setText(this.listeningSaid, this.dictates(state) ? MIC_LABELS[state.uiLocale].listens : "");
    const on = voiceActive(state) ? "cloud" : this.dictates(state) ? "dictation" : null;
    const usable = micIntent(state) !== null && (on === "cloud" || picksCloud(state) || this.voice.available);
    if (this.mic.disabled === usable) this.mic.disabled = !usable;
    setAttr(this.mic, "title", on === null ? this.talkTitle(state, usable) : this.stopTitle(state, on));
    setAttr(this.mic, "aria-pressed", String(on !== null));
    setAttr(this.mic, "data-on", on);
  }

  private stopTitle({ uiLocale }: OverlayState, on: "cloud" | "dictation"): string {
    const { name } = this.voice;
    const stop = MIC_LABELS[uiLocale].on;
    return on === "cloud" || name === undefined ? stop : `${stop} (${name})`;
  }

  /** What a click on the mic would start, or why it is greyed out. */
  private talkTitle(state: OverlayState, usable: boolean): string {
    const { source } = talksThrough(state);
    if (source === "dictation") return usable ? MIC_LABELS[state.uiLocale].start : this.voice.available ? "Dictation waits until the task ends" : (this.voice.reason || VOICE_UNAVAILABLE);
    if (usable) return `Talk. ${speechGoes(CLOUD_SOURCES[source])}`;
    return isRunning(state.phase) ? "Voice is turned on before a task, not while one runs" : `${CLOUD_SOURCES[source].label} is not set up yet`;
  }

  private updateSteering(state: OverlayState): void {
    const note = steerNote(state);
    setText(this.steerNote, note);
    setShown(this.steerNote, note !== "");
  }

  private updateTurns(state: OverlayState): void {
    setShown(this.turns, state.turns.length > 0);
    if (state.turns.length !== this.shownTurns) {
      this.shownTurns = state.turns.length;
      this.turns.replaceChildren(
        ...state.turns.map((turn, i) => {
          const more = el("button", { type: "button", class: "turn-more", "data-part": "turn-more", "aria-expanded": "false" }, [
            "Show all",
          ]);
          more.addEventListener("click", () => {
            if (this.unfolded.has(i)) this.unfolded.delete(i);
            else this.unfolded.add(i);
            if (this.last !== null) this.foldTurns(this.last);
            this.seenParts.relook();
          });
          this.more[i] = more;
          return el("li", {}, [
            el("span", { class: "turn-request", "data-part": "turn-request" }, [inSentenceCase(turn.request)]),
            el("span", { class: "turn-summary" }, [turn.summary]),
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
      setText(more, open ? "Show less" : "Show all");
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
    setShown(this.sharing, sharing !== "");
    const model = taskModelLabel(state);
    setText(this.model, model.text);
    setAttr(this.model, "title", model.title || null);
    setAttr(this.model, "data-brain", String(state.taskModel?.brain === true));
    setShown(this.model, model.text !== "");
    const controls = running ? [...(state.phase === "paused" ? [] : pauseWith(state, PAUSE)), STOP] : [];
    this.nowButtons.update(localizedButtons(controls, state.uiLocale), labels);
    this.updateSteps(state, running);
    this.updateAsk(state, labels);
    this.updateResult(state, labels);
  }

  /**
   * Rows are added as steps come; earlier rows are kept, never drawn again. A new instruction the agent read shows
   * among them, after the steps that came before it.
   */
  private updateSteps(state: OverlayState, running: boolean): void {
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
      const current = running && line.step === state.steps.length - 1 && state.phase === "working";
      setAttr(row, "data-state", current ? "current" : "done");
      setAttr(row, "aria-current", current ? "step" : null);
      setAttr(row, "data-dry", line.dry ? "true" : null);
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
    setText(this.stepsMore, open ? "Show less" : `Show all ${rows.length} steps`);
    setAttr(this.stepsMore, "aria-expanded", String(open));
  }

  private updateAsk(state: OverlayState, labels: KeyLabels): void {
    let text = "";
    let buttons: ButtonSpec[] = [];
    if (state.phase === "confirm") {
      text = state.confirm?.question ?? "";
      buttons = answerButtons(state);
    } else if (state.phase === "paused") {
      text = pausedLine(state);
      buttons = state.resumable ? [RESUME] : [];
    } else if (state.phase === "guiding") {
      text = [state.guide?.title ?? "", guideMeta(state)].filter((part) => part !== "").join(" · ");
      buttons = [guideButton(state)];
    }
    setShown(this.ask, text !== "");
    setText(this.question, text);
    this.updateConfirmParts(state);
    this.askButtons.update(localizedButtons(buttons, state.uiLocale), labels);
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
    const hint = confirm.picture === "none" ? turnOnHint : scrollHint;
    const words = hint(confirm.allow || "Allow", delta < 0 ? "up" : delta > 0 ? "down" : "");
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
    this.askPreview.update(confirmPreview(state), confirm?.id ?? "");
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
    const finished = ENDED.includes(state.phase) || state.phase === "undone";
    setShown(this.result, finished);
    markOutcome(this.result, state);
    setText(this.answer, finished ? state.message : "");
    setText(this.detail, state.phase === "failed" ? state.detail : "");
    setShown(this.detail, state.phase === "failed" && state.detail !== "");
    const recovery = recoveryForFailure(state, onboardingCopy(state.uiLocale));
    setText(this.recoveryHint, recovery === null ? "" : recovery.hint);
    setShown(this.recoveryHint, recovery !== null);
    this.resultButtons.update(localizedButtons(resultButtons(state), state.uiLocale), labels);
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
): Show {
  const stars = starPrompt(openRepository);
  const firstUse = new FirstUse(localStorage);
  const info: VoiceInfo = typeof voice === "boolean" ? { available: voice } : voice;
  let pill: Pill | null = null;
  let panel: Panel | null = null;
  let focused = false;
  const aim = new Aim(root, () => seeing.now());
  const put = (node: HTMLElement): void => {
    if (root.firstChild === node) return;
    if (root.firstChild !== null) aim.swapped();
    root.replaceChildren(node);
  };

  return (state) => {
    stars.update(state);
    firstUse.update(state);
    if (root.dataset["phase"] !== state.phase) root.dataset["phase"] = state.phase;
    if (state.phase === "idle") {
      if (root.firstChild !== null) root.replaceChildren();
      panel?.dropPreview();
      focused = false;
      return;
    }
    if (state.phase === "prompt" || state.view === "panel") {
      panel ??= new Panel(emit, info, readHistory, seeing, aim, stars.node, firstUse);
      put(panel.node);
      panel.update(state, keys());
      if (state.focused && !focused) panel.focus();
    } else {
      pill ??= new Pill(emit, info, aim);
      put(pill.node);
      pill.update(state, keys());
      panel?.dropPreview();
    }
    focused = state.focused;
    finishPress(aim, state, emit);
  };
}
