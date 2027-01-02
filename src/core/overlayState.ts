import { isPreviewDataUrl, isScreenText, isTarget, isVoiceEar, type AgentEvent, type Mode, type OverlayMode, type SteerState, type TaskResult, type VoiceProvider, type VoiceSource, type VoiceState, type Say } from "./protocol";
import { isDemoModel } from "./modelRef";
import { wordsOf } from "./bridgeWords";
import { fill, resolveUiLocale, textIn, type UiLocale } from "../i18n";
import type { Settings } from "../settings/api";
import { heardWords, inSentenceCase } from "./format";
import { NO_KEY_TROUBLE, type KeyTrouble } from "./shortcuts";

export type Phase =
  | "idle"
  | "prompt"
  | "thinking"
  | "working"
  | "guiding"
  | "paused"
  | "confirm"
  | "done"
  | "failed"
  /** Stopped by the person or the core: says so for a few seconds, then the bar goes away. */
  | "stopped";

export interface StepRecord {
  n: number;
  title: string;
  dry: boolean;
  say?: AgentEvent["say"] | undefined;
}

/**
 * A new instruction typed while the task runs: `sending` until the bridge answers, then as the bridge said (see the
 * `steer` event), or `ended` when the task ended first and the words are given back. `after` is how many steps had
 * come when the agent read it, so it shows in its place among them; `null` until then.
 */
export interface Steering {
  text: string;
  state: "sending" | SteerState | "ended";
  after: number | null;
}

export interface GuideMark {
  n: number;
  total: number;
  title: string;
  shape: string;
  x: number;
  y: number;
  w: number;
  h: number;
  label: string;
  say?: AgentEvent["say"];
}

/** The pill is one steady line; the panel shows the whole task and takes a follow-up. */
export type View = "pill" | "panel";

/** The three effective confirmation levels the bar offers, from least to most strict. */
export type ConfirmLevel = "off" | "risky" | "all";

/** The effective level: confirm-all includes risky actions, so it wins when both switches are on. */
export const confirmLevelOf = (confirmRisky: boolean, confirmAll: boolean): ConfirmLevel =>
  confirmAll ? "all" : confirmRisky ? "risky" : "off";

/** The two stored switches for a level. Confirm-all keeps risky confirmations on as its base. */
export const confirmationSwitches = (level: ConfirmLevel): Pick<Settings, "confirmRisky" | "confirmAll"> =>
  level === "all" ? { confirmRisky: true, confirmAll: true } : level === "risky" ? { confirmRisky: true, confirmAll: false } : { confirmRisky: false, confirmAll: false };

/** An earlier request in the same conversation, and how it ended. */
export interface Turn {
  request: string;
  summary: string;
  say?: AgentEvent["say"];
}

/** What the agent may see: every app, the one app Private mode shares, or nothing until one is picked. */
export type Sharing = { kind: "all" } | { kind: "app"; app: string } | { kind: "unpicked" };

/** Which pictures go to a cloud voice with each sentence: the task's window, and the screen while no task runs. */
export interface VoicePictures {
  task: boolean;
  idle: boolean;
}

/** Prerequisites still missing for running real desktop tasks (never flags unused cloud voice). */
export interface SetupGaps {
  model: boolean;
  accessibility: boolean;
  screen: boolean;
}

export const NO_SETUP_GAPS: SetupGaps = { model: false, accessibility: false, screen: false };
const hasSetupGaps = (gaps: SetupGaps): boolean => gaps.model || gaps.accessibility || gaps.screen;

type VoiceSettings = Partial<Pick<Settings, "keepListening" | "voiceApprovals" | "voicePictures" | "model" | "pauseOnInput" | "confirmRisky" | "confirmAll" | "language" | "uiLanguage">>;

/** What the overlay starts with: the stored settings, or its own defaults in the browser preview, which has none. */
export function preferencesIn(
  settings: (Pick<Settings, "micOn" | "privateMode" | "privateApp"> & VoiceSettings & Partial<Pick<Settings, "mode">>) | null,
): Preferences {
  if (settings === null) return {};
  const { mode = "act" } = settings;
  return { mode, ...chosenIn(settings) };
}

/** The overlay's part of the settings, which can change while it is open. */
export type Chosen = Pick<OverlayState, "sharing"> & Partial<Pick<OverlayState, "micOn" | "keepListening" | "voiceApprovals" | "voicePictures" | "demo" | "pauseOnInput" | "confirmRisky" | "confirmAll" | "uiLocale">>;

export function chosenIn(settings: Pick<Settings, "micOn" | "privateMode" | "privateApp"> & VoiceSettings): Chosen {
  const { micOn, privateMode, privateApp, voicePictures = {}, model, pauseOnInput, uiLanguage } = settings;
  const confirmation =
    settings.confirmRisky === undefined && settings.confirmAll === undefined
      ? {}
      : { confirmRisky: settings.confirmRisky === true, confirmAll: settings.confirmAll === true };
  const voiceApprovals = settings.voiceApprovals !== false; // on unless turned off (settings from before it: on)
  const demo = model === undefined ? {} : { demo: isDemoModel(model) };
  const pause = pauseOnInput === undefined ? {} : { pauseOnInput };
  const uiLocale = uiLanguage === undefined ? {} : { uiLocale: resolveUiLocale(uiLanguage) };
  const keeps = settings.keepListening === undefined ? {} : { keepListening: settings.keepListening };
  const picked: Sharing = privateApp === null || privateApp === "" ? { kind: "unpicked" } : { kind: "app", app: privateApp };
  return { micOn, sharing: privateMode ? picked : { kind: "all" }, voiceApprovals, voicePictures, ...keeps, ...demo, ...pause, ...confirmation, ...uiLocale };
}

export const PICK_APP = "Pick the app to share";
export const PICK_APP_DETAIL = "Private mode is on. Choose the app in Settings → Privacy and safety.";
export const SETTINGS_UNREAD = "Your settings could not be read";

/**
 * Where a question's picture is: `none` for a question sent without one; `pending` until the panel has drawn it;
 * `shown` once it has; `missing` when it was sent but may not, or could not, be shown.
 * A question sent with a picture can be allowed only once it is `shown`, and only while the panel shows it:
 * once the panel lets go of it (collapsed, paused) it is `pending` again, to be drawn and seen anew.
 */
export type Picture = "none" | "pending" | "shown" | "missing";

/**
 * The parts of a picture question the person must have had in the panel's visible scroll area before Allow
 * appears: the picture, the question (which holds its limits: how many clicks, for how long), and the text read
 * from the window when there is any.
 */
export type AskPart = "picture" | "question" | "screenText";

/** The largest picture, in pixels each way, the overlay draws; a larger one is `missing`. */
export const PICTURE_MAX_SIDE = 1024;

export interface ConfirmRequest {
  id: string;
  /** The bridge's own words. */
  question: string;
  allow: string;
  /** Which of the bridge's sentences `question` and `allow` are. */
  say?: AgentEvent["say"] | undefined;
  /** A picture of what is asked about, shown under the question. Never stored anywhere else. */
  preview: string | null;
  picture: Picture;
  /** Text read from the person's window in the area, one line each. */
  screenText: string[];
  /** What the assistant says it will click, in its own words. */
  target: string | null;
  /** The parts to see that have been within the panel's visible scroll area while it was open. */
  seen: AskPart[];
  /** The view the person opened the panel from for this question, to go back to once it is answered. */
  returnTo: View | null;
  /** The pill has no room for the whole of it, or it holds a command to be run (`whole`), which is read in the panel. */
  tall: boolean;
  /** The person made the bar small on it: only a yes, or they, open it again. */
  folded: boolean;
  /** How many spoken yeses came before the whole question was in view: each brings more of it there. */
  unseenYes: number;
}

/** What a spoken yes gets that came too early: what to do, naming the question's own allow button. */
export function unseenYes(confirm: ConfirmRequest, locale: UiLocale): string {
  const { ask } = textIn(locale).bar;
  const allow = wordsOf(confirm, "allow", locale);
  return confirm.picture === "missing" ? ask.earlyYesNoPicture : fill(ask.earlyYes, { allow: allow || ask.allow });
}

/** Only an unambiguous, local request may replace a paused task on an explicit click. */
export function replaceableVoiceRequest(state: OverlayState): boolean {
  return state.phase === "paused" && state.task !== null && !state.fromAgent && state.sharing.kind === "all"
    && state.liveVoice.on && state.liveVoice.provider !== "gpt-live" && state.voiceNext?.count === 1
    && state.voiceNext.text.trim() !== "" && !state.confirm && !state.steering && !state.typed;
}

/** What of a question must be seen in the panel before it may be allowed there. */
export function partsToSee(confirm: ConfirmRequest): AskPart[] {
  if (confirm.picture === "none") return ["question"];
  return confirm.screenText.length > 0 ? ["picture", "question", "screenText"] : ["picture", "question"];
}

/**
 * True when the open question may be allowed now. On the pill: one without a picture that the pill shows the whole of.
 * In the panel: each of its parts, a picture drawn, has been within the panel's scroll area.
 */
export function canAllow(state: OverlayState): boolean {
  const confirm = state.phase === "confirm" ? state.confirm : null;
  if (confirm === null) return false;
  if (state.view !== "panel") return !panelOnly(confirm);
  return drawnInFull(confirm) && partsToSee(confirm).every((part) => confirm.seen.includes(part));
}

/** False while a question's picture is still to be drawn, or cannot be. */
export const drawnInFull = ({ picture }: ConfirmRequest): boolean => picture === "none" || picture === "shown";

/** True when a question is allowed in the panel, never on the pill: it has a picture, or is too long for the pill. */
const panelOnly = ({ picture, tall }: ConfirmRequest): boolean => picture !== "none" || tall;

export const asksInPanel = ({ confirm }: OverlayState): boolean => confirm !== null && panelOnly(confirm);

/** What opens inside the panel, under the request box. */
export type Drawer = "history";

/** The voice the panel's microphone starts. */
export interface Talk {
  source: VoiceSource;
  /** Whether everything it needs is on this computer. */
  ready: boolean;
  /** It starts as the bar opens. Dictation listens until it does, and when it cannot. */
  startsWithBar: boolean;
}

export const DICTATION: Talk = { source: "dictation", ready: true, startsWithBar: false };

/** The texts of the state that the bridge or the core may have written. */
const SAID_TEXTS = {
  message: (state: OverlayState): string => state.message,
  detail: (state: OverlayState): string => state.detail,
  alert: (state: OverlayState): string => state.voiceAlert,
  number: (state: OverlayState): string => state.voiceNumber?.question ?? "",
  numberNote: (state: OverlayState): string => state.voiceNumber?.note ?? "",
  voiceNote: (state: OverlayState): string => state.liveVoice.note,
  voiceFailure: (state: OverlayState): string => state.liveVoice.failure ?? "",
  handsNotice: (state: OverlayState): string => state.handsNotice,
};
export type SaidText = keyof typeof SAID_TEXTS;
export const textOf = (state: OverlayState, name: SaidText): string => SAID_TEXTS[name](state);

export interface OverlayState {
  phase: Phase;
  /** The person's mode: what their next task runs in. */
  mode: OverlayMode;
  /** The mode another agent asked for, while the bar shows the task it runs in; none for the person's own. */
  agentsMode: OverlayMode | undefined;
  micOn: boolean;
  /** The Settings switch "Microphone on when the bar opens". Off, a click on the mic counts until the bar closes or a task starts. */
  micAtOpen: boolean;
  /**
   * The Settings switch "Approve confirmations by voice": a spoken yes or no through Qwen cloud voice may answer the
   * open question, as its buttons do (`Controller`). On unless the person turned it off.
   */
  voiceApprovals: boolean;
  /** The speaker button: whether Cloud voice may be heard. */
  voiceSound: boolean;
  /** The picture boxes ticked for each provider. */
  voicePictures: Partial<Record<VoiceProvider, VoicePictures>>;
  /** The voice picked in Settings, and whether it is set up (`readTalk`). */
  talk: Talk;
  /** Whether `talk` was read yet. Until then nothing listens: the person may have stopped their voice. */
  talkRead: boolean;
  /** The panel asks whether OpenAI may get all microphone audio, as before each GPT-Live session. */
  asksGptLive: boolean;
  /** Why the last choice about the mode or cloud voice could not be saved; "" when it was. */
  unsaved: string;
  /** The task whose events are accepted. `null` means none is live. */
  task: string | null;
  /** What the person asked for. */
  request: string;
  /** What the agent was sent, where the bar shows something else: a resumed task was told to go on. */
  sent: string | null;
  /** True when the request continues the previous task's conversation. */
  followUp: boolean;
  /** Another agent asked for the task (`run_task` or `drive`): its words stay out of the person's next task. */
  fromAgent: boolean;
  localSubmission: boolean;
  /** The last new instruction typed while this task runs, and those the agent took, in order. */
  steering: Steering | null;
  instructions: Steering[];
  /** What is in the input: typed, heard so far, or given back. */
  draft: string;
  step: StepRecord | null;
  steps: StepRecord[];
  /** The pointer shown now; `guides` holds the whole sequence. */
  guide: GuideMark | null;
  guides: GuideMark[];
  guideIndex: number;
  confirm: ConfirmRequest | null;
  /** How a task in `done` ended where that is not done; null when it is done. */
  result: TaskResult | null;
  /** The one line the pill shows for paused, done, failed and stopped. */
  message: string;
  /** Which sentence a text of this state is, by that text's name, for as long as the text is the same. */
  said: Partial<Record<SaidText, { text: string; say: Say }>>;
  /** True for the first seconds after a task ends: the bar shows how it ended more strongly, then settles. */
  fresh: boolean;
  detail: string;
  startedAt: number | null;
  elapsedMs: number;
  /** Which of the two views is on screen while a task is shown. */
  view: View;
  /** True while the bar holds the keyboard: the prompt, or a panel the person opened or typed in. */
  focused: boolean;
  /** Cloud voice turned the mic off, not the person: opening the closed bar turns it on again. */
  micTaken: boolean;
  /** The person opened the bar, or clicked its mic, since it last began to take requests: dictation may listen. */
  invited: boolean;
  /** Settings: dictation listens again when a task of the person's ends, until they turn the mic off. */
  keepListening: boolean;
  /** Dictation got the microphone back when Cloud voice ended, maybe in mid-sentence: the first one it hears waits in the box. */
  midSentence: boolean;
  /** The person typed the draft or was given it back: it outlives a closed bar, and dictation must not replace it. */
  typed: boolean;
  /** The draft has words the person typed since they opened the panel, and no button that lets the agent go on was pressed since. */
  typing: boolean;
  /** The last words dictation put in the draft: they go when the bar closes, also with the microphone off by then. */
  heard: string;
  /** The drawer open in the panel. Never over a question: it would push parts of the question out of the window. */
  drawer: Drawer | null;
  /** Earlier requests in this conversation, oldest first. */
  turns: Turn[];
  /** The conversation that ended before this prompt: the next request may go on from it, or start fresh. */
  earlier: { turns: Turn[]; as: Ending; fromAgent: boolean; mode: OverlayMode } | null;
  /** False while the agent itself waits for the desktop to go idle: only it can end that pause. */
  resumable: boolean;
  /** Where to return to when a pause ends. */
  resumeTo: Phase;
  /** What the agent may see, chosen in settings. */
  sharing: Sharing;
  /** The one app the current task shares, kept as it was when the task was sent. */
  shared: string | null;
  /**
   * The area agreement in force, while the bar lets the agent's clicks through: only the pill shows, and it can
   * be neither clicked nor opened. `null` when none holds.
   */
  hands: string | null;
  /** Shown on the pill when the core could not make the bar clickable again after an agreement. */
  handsNotice: string;
  /** Cloud voice as the bridge last said it is; off until the bridge says on. */
  liveVoice: LiveVoice;
  /** What voice could not pass on, shown on the pill for a few seconds over other voice and task lines; "" when none. */
  voiceAlert: string;
  /** `voiceAlert` answers a yes that came too early, so it goes with its question. */
  earlyYes: boolean;
  /** The request said while a task ran, which starts when the task ends by itself; `null` when none waits. */
  voiceNext: { text: string; count: number } | null;
  /** A number cloud voice read back, until it is answered. Its yes is no permission for a step. */
  voiceNumber: { id: string; question: string; note: string } | null;
  /** The model this task's run asks, as the bridge said when the run began; `null` until it says. */
  taskModel: TaskModel | null;
  /** True while the Demo model is selected in Settings, so the panel can surface a quick switch to a real model. */
  demo: boolean;
  /** True when the app was started with forced Demo (`OPENSKYDIVE_FAKE=1` / `--demo`), overriding any saved model. */
  demoForced: boolean;
  /** Whether touching the mouse or keyboard pauses the agent (Settings → Privacy and safety). */
  pauseOnInput: boolean;
  /** Settings: ask before risky steps. */
  confirmRisky: boolean;
  /** Settings: ask before every click or keystroke. It wins over confirmRisky when both are on. */
  confirmAll: boolean;
  /** The same as it was when the task that runs began: the bridge takes a change up with the next task. */
  inputPauses: boolean;
  /** Prerequisites missing for running real tasks, read from the Rust core. */
  setupGaps: SetupGaps;
  /** The global keys that do not work, read from the Rust core. */
  keyTrouble: KeyTrouble;
  /** UI language for onboarding banners, starter prompts, and recovery guidance. */
  uiLocale: UiLocale;
}

/** True whenever the scripted Demo agent runs, either because Demo is saved or forced via `--demo` / `OPENSKYDIVE_FAKE=1`. */
export const isDemoActive = (state: Pick<OverlayState, "demo" | "demoForced">): boolean => state.demo || state.demoForced;

export interface TaskModel {
  /** The configured provider/model, or the realtime model's name. */
  model: string;
  /** True when it is a realtime model picked in Settings. */
  brain: boolean;
}

/** The words so far while the person speaks, and whether a spoken "continue" would end the pause. */
export interface VoiceActivity {
  state: VoiceState;
  text: string;
  resumes: boolean;
}

export interface LiveVoice {
  reply?: string;
  provider?: VoiceProvider;
  /** The switch was clicked. The bridge has yet to confirm or refuse the request. */
  opening?: VoiceProvider;
  listening: boolean;
  on: boolean;
  connected: boolean;
  /** Its connection closed since voice was turned on, and none is open yet. */
  dropped?: true;
  /** Why the last try to connect failed; absent once it is connected. */
  failure?: string;
  /** What it does now; absent until the bridge says. */
  activity?: VoiceActivity;
  spentUsd: number;
  /** Why it is off when it was not turned off, or the last thing it heard and did. */
  note: string;
}

export type VoiceLink = "open" | "connecting" | "reconnecting";

/** How the voice that is on reaches its provider. A chat server is reached for each sentence: nothing stays open to it. */
export function voiceLink(voice: LiveVoice): VoiceLink {
  if (voice.connected || voice.provider === "asr-chat") return "open";
  return voice.dropped ? "reconnecting" : "connecting";
}

export const LIVE_VOICE_OFF: LiveVoice = { listening: false, on: false, connected: false, spentUsd: 0, note: "" };

/** What the person chose about cloud voice, which outlives a session, and whether choices could be saved or read. */
type KeptChoice =
  | { type: "ui/toggleVoiceSound" }
  | { type: "ui/talk"; talk: Talk }
  | { type: "ui/askGptLive"; asking: boolean }
  | { type: "ui/unsaved"; reason: string }
  | { type: "ui/settingsUnread"; detail: string };

type GuideAction =
  | { type: "ui/guideNext" }
  /** Something new was asked aloud over a finished guide: its pointers go. */
  | { type: "ui/endGuide" };

type MicAction =
  | { type: "ui/toggleMic" }
  /** The microphone of a finished task's pill was pressed. */
  | { type: "ui/listen" }
  /** Dictation heard words that do not run by themselves. */
  | { type: "ui/heldWords" }
  /** Cloud voice ended by itself: dictation may have the microphone, on the person's own opening or click. */
  | { type: "ui/micBack" }
  /** The person stopped cloud voice: dictation does not listen in its place. */
  | { type: "ui/micStopped" }
  /** The person wants a voice again after such a stop: the next opening may listen. */
  | { type: "ui/micWanted" };

/** A question may not be allowed where it is, or not yet. */
type AskAction =
  /** The pill had no room for the whole question. */
  | { type: "ui/tallQuestion"; id: string }
  /** A spoken yes came to a question that may not be allowed yet. */
  | { type: "ui/unseenYes" };

export type UiAction =
  /** `followUp`: a stopped task's turns stay, for the next request to go on from. */
  | { type: "ui/open"; followUp?: true }
  /** The box of a finished or stopped task takes a request of its own: nothing of that task goes with it. */
  | { type: "ui/newTask" }
  | { type: "ui/close" }
  | { type: "ui/submit"; task: string; text: string; at: number; fromAgent?: boolean; agentsMode?: OverlayMode | undefined }
  /** The box takes a task's place for a request that starts at once, after these turns; Cloud voice stays on. */
  | { type: "ui/makeWay"; turns: Turn[] }
  /** A task that ran before this page was loaded; `mode` is absent for a follow-up, which has none of its own. */
  | { type: "ui/pickUp"; task: string; text: string; at: number; fromAgent: boolean; mode?: OverlayMode }
  /** A new instruction for the task that runs, typed while it works. */
  | { type: "ui/steer"; text: string }
  | { type: "ui/stop" }
  | { type: "ui/dismiss"; fromAgent?: boolean }
  | MicAction
  | KeptChoice
  | AskAction
  | { type: "ui/openingVoice"; provider: VoiceProvider | null; note?: string }
  /** The voice that started with the bar was given up: it did not connect. */
  | { type: "ui/voiceNotConnected" }
  /** Text put in the input box for the person to run: a spoken task that cloud voice did not run by itself. */
  | { type: "ui/draft"; text: string }
  /** The person changed the words in the box to these. */
  | { type: "ui/typed"; text: string }
  /** The person pressed a button that lets the agent go on. */
  | { type: "ui/goOn" }
  | { type: "ui/setMode"; mode: OverlayMode }
  | { type: "ui/agentSetsMode"; mode: Mode }
  | { type: "ui/toggleDrawer"; drawer: Drawer }
  /** A past request put in the box as a new one, never as a follow-up of the task on screen. */
  | { type: "ui/reuse"; text: string }
  | { type: "ui/answer"; allow: boolean }
  /** The panel drew the question's picture, or could not. */
  | { type: "ui/pictureShown"; id: string }
  | { type: "ui/pictureFailed"; id: string }
  /** A part of the question has been wholly within the panel's visible scroll area. */
  | { type: "ui/partSeen"; id: string; part: AskPart }
  | GuideAction
  | { type: "ui/setPreferences"; chosen: Chosen }
  | { type: "ui/setupGaps"; gaps: SetupGaps }
  | { type: "ui/keyTrouble"; trouble: KeyTrouble }
  | { type: "ui/tick"; at: number }
  /** The seconds after a task ended are over: the bar settles, and a stopped task's notice goes if it offers no Resume. */
  | { type: "ui/settle" }
  /** The task just sent goes on with a stopped one: the bar shows what that one was asked. */
  | { type: "ui/resumes"; request: string }
  /** The voice alert `text` has been shown long enough; a newer one stays. */
  | { type: "ui/voiceAlertExpired"; text: string };

export type OverlayInput = AgentEvent | UiAction;

const RUNNING: readonly Phase[] = ["thinking", "working", "guiding", "paused", "confirm"];

export const isRunning = (phase: Phase): boolean => RUNNING.includes(phase);

/** Whether the panel says what setup still lacks. */
export const showsSetupGaps = (state: OverlayState): boolean => !isDemoActive(state) && hasSetupGaps(state.setupGaps) && !isRunning(state.phase);

export type Preferences = Partial<Pick<OverlayState, "micOn" | "keepListening" | "micAtOpen" | "mode" | "sharing" | "voiceApprovals" | "voiceSound" | "voicePictures" | "talkRead" | "demo" | "demoForced" | "pauseOnInput" | "confirmRisky" | "confirmAll" | "setupGaps" | "keyTrouble" | "uiLocale">>;

export function initialState(preferences: Preferences = {}): OverlayState {
  return {
    phase: "idle",
    mode: "act",
    agentsMode: undefined,
    micOn: true,
    voiceApprovals: true,
    voiceSound: true,
    voicePictures: {},
    talk: DICTATION,
    talkRead: true,
    asksGptLive: false,
    unsaved: "",
    task: null,
    request: "",
    sent: null,
    followUp: false,
    localSubmission: false,
    fromAgent: false,
    steering: null,
    instructions: [],
    draft: "",
    step: null,
    steps: [],
    guide: null,
    guides: [],
    guideIndex: 0,
    confirm: null,
    message: "",
    result: null,
    said: {},
    fresh: false,
    detail: "",
    startedAt: null,
    elapsedMs: 0,
    resumeTo: "thinking",
    resumable: true,
    sharing: { kind: "all" },
    shared: null,
    hands: null,
    handsNotice: "",
    liveVoice: LIVE_VOICE_OFF,
    voiceAlert: "",
    earlyYes: false,
    voiceNext: null,
    voiceNumber: null,
    taskModel: null,
    demo: false,
    demoForced: false,
    pauseOnInput: true,
    confirmRisky: false,
    confirmAll: false,
    inputPauses: true,
    setupGaps: NO_SETUP_GAPS,
    keyTrouble: NO_KEY_TROUBLE,
    uiLocale: "en",
    keepListening: false,
    ...preferences,
    view: "pill",
    focused: false,
    micAtOpen: preferences.micAtOpen ?? preferences.micOn ?? true,
    micTaken: false,
    invited: false,
    midSentence: false,
    typed: false,
    typing: false,
    heard: "",
    drawer: null,
    turns: [],
    earlier: null,
  };
}

/** Keeps the settings a person chose; forgets everything about the task. */
const toIdle = (state: OverlayState): OverlayState => ({
  ...initialState(),
  mode: state.mode,
  micOn: state.micOn,
  sharing: state.sharing,
  voiceApprovals: state.voiceApprovals,
  voiceSound: state.voiceSound,
  voicePictures: state.voicePictures,
  talk: state.talk,
  talkRead: state.talkRead,
  demo: state.demo,
  demoForced: state.demoForced,
  pauseOnInput: state.pauseOnInput,
  confirmRisky: state.confirmRisky,
  confirmAll: state.confirmAll,
  setupGaps: state.setupGaps,
  keyTrouble: state.keyTrouble,
  uiLocale: state.uiLocale,
  micAtOpen: state.micAtOpen,
  micTaken: state.micTaken,
  liveVoice: { ...state.liveVoice, listening: false },
  said: state.said,
  voiceAlert: state.voiceAlert,
  earlyYes: state.earlyYes,
  voiceNext: state.voiceNext,
  voiceNumber: state.voiceNumber,
  keepListening: state.keepListening,
  draft: state.typed ? state.draft : "",
  typed: state.typed,
});

/** How a task ended. */
export type Ending = "done" | "failed" | "stopped" | TaskResult;

/** How the task on the bar ended; null while none has. */
export function endingOf({ phase, result }: OverlayState): Ending | null {
  if (phase === "done") return result ?? "done";
  return phase === "failed" || phase === "stopped" ? phase : null;
}

/** What the bar says when a task was stopped. */
export const STOPPED = "Stopped";
/** Cloud voice never listens behind a closed bar, so it goes off with the task (`Controller.closeVoice`). */
export const STOPPED_WITH_VOICE = "Stopped. Cloud voice is off";

/**
 * A running task that was stopped says so; anything else just closes. The task itself is over, but the person's own can
 * be gone on from as a new task, by Resume or Follow up. Another agent's keeps nothing, whoever stopped it.
 */
function stopped(state: OverlayState): OverlayState {
  if (state.phase === "stopped") return state;
  if (!isRunning(state.phase)) return toIdle(state);
  const notice = { ...toIdle(state), phase: "stopped", message: state.liveVoice.on ? STOPPED_WITH_VOICE : STOPPED, view: "pill", fresh: true } as const;
  if (state.fromAgent) return notice;
  const turns = [...state.turns, { request: adoptedRequest(state), summary: STOPPED }];
  return { ...notice, turns, earlier: { turns, as: "stopped", fromAgent: false, mode: taskMode(state) } };
}

/** Whether your mouse and keyboard pause the task that runs: in Act, unless Settings say otherwise (`_hands_pause` in session.py). The demo has no hands to pause for. */
export const handsPause = (state: OverlayState): boolean => state.inputPauses && taskMode(state) === "act" && !isDemoActive(state);

/** The mode the task on the bar runs in. */
export const taskMode = (state: OverlayState): OverlayMode =>
  state.agentsMode === undefined ? state.mode : state.agentsMode;

/** Whether a task in this mode clicks and types. Dry run and Guide only read and show. */
const CLICKS: Readonly<Record<OverlayMode, boolean>> = { act: true, background: true, dry: false, guide: false };
export const clicks = (mode: OverlayMode): boolean => CLICKS[mode];

export const MODE_BUSY = "a task is on the bar, and the mode stays as it is until it ends. Try again then.";
export const MODE_LOOSER =
  "it is one that clicks nothing, and only the user can change that to act. For a task of your own, name its mode in run_task or begin.";

/** Why another agent may not set this mode now, in words for that agent. It may never make the person's mode one that clicks. */
export function modeRefusal(state: OverlayState, asked: Mode): string | null {
  if (isRunning(state.phase)) return MODE_BUSY;
  return clicks(asked) && !clicks(state.mode) ? MODE_LOOSER : null;
}

const picksMode = (state: OverlayState, mode: OverlayMode): OverlayState =>
  isRunning(state.phase) ? state : { ...state, mode, agentsMode: undefined, earlier: inMode(state.earlier, mode) };

/** A mode set since is the one Resume goes by. */
const inMode = (earlier: OverlayState["earlier"], mode: OverlayMode): OverlayState["earlier"] => (earlier === null ? null : { ...earlier, mode });

/** An agent's "act" leaves a mode that clicks as it is, so Background stays Background. The mode of its own ended task stays too: Retry goes by it. */
const agentSetsMode = (state: OverlayState, asked: Mode): OverlayState =>
  clicks(asked) || modeRefusal(state, asked) !== null ? state : { ...state, mode: asked, earlier: inMode(state.earlier, asked) };

/** Where a request can be typed: the prompt, or under the answer of a finished task. */
const TAKES_REQUEST: readonly Phase[] = ["prompt", "done", "failed"];
export const takesRequest = (phase: Phase): boolean => TAKES_REQUEST.includes(phase);

/** Whether a click on the mic, or its key, starts dictation: the mic is on, but a task ended since the last opening. */
export const awaitsInvite = (state: OverlayState): boolean => takesRequest(state.phase) && state.micOn && !state.invited;

/** GPT-Live is conversation only. Stop local task dictation as soon as the user requests it. */
export const blocksDictation = (voice: LiveVoice): boolean => voice.on || voice.opening === "gpt-live";

/** True from the click that turns cloud voice on until it is off again. */
export const voiceActive = ({ liveVoice }: OverlayState): boolean => liveVoice.on || liveVoice.opening !== undefined;

/** The voice the microphone starts now: Private mode has no cloud voice. */
export const talksThrough = ({ talk, sharing }: OverlayState): Talk => (sharing.kind === "all" ? talk : DICTATION);

/** The pictures ticked for a voice; none until the person ticks one. */
export const picturesOf = ({ voicePictures }: OverlayState, provider: VoiceProvider): VoicePictures => ({ task: false, idle: false, ...voicePictures[provider] });

/** Whether dictation is the person's voice, or fills in for a cloud voice that starts with the bar. */
const mayDictate = (state: OverlayState): boolean => {
  const { source, startsWithBar } = talksThrough(state);
  return state.talkRead && (source === "dictation" || startsWithBar);
};

/** Keep listening is for dictation, and for the person's own tasks: another agent's end invites nobody to talk. */
const listensAgain = (state: OverlayState): boolean => state.keepListening && !state.fromAgent && talksThrough(state).source === "dictation";

/** What is in the box without the words of a sentence that dictation has not finished. */
const withoutHeard = ({ typed, draft, heard }: OverlayState): string => (!typed && draft === heard ? "" : draft);

/** The microphone of a finished task's pill: dictation listens there, or stops, without the panel. */
function listen(state: OverlayState): OverlayState {
  if (!takesRequest(state.phase)) return state;
  // Off here is off for the next opening too, as with the panel's button.
  return takesDictation(state)
    ? { ...state, invited: false, micOn: false, draft: withoutHeard(state), heard: "" }
    : { ...state, invited: true, micOn: true, micTaken: false, midSentence: false };
}

/** A changed setting makes no quiet bar listen: the person opens it again or clicks. A bar that waits for the first answer goes on. */
const staysQuiet = (before: OverlayState, after: OverlayState): OverlayState =>
  before.talkRead && mayDictate(after) && !mayDictate(before) ? { ...after, invited: false } : after;

/** Whether dictated words are taken. Require an invitation even after success: talk in the room would then start another. */
export const takesDictation = (state: OverlayState): boolean =>
  mayDictate(state) && takesRequest(state.phase) && state.micOn && state.invited && !state.typed && !blocksDictation(state.liveVoice);

/** Words that went out leave the input; others the person typed stay in it. */
const sentDraft = (state: OverlayState, text: string): Pick<OverlayState, "draft" | "typed" | "typing"> =>
  state.typed && state.draft.trim() !== text ? { draft: state.draft, typed: true, typing: state.typing } : { draft: "", typed: false, typing: false };

/** Whether the person is in the middle of words in the box on screen: the keyboard then stays with the bar. */
export const isTyping = (state: OverlayState): boolean => state.typing && state.view === "panel";

/** Words as the input gives them back: it ends every line with \n. */
const boxed = (text: string): string => text.replace(/\r\n?/g, "\n");

/** Puts words back in the input, after any typed since. */
const giveBack = (state: OverlayState, text: string): Pick<OverlayState, "draft" | "typed"> =>
  ({ draft: boxed(state.draft === "" ? text : `${state.draft} ${text}`), typed: true });

/** The bar once these words went out. It keeps the keyboard while the person types others in the panel. */
function afterSending(state: OverlayState, text: string): OverlayState {
  const next = { ...toIdle(state), ...sentDraft(state, text) };
  return { ...next, focused: state.focused && isTyping(next) };
}

function submit(state: OverlayState, action: Extract<UiAction, { type: "ui/submit" }>): OverlayState {
  const text = action.text.trim();
  if (!takesRequest(state.phase) || text === "") return state;
  const { sharing } = state;
  // After a stop the task is gone, and Follow up keeps its turns: the follow-up runs as a new task, so nothing the
  // stopped one still says can reach it.
  const turns = state.task === null ? state.turns : [...state.turns, { request: adoptedRequest(state), summary: state.message, ...saysOf(state, "message", "summary") }];
  const fromAgent = action.fromAgent === true || (state.fromAgent && turns.length > 0);
  if (sharing.kind === "unpicked") {
    return { ...toIdle(state), phase: "failed", request: text, message: PICK_APP, detail: PICK_APP_DETAIL, turns, fromAgent, agentsMode: action.agentsMode };
  }
  return {
    ...afterSending(state, text),
    // The microphone session survives a typed task and follow-ups. Its first frame is reported only once.
    liveVoice: state.liveVoice,
    phase: "thinking",
    task: state.task ?? action.task,
    request: text,
    inputPauses: state.pauseOnInput,
    followUp: turns.length > 0,
    localSubmission: !action.fromAgent,
    fromAgent,
    agentsMode: action.agentsMode,
    turns,
    startedAt: action.at,
    shared: sharing.kind === "app" ? sharing.app : null,
  };
}

/** The page was loaded again in the middle of a task: it shows the task without the earlier turns, and takes no keyboard. */
function pickUp(state: OverlayState, { task, text, at, fromAgent, mode = state.mode }: Extract<UiAction, { type: "ui/pickUp" }>): OverlayState {
  if (state.task !== null) return state;
  const shared = state.sharing.kind === "app" ? state.sharing.app : null;
  // A plan that the person ran for real clicks, and their own mode still does not.
  const itsOwn = fromAgent || (clicks(mode) && !clicks(state.mode));
  const modes = itsOwn ? { agentsMode: mode } : { mode };
  return { ...toIdle(state), phase: "thinking", ...modes, inputPauses: state.pauseOnInput, task, request: text, startedAt: at, fromAgent, shared };
}

/** A guide the agent has finished explaining, its pointers still on screen while the person goes through them. */
export const guideFinished = (state: OverlayState): boolean => state.phase === "guiding" && state.message !== "";

/**
 * Whether a new instruction can be typed now: the agent still works on the task and the bar is not letting clicks
 * through. Not for a guide the agent has finished: nothing would read it.
 */
export const takesSteering = (state: OverlayState): boolean =>
  isRunning(state.phase) && state.hands === null && !guideFinished(state);

/**
 * What the task was asked, with the changes the agent read while it ran: what a retry runs, what a follow-up
 * recalls and what the history keeps. A change it never read is not in it (it was given back).
 */
export function adoptedRequest(state: OverlayState): string {
  const read = state.instructions.filter((given) => given.state === "read").map((given) => given.text);
  return [state.request, ...read.map((text) => `Changed while it ran: ${text}`)].join("\n\n");
}

/** What Retry sends the agent: what it was sent before, with the changes it read. */
export const askedAgain = (state: OverlayState): string => adoptedRequest(state.sent === null ? state : { ...state, request: state.sent });

/** A finished dry run of a request that makes sense alone; one that follows up on others would lose what it is about. */
export const canRunForReal = (state: OverlayState): boolean =>
  state.phase === "done" && state.turns.length === 0 && state.steps.some((step) => step.dry);

function steer(state: OverlayState, typed: string): OverlayState {
  const text = typed.trim();
  // One at a time: the next waits until the bridge has answered for this one.
  if (!takesSteering(state) || text === "" || state.steering?.state === "sending") return state;
  return { ...state, ...sentDraft(state, text), steering: { text, state: "sending", after: null } };
}

/**
 * The bridge's answer to a new instruction. Once taken, a question that was open is gone: the bridge answered it no
 * for the agent to plan again, so its Allow can no longer be pressed. A pause stays as it was.
 */
function steered(state: OverlayState, said: SteerState): OverlayState {
  const { steering } = state;
  if (said === "read") {
    // The agent reads every instruction it has taken at once, before its next step.
    if (!state.instructions.some((given) => given.after === null)) return state;
    const after = state.steps.length;
    const instructions = state.instructions.map((given) => (given.after === null ? { ...given, state: said, after } : given));
    const last = steering?.state === "taken" ? { ...steering, state: said, after } : steering;
    return { ...state, steering: last, instructions };
  }
  if (steering === null || steering.state !== "sending") return state;
  const answered = { ...steering, state: said };
  if (said === "not_taken") return { ...state, ...giveBack(state, answered.text), steering: answered };
  const next = { ...state, steering: answered, instructions: [...state.instructions, answered] };
  if (state.phase === "confirm") return { ...next, phase: "thinking" };
  // The pointers were for the old instruction: they go, and the agent's new ones take their place.
  if (state.phase === "guiding") return { ...next, phase: "thinking", guide: null, guides: [], guideIndex: 0 };
  if (state.phase === "paused" && state.resumeTo === "confirm") return { ...next, resumeTo: "thinking" };
  if (state.phase === "paused" && state.resumeTo === "guiding") {
    return { ...next, resumeTo: "thinking", guide: null, guides: [], guideIndex: 0 };
  }
  return next;
}

/**
 * The task ended before new words reached the agent: before the bridge answered for them, or taken but never read.
 * They are given back, to send as a follow-up, and are not among the changes the task was run with.
 */
function unsent(state: OverlayState): OverlayState {
  if (isRunning(state.phase)) return state;
  const unread = state.instructions.filter((given) => given.after === null);
  const sending = state.steering?.state === "sending" ? [state.steering] : [];
  const back = [...unread, ...sending].map((given) => given.text).join(" ");
  if (back === "") return state;
  const instructions = state.instructions.filter((given) => given.after !== null);
  return { ...state, ...giveBack(state, back), instructions, steering: { text: back, state: "ended", after: null } };
}

/** True once no more pointers can come: the known total is shown, or the agent has finished. */
export function guideComplete(state: OverlayState): boolean {
  const total = state.guide?.total ?? 0;
  if (total > 0) return state.guides.length >= total;
  return state.message !== "";
}

function nextGuide(state: OverlayState): OverlayState {
  if (state.phase !== "guiding") return state;
  const guideIndex = state.guideIndex + 1;
  const guide = state.guides[guideIndex];
  if (guide !== undefined) return { ...state, guideIndex, guide };
  return guideComplete(state) ? endGuide(state) : state;
}

export const GUIDE_FINISHED = "Guide finished";

const endGuide = (state: OverlayState): OverlayState =>
  ended({ ...state, phase: "done", guides: [], guideIndex: 0, message: state.message || GUIDE_FINISHED });

const reduceGuide = (state: OverlayState, action: GuideAction): OverlayState =>
  action.type === "ui/guideNext" ? nextGuide(state) : endGuide(state);

function addGuide(state: OverlayState, mark: GuideMark): OverlayState {
  const guides = [...state.guides, mark];
  return { ...state, phase: "guiding", guides, guide: guides[state.guideIndex] ?? mark };
}

function finish(state: OverlayState, summary: string, result: TaskResult | null): OverlayState {
  // A run that ends while its guide is paused leaves nothing to resume.
  const guiding = state.phase === "guiding" || (state.phase === "paused" && state.resumeTo === "guiding");
  if (guiding) return { ...state, phase: "guiding", message: summary || GUIDE_FINISHED };
  return ended({ ...state, phase: "done", result, message: summary, detail: "" });
}

/** The end of a task that ran to it. Only Keep listening makes dictation listen by itself then, and never after another agent's task. */
const ended = (state: OverlayState): OverlayState =>
  unsent({ ...state, fresh: true, invited: state.invited || listensAgain(state), guide: null, confirm: null });

function reuse(state: OverlayState, text: string): OverlayState {
  if (isRunning(state.phase)) return state;
  // The microphone is off: a sentence heard would replace the request and run.
  const box = { draft: boxed(text), typed: true };
  return { ...toIdle(state), ...box, liveVoice: state.liveVoice, micOn: false, micTaken: state.micOn || state.micTaken, phase: "prompt", view: "panel", focused: true };
}

function open(state: OverlayState, followUp: boolean): OverlayState {
  // While the bar lets clicks through, nothing the person could not click may open over the area.
  if (state.hands !== null) return state;
  const opened = { view: "panel", focused: true, invited: true, midSentence: false } as const;
  const mic = { micOn: state.micOn || state.micTaken, micTaken: false };
  if (state.phase === "idle") {
    const { liveVoice } = state;
    const note = sayOf(state, "voiceNote")?.code === NOT_CONNECTED ? "" : liveVoice.note;
    return { ...state, ...opened, ...mic, phase: "prompt", liveVoice: { ...liveVoice, note } };
  }
  // A stopped task is over: only Follow up keeps what the person said for the next request, until the prompt closes.
  if (state.phase === "stopped") {
    return { ...toIdle(state), ...opened, ...mic, phase: "prompt", turns: followUp ? state.turns : [], earlier: state.earlier };
  }
  if (followUp) return followsEarlier(state);
  // Opened while the task runs, it is to watch or steer: dictation waits for an opening after the end.
  return { ...state, ...opened, confirm: answeredFrom(state), invited: takesRequest(state.phase) };
}

type Earlier = NonNullable<OverlayState["earlier"]>;

const followsEarlier = (state: OverlayState): OverlayState =>
  state.earlier === null ? state : { ...state, turns: state.earlier.turns, fromAgent: state.earlier.fromAgent };

/** A question the person opens from the small bar leaves it small once it is answered. */
const answeredFrom = ({ confirm, view }: OverlayState): ConfirmRequest | null =>
  confirm === null || view === "panel" ? confirm : { ...confirm, returnTo: view };

const makeWay = (state: OverlayState, turns: Turn[]): OverlayState =>
  ({ ...toIdle(state), liveVoice: state.liveVoice, turns, voiceNext: null, phase: "prompt", view: "panel" });

/** The task the next request in the box goes on from, in the person's words; "" when it starts one of its own. */
export function followedUp(state: OverlayState): string {
  if (!takesRequest(state.phase)) return "";
  if (state.task !== null) return state.request;
  const last = state.turns.at(-1);
  return last === undefined ? "" : last.request;
}

/** The task that ended before this prompt, while the next request does not go on from it. */
export const offered = ({ turns, earlier }: OverlayState): Turn | undefined =>
  turns.length > 0 || earlier === null ? undefined : earlier.turns.at(-1);

/** The task the person stopped, while Resume can go on with it; none for any other, and for another agent's. */
export function resumable(state: OverlayState): { request: string; mode: OverlayMode } | undefined {
  if (state.earlier === null || state.earlier.as !== "stopped") return undefined;
  const turn = state.phase === "stopped" ? state.turns.at(-1) : offered(state);
  return turn && { request: turn.request, mode: state.earlier.mode };
}

/** The words in the box stay, typed or heard, and so does whether dictation listens. */
function newTask(state: OverlayState): OverlayState {
  if (followedUp(state) === "") return state;
  const { liveVoice, draft, heard, invited } = state;
  return { ...toIdle(state), liveVoice, draft, heard, invited, earlier: endedConversation(state), phase: "prompt", view: "panel", focused: true };
}

function endedConversation(state: OverlayState): Earlier | null {
  if (state.phase !== "done" && state.phase !== "failed") return state.earlier;
  // A request Private mode held back never became a task.
  const last = state.task === null ? [] : [{ request: adoptedRequest(state), summary: state.message, ...saysOf(state, "message", "summary") }];
  const turns = [...state.turns, ...last];
  return { turns, as: endingOf(state) ?? state.phase, fromAgent: state.fromAgent, mode: taskMode(state) };
}

/** The small bar is for a task that runs; one that ended is put away, and stays in History. */
function close(state: OverlayState): OverlayState {
  if (state.phase === "prompt") return toIdle(state);
  if (state.phase === "idle" || (state.view === "pill" && !state.focused)) return state;
  // Words heard so far go, as in a closed prompt.
  const draft = withoutHeard(state);
  if (state.view === "panel" && !isRunning(state.phase)) return { ...toIdle(state), draft };
  const confirm = state.confirm === null ? null : { ...state.confirm, folded: true };
  return { ...state, view: "pill", focused: false, invited: false, draft, confirm };
}

function settled(state: OverlayState): OverlayState {
  if (state.phase === "stopped" && state.turns.length === 0) return toIdle(state);
  return state.fresh ? { ...state, fresh: false } : state;
}

/** Stays until it is dismissed. The controller holds it back while a task has the bar. */
const settingsUnread = (state: OverlayState, detail: string): OverlayState => {
  const { focused, invited, turns } = state;
  return { ...toIdle(state), phase: "failed", message: SETTINGS_UNREAD, detail, view: state.phase === "prompt" ? "panel" : state.view, focused, invited, turns };
};

const openingVoice = (state: OverlayState, opening: VoiceProvider | null, note = ""): OverlayState =>
  ({ ...state, liveVoice: opening ? { ...LIVE_VOICE_OFF, opening, note } : LIVE_VOICE_OFF, voiceNext: null, voiceNumber: null });

/** The Settings switch for the microphone. Turned on, it never begins to listen by itself: the person opens or clicks. */
const setMic = (state: OverlayState, micOn: boolean): OverlayState =>
  ({ ...state, micOn, micAtOpen: micOn, micTaken: false, invited: state.invited && state.micOn });

/** `micOn` counts only when it changed: any other saved setting leaves the mic as the person set it in the panel. */
function setPreferences(state: OverlayState, { micOn = state.micAtOpen, ...chosen }: Chosen): OverlayState {
  // Cloud voice stays as the bridge says it is: the controller asks it off for Private mode, and the line and badge
  // go off when the bridge says it is off, never before.
  const liveVoice = chosen.sharing.kind === "all" ? state.liveVoice : { ...state.liveVoice, listening: false, note: "", reply: "" };
  const next = { ...(micOn === state.micAtOpen ? state : setMic(state, micOn)), ...chosen, liveVoice };
  // In a new prompt the person asked for it; under a result Keep listening may have.
  return state.keepListening && !next.keepListening && state.phase !== "prompt" ? { ...next, invited: false } : next;
}

function reduceKeptChoice(state: OverlayState, action: KeptChoice | AskAction): OverlayState {
  switch (action.type) {
    case "ui/toggleVoiceSound":
      return { ...state, voiceSound: !state.voiceSound };
    case "ui/talk":
      return staysQuiet(state, { ...state, talk: action.talk, talkRead: true });
    case "ui/askGptLive":
      return { ...state, asksGptLive: action.asking };
    case "ui/unsaved":
      return { ...state, unsaved: action.reason };
    case "ui/settingsUnread":
      return settingsUnread(state, action.detail);
    default:
      return reduceAsk(state, action);
  }
}

type Work = Extract<UiAction, { type: "ui/submit" | "ui/newTask" | "ui/resumes" | "ui/makeWay" | "ui/pickUp" | "ui/steer" }>;
const isWork = (action: Work | KeptChoice | AskAction): action is Work => ["ui/submit", "ui/newTask", "ui/resumes", "ui/makeWay", "ui/pickUp", "ui/steer"].includes(action.type);
const isGuideAction = (action: UiAction): action is GuideAction => ["ui/guideNext", "ui/endGuide"].includes(action.type);

/** What gives the bar a task or the task new words. */
function reduceWork(state: OverlayState, action: Work): OverlayState {
  switch (action.type) {
    case "ui/submit":
      return submit(state, action);
    case "ui/newTask":
      return newTask(state);
    case "ui/resumes":
      return { ...state, request: action.request, sent: state.request };
    case "ui/makeWay":
      return makeWay(state, action.turns);
    case "ui/pickUp":
      return pickUp(state, action);
    case "ui/steer":
      return steer(state, action.text);
  }
}

const reduceAsk = (state: OverlayState, action: AskAction): OverlayState =>
  action.type === "ui/tallQuestion" ? tallQuestion(state, action.id) : tooEarlyYes(state);

/**
 * A spoken yes that is not taken: the panel opens on a question that was not all seen, and the bar says what to do. One
 * waits for a pause to end, or for a new instruction on its way, which may withdraw the question.
 */
function tooEarlyYes(state: OverlayState): OverlayState {
  const { confirm, view, phase } = state;
  const { ask } = textIn(state.uiLocale).bar;
  if (confirm === null) return state;
  if (phase === "paused") return { ...state, voiceAlert: ask.yesPaused, earlyYes: false };
  if (phase !== "confirm") return state;
  if (canAllow(state)) return { ...state, voiceAlert: ask.yesBehindWords, earlyYes: false };
  const returnTo = view === "panel" ? confirm.returnTo : view;
  return { ...state, view: "panel", voiceAlert: unseenYes(confirm, state.uiLocale), earlyYes: true, confirm: { ...confirm, returnTo, unseenYes: confirm.unseenYes + 1 } };
}

const MIC_ACTIONS: readonly string[] = ["ui/listen", "ui/heldWords", "ui/toggleMic", "ui/micBack", "ui/micStopped", "ui/micWanted"] satisfies MicAction["type"][];
const isMicAction = (action: UiAction): action is MicAction => MIC_ACTIONS.includes(action.type);

/** The switch in the panel, and on a pill where a cloud voice is the picked one. */
function toggleMic(state: OverlayState): OverlayState {
  // On the pill nothing would show half a sentence that stays; the panel's box does, to edit or run.
  const draft = state.view === "pill" ? withoutHeard(state) : state.draft;
  // Turned on where a request is taken, the click is also the wish to talk.
  return { ...state, draft, micOn: !state.micOn, micTaken: false, midSentence: false, invited: takesRequest(state.phase) && state.view === "panel" };
}

function reduceMic(state: OverlayState, action: MicAction): OverlayState {
  if (action.type === "ui/micBack") return { ...state, micOn: true, micTaken: false, midSentence: true };
  if (action.type === "ui/listen") return listen(state);
  // Only the panel's box shows words that wait for Run, and why.
  if (action.type === "ui/heldWords") return takesRequest(state.phase) ? { ...state, view: "panel" } : state;
  if (action.type === "ui/micStopped") return { ...state, micOn: false, micTaken: false };
  if (action.type === "ui/micWanted") return { ...state, micTaken: state.micAtOpen && !state.micOn };
  return toggleMic(state);
}

const reduceAction = (state: OverlayState, action: UiAction): OverlayState =>
  isMicAction(action) ? reduceMic(state, action) : isGuideAction(action) ? reduceGuide(state, action) : reduceUi(state, action);

function reduceUi(state: OverlayState, action: Exclude<UiAction, MicAction | GuideAction>): OverlayState {
  switch (action.type) {
    case "ui/open":
      return open(state, action.followUp === true);
    case "ui/close":
      return close(clearReply(state));
    case "ui/setPreferences":
      return staysQuiet(state, setPreferences(state, action.chosen));
    case "ui/setupGaps":
      return { ...state, setupGaps: action.gaps };
    case "ui/keyTrouble":
      return { ...state, keyTrouble: action.trouble };
    case "ui/draft":
      // The prompt, or a finished task's box, where words run as its follow-up.
      return takesRequest(state.phase) ? { ...state, draft: boxed(action.text), typed: false } : state;
    case "ui/typed": {
      const typed = action.text.trim() !== "";
      return { ...state, draft: action.text, typed, typing: typed, focused: state.focused || typed };
    }
    case "ui/goOn":
      return { ...state, typing: false };
    case "ui/stop":
      return stopped(state);
    case "ui/dismiss":
      return toIdle(state);
    case "ui/settle":
      return settled(state);
    case "ui/openingVoice":
      return openingVoice(state, action.provider, action.note);
    case "ui/voiceNotConnected":
      return notConnected(state);
    case "ui/setMode":
      return picksMode(state, action.mode);
    case "ui/agentSetsMode":
      return agentSetsMode(state, action.mode);
    case "ui/toggleDrawer":
      return { ...state, drawer: state.drawer === action.drawer ? null : action.drawer };
    case "ui/reuse":
      return reuse(state, action.text);
    case "ui/answer":
      // A no counts in a pause too: the step does not run, and the pause stays.
      if (!action.allow && state.phase === "paused" && state.resumeTo === "confirm")
        return { ...state, resumeTo: "thinking", confirm: null, ...viewAfterQuestion(state, state.confirm) };
      if (state.phase !== "confirm" || (action.allow && !canAllow(state))) return state;
      return { ...state, phase: "thinking", confirm: null, ...viewAfterQuestion(state, state.confirm) };
    case "ui/pictureShown":
    case "ui/pictureFailed":
      return pictureDrawn(state, action.id, action.type === "ui/pictureShown" ? "shown" : "missing");
    case "ui/partSeen":
      return partSeen(state, action.id, action.part);
    case "ui/voiceAlertExpired":
      return state.voiceAlert === action.text && action.text !== "" ? { ...state, voiceAlert: "" } : state;
    case "ui/tick":
      return tick(state, action.at);
    default:
      return isWork(action) ? reduceWork(state, action) : reduceKeptChoice(state, action);
  }
}

/** Whether the agent waits for the person: paused, asked, or done with a guide they still go through. */
const waitsForPerson = (state: OverlayState): boolean => state.phase === "paused" || state.phase === "confirm" || guideFinished(state);

/** The time a task takes; none passes while it waits for the person. */
function tick(state: OverlayState, at: number): OverlayState {
  if (!isRunning(state.phase) || state.startedAt === null) return state;
  if (waitsForPerson(state)) return { ...state, startedAt: at - state.elapsedMs };
  return { ...state, elapsedMs: Math.max(0, at - state.startedAt) };
}

/** Once a question is over, the panel opened for it goes back to the view before, unless the person is typing in it. */
const viewAfterQuestion = (state: OverlayState, asked: ConfirmRequest | null): Pick<OverlayState, "view" | "focused"> =>
  isTyping(state) || asked?.returnTo == null ? { view: state.view, focused: state.focused } : { view: asked.returnTo, focused: false };

/** True while the panel is on screen with the open question in it, so its picture can be in the page. */
const panelShowsQuestion = (state: OverlayState): boolean => state.phase === "confirm" && state.view === "panel";

/** Once missing, a picture stays missing: only a new question can bring the allow button back. */
function pictureDrawn(state: OverlayState, id: string, picture: "shown" | "missing"): OverlayState {
  const { confirm } = state;
  if (confirm === null || confirm.id !== id || confirm.picture === "none" || confirm.picture === "missing") return state;
  if (!panelShowsQuestion(state) || confirm.picture === picture) return state;
  return { ...state, confirm: { ...confirm, picture } };
}

/** A question too long for the pill is answered in the panel, as one with a picture is, once the person opens it. */
function tallQuestion(state: OverlayState, id: string): OverlayState {
  const { confirm, view } = state;
  if (confirm === null || confirm.id !== id || view === "panel") return state;
  return shownToAnswer({ ...state, confirm: { ...confirm, tall: true } });
}

/** Whether the open question may be answered aloud: the bridge offers it to the voice under the same terms. */
const answeredAloud = ({ liveVoice, voiceApprovals, sharing }: OverlayState): boolean =>
  liveVoice.on && isVoiceEar(liveVoice.provider) && voiceApprovals && sharing.kind === "all";

/**
 * A question that may be allowed in the panel alone opens there when the person may answer it aloud: they may never touch
 * the bar, and a yes to a question on the pill could not count. It takes no keyboard, and goes back once answered. One that
 * they made small stays so.
 */
function shownToAnswer(state: OverlayState): OverlayState {
  const { confirm, view } = state;
  if (confirm === null || view === "panel" || confirm.folded || !panelOnly(confirm) || !answeredAloud(state)) return state;
  return { ...state, view: "panel", confirm: { ...confirm, returnTo: view } };
}

/** A part counts as seen only for the open question, while the panel shows it, with its picture drawn if it has one. */
function partSeen(state: OverlayState, id: string, part: AskPart): OverlayState {
  const { confirm } = state;
  if (confirm === null || confirm.id !== id || !drawnInFull(confirm) || !panelShowsQuestion(state)) return state;
  if (confirm.seen.includes(part)) return state;
  return { ...state, confirm: { ...confirm, seen: [...confirm.seen, part] } };
}

/**
 * A picture the panel no longer shows (collapsed to the pill, or the question paused) is let go of by the view:
 * it goes back to `pending` and nothing of it counts as seen until it is drawn and seen again.
 */
function letGoOfPicture(state: OverlayState): OverlayState {
  const { confirm } = state;
  if (confirm === null || panelShowsQuestion(state)) return state;
  if (confirm.picture !== "shown" && confirm.seen.length === 0) return state;
  return { ...state, confirm: { ...confirm, picture: confirm.picture === "shown" ? "pending" : confirm.picture, seen: [] } };
}

function confirmOf(event: Extract<AgentEvent, { type: "confirm" }>): ConfirmRequest {
  // Text sent but past its limits makes the question one whose parts cannot all be shown: never "no text".
  const broken =
    (event.screen_text !== undefined && !isScreenText(event.screen_text)) || (event.target !== undefined && !isTarget(event.target));
  const sent = event.preview !== undefined || broken;
  const preview = sent && !broken && isPreviewDataUrl(event.preview) ? event.preview : null;
  const whole = event.whole === true;
  const picture = !sent ? "none" : preview === null ? "missing" : "pending";
  return {
    id: event.id,
    question: event.question,
    allow: event.allow,
    say: event.say,
    preview,
    picture,
    screenText: isScreenText(event.screen_text) ? [...event.screen_text] : [],
    target: isTarget(event.target) ? event.target : null,
    seen: [],
    returnTo: null,
    tall: whole,
    unseenYes: 0,
    folded: false,
  };
}

function reduceHeard(state: OverlayState, event: Extract<AgentEvent, { type: "heard" }>): OverlayState {
  return takesDictation(state) ? { ...state, draft: event.text, heard: event.text } : state;
}

/** Notes which of the bridge's sentences the texts of `next` are: each that is the named field of the event. */
function withSaid<Field extends string>(next: OverlayState, event: Record<Field, string> & Pick<AgentEvent, "say">, fields: Partial<Record<SaidText, Field>>): OverlayState {
  const known = (Object.entries(fields) as [SaidText, Field][]).flatMap(([name, field]) => {
    const say = event.say?.[field];
    return say === undefined || textOf(next, name) !== event[field] ? [] : [[name, { text: event[field], say }]];
  });
  return known.length === 0 ? next : { ...next, said: { ...next.said, ...Object.fromEntries(known) } };
}

/** Which of the bridge's sentences this text is; null for anyone else's words. */
export function sayOf(state: OverlayState, name: SaidText): Say | null {
  const known = state.said[name];
  return known !== undefined && known.text === textOf(state, name) ? known.say : null;
}

/** The same for a text that is kept as `field` of something else. */
const saysOf = (state: OverlayState, name: SaidText, field: string): Pick<Turn, "say"> => {
  const say = sayOf(state, name);
  return say === null ? {} : { say: { [field]: say } };
};

function reduceTaskEvent(
  state: OverlayState,
  event: Exclude<AgentEvent, { type: "heard" | "hands" | "live_voice" | "voice_intent" | "voice_request" | "voice_steer" | "voice_answer" | "voice_cut" | "voice_ready" | "voice_listening" | "voice_activity" | "voice_audio" | "voice_queue" | "voice_number" | "voice_alert" | "voice_reply" | "helper_ended" | "model_access_wanted" }>,
): OverlayState {
  if (event.task !== state.task || !isRunning(state.phase)) return state;
  switch (event.type) {
    // Once a guide is on screen it stays there while the agent goes on looking and thinking.
    // A hold ("Holding…" while the user speaks, or a pause) stays on screen until "resumed": the model call or step
    // under way when it began may still finish, and comes back after it (v7, 2026-12-21: the text was gone at once).
    case "thinking":
      if (state.phase === "paused") return state.resumeTo === "guiding" ? state : { ...state, resumeTo: "thinking" };
      return state.phase === "guiding" ? state : { ...state, phase: "thinking" };
    case "step": {
      const step: StepRecord = { n: event.n, title: event.title, dry: event.dry, say: event.say };
      if (state.phase === "paused") {
        const resumeTo = state.resumeTo === "guiding" ? "guiding" : "working";
        return { ...state, resumeTo, step, steps: [...state.steps, step] };
      }
      const phase = state.phase === "guiding" ? "guiding" : "working";
      return { ...state, phase, step, steps: [...state.steps, step] };
    }
    case "guide": {
      const { type: _type, task: _task, ...mark } = event;
      return addGuide(state, mark);
    }
    case "confirm": {
      // One that follows another in a panel opened for that goes back to the same view.
      const confirm = { ...confirmOf(event), returnTo: state.confirm === null ? null : state.confirm.returnTo };
      return shownToAnswer({ ...state, phase: "confirm", confirm });
    }
    case "paused":
      return withSaid({
        ...state,
        phase: "paused",
        message: event.reason,
        resumable: event.resumable,
        resumeTo: state.phase === "paused" ? state.resumeTo : state.phase,
      }, event, { message: "reason" });
    case "resumed":
      return state.phase === "paused" ? { ...state, phase: state.resumeTo, message: "" } : state;
    case "keys":
    case "pointer":
      return state;
    case "steer":
      return steered(state, event.state);
    case "task_model":
      return { ...state, taskModel: { model: event.model, brain: event.brain } };
    case "done":
      return withSaid(finish(state, event.summary, event.result ?? null), event, { message: "summary" });
    case "failed":
      return withSaid(ended({ ...state, phase: "failed", message: event.reason, detail: event.detail }), event, { message: "reason", detail: "detail" });
    case "stopped":
      return stopped(state);
  }
}

const isUiAction = (input: OverlayInput): input is UiAction => input.type.startsWith("ui/");

/** Events of the task that end the agreement; the core puts the bar back before they come, and so does this. */
const ENDS_HANDS: readonly AgentEvent["type"][] = ["confirm", "failed", "done", "stopped", "paused"];

/** True while the open question is shown, or paused on. */
const asking = (state: OverlayState): boolean =>
  state.phase === "confirm" || (state.phase === "paused" && state.resumeTo === "confirm");

function reduceHands(state: OverlayState, event: Extract<AgentEvent, { type: "hands" }>): OverlayState {
  const noticed = event.notice === undefined ? state : withSaid({ ...state, handsNotice: event.notice }, { ...event, notice: event.notice }, { handsNotice: "notice" });
  if (event.state === "free") return noticed.hands === event.agreement ? { ...noticed, hands: null } : noticed;
  // Never over a question: its buttons could not be clicked.
  if (event.task !== state.task || !isRunning(state.phase) || asking(state)) return noticed;
  return { ...noticed, hands: event.agreement, view: "pill", focused: false };
}

/** A drawer shows only in the panel, and gives way to a question. */
function closeDrawer(state: OverlayState): OverlayState {
  const panel = state.phase === "prompt" || (state.phase !== "idle" && state.view === "panel");
  return state.drawer === null || (panel && state.phase !== "confirm") ? state : { ...state, drawer: null };
}

/** "Say yes again" is true only while its question is asked: not once it was answered, withdrawn, replaced or paused on. */
function dropStaleYes(state: OverlayState): OverlayState {
  const { confirm, phase, earlyYes } = state;
  const asks = phase === "confirm" && confirm !== null && confirm.unseenYes > 0;
  return asks || !earlyYes ? state : { ...state, voiceAlert: "", earlyYes: false };
}

const letGoOfMic = (state: OverlayState): OverlayState =>
  state.micAtOpen || state.invited || !(state.micOn || state.micTaken) ? state : { ...state, micOn: false, micTaken: false };

/** Nobody types in a box that is not on screen: opened again, the panel takes the keyboard anew. */
const endTyping = (state: OverlayState): OverlayState => (state.typing && state.view !== "panel" ? { ...state, typing: false } : state);

/** The question before a GPT-Live session goes once the session starts, or could not start from here any more. */
const endAsk = (state: OverlayState): OverlayState => {
  const { asksGptLive, phase, view } = state;
  const stays = takesRequest(phase) && view === "panel" && talksThrough(state).source === "gpt-live" && !voiceActive(state);
  return !asksGptLive || stays ? state : { ...state, asksGptLive: false };
};

/** What must hold after every change of phase or view. */
const settle = (state: OverlayState): OverlayState => endAsk(closeDrawer(letGoOfPicture(letGoOfMic(dropStaleYes(endTyping(state))))));

function reduceListening(state: OverlayState): OverlayState {
  if (!state.liveVoice.on || state.sharing.kind !== "all" || state.phase === "idle") return state;
  return { ...state, liveVoice: { ...state.liveVoice, listening: true, note: "" } };
}

function reduceActivity(state: OverlayState, { state: now, text, resumes }: Extract<AgentEvent, { type: "voice_activity" }>): OverlayState {
  return state.liveVoice.on ? { ...state, liveVoice: { ...state.liveVoice, activity: { state: now, text, resumes } } } : state;
}

/** The words an event puts on the bar for a few seconds, if it is one that does. */
export const alertIn = (event: AgentEvent): string | null => (event.type === "helper_ended" ? event.reason : event.type === "voice_alert" ? event.text : null);

function reduceAlert(state: OverlayState, event: Extract<AgentEvent, { type: "helper_ended" | "voice_alert" }>): OverlayState {
  if (event.type === "helper_ended") return withSaid({ ...state, voiceAlert: event.reason, earlyYes: false, voiceNumber: null }, event, { alert: "reason" });
  return state.liveVoice.on && event.text !== "" ? withSaid({ ...state, voiceAlert: event.text, earlyYes: false }, event, { alert: "text" }) : state;
}

function reduceQueue(state: OverlayState, { text, count }: Extract<AgentEvent, { type: "voice_queue" }>): OverlayState {
  const voiceNext = count > 0 && text !== "" ? { text, count } : null;
  return state.liveVoice.on ? { ...state, voiceNext } : state;
}

function reduceNumber(state: OverlayState, event: Extract<AgentEvent, { type: "voice_number" }>): OverlayState {
  const { id, question, note } = event;
  if (!state.liveVoice.on) return state;
  return withSaid({ ...state, voiceNumber: id === "" ? null : { id, question, note } }, event, { number: "question", numberNote: "note" });
}

/** The bridge's notes on a whole instruction that was heard and not passed on: the person can check its words and send them. */
const LOST_INSTRUCTION: ReadonlySet<string> = new Set(["voiceSaid.undelivered", "voiceSaid.linkLost", "voiceSaid.timedOut"]);

/** Whether the note says that the instruction was lost, and the bar has told its words. */
const lostInstruction = (state: OverlayState, { say, heard }: Extract<AgentEvent, { type: "voice_intent" }>): boolean =>
  LOST_INSTRUCTION.has(String(say?.["note"]?.code)) && sayOf(state, "alert")?.values["words"] === heard;

const FOR_OTHERS = [
  "voice_ready", "voice_audio", "voice_cut", // consumed by native audio
  "voice_request", "voice_steer", "voice_answer", // the controller sends them, as typed text or as the question's buttons would
  "model_access_wanted", // for the core alone
] as const;
const isForOthers = (input: OverlayInput): input is Extract<AgentEvent, { type: (typeof FOR_OTHERS)[number] }> =>
  (FOR_OTHERS as readonly string[]).includes(input.type);

/** The whole behaviour of the overlay: what it shows after each thing that happens. */
export function reduce(state: OverlayState, input: OverlayInput): OverlayState {
  if (isUiAction(input)) return settle(reduceAction(state, input));
  if (input.type === "live_voice") return reduceLiveVoice(state, input);
  if (isVoicePanel(input)) return reduceVoicePanel(state, input);
  if (input.type === "helper_ended" || input.type === "voice_alert") return reduceAlert(state, input);
  if (input.type === "voice_intent") {
    const liveVoice = { ...state.liveVoice, note: intentNote(input, state.uiLocale) };
    // A lost instruction can be reviewed and sent manually. Never turn a transcript into a command.
    if (input.intent === "start_task" && !input.done && input.say?.["note"]?.code === "voiceSaid.notSubmitted" &&
        input.heard.trim() && takesRequest(state.phase) && liveVoice.on && state.sharing.kind === "all" &&
        !state.confirm && !state.draft && !state.fromAgent && !state.voiceNext) {
      return { ...state, liveVoice, ...giveBack(state, input.heard) };
    }
    if (input.intent === "pause" && input.done && input.heard.trim() && state.phase === "paused" &&
        liveVoice.on && state.sharing.kind === "all" && !state.confirm && !state.draft && !state.fromAgent &&
        !state.hands && state.steering?.state !== "sending" && lostInstruction(state, input)) {
      const note = textIn(state.uiLocale).bar.change.lost;
      return { ...state, liveVoice: { ...liveVoice, note }, ...giveBack(state, input.heard) };
    }
    return { ...state, liveVoice };
  }
  if (input.type === "voice_listening") return reduceListening(state);
  if (input.type === "voice_activity") return reduceActivity(state, input);
  if (isForOthers(input)) return state;
  if (input.type === "heard") return reduceHeard(state, input);
  if (input.type === "hands") return settle(reduceHands(state, input));
  // The bar takes clicks again before a question or an ending is shown.
  const ready = ENDS_HANDS.includes(input.type) && input.task === state.task && state.hands !== null ? { ...state, hands: null } : state;
  const next = settle(closeStaleConfirm(ready.confirm, reduceTaskEvent(ready, input)));
  // A local progress snapshot belongs only to this task and pause state.
  if (state.voiceAlert && input.task === state.task) {
    const code = sayOf(state, "alert")?.code;
    if ((code === "voiceSaid.taskRunning" || code === "voiceSaid.taskPaused") &&
        (ENDS_HANDS.includes(input.type) || (input.type === "resumed" && code === "voiceSaid.taskPaused"))) {
      return { ...next, voiceAlert: "" };
    }
  }
  return next;
}

/**
 * A question is open only while it is asked, or paused on; once the task moves on, it and its picture go, and the
 * view it opened goes back to the one the person had.
 */
function closeStaleConfirm(before: ConfirmRequest | null, state: OverlayState): OverlayState {
  if (state.phase === "confirm" || (state.phase === "paused" && state.resumeTo === "confirm")) return state;
  const shown = state.phase === "idle" ? state : viewAfterQuestion(state, before);
  if (state.confirm === null && shown.view === state.view) return state;
  return { ...state, confirm: null, view: shown.view, focused: shown.focused };
}

/** The voice that started with the bar did not connect. */
const NOT_CONNECTED = "bar.said.voiceNotConnected";
/** The core says it when the agent goes away with voice on (agent.rs). */
const LOST_WITH_AGENT = "bar.said.voiceLost";

function notConnected(state: OverlayState): OverlayState {
  const text = textIn("en").bar.said.voiceNotConnected;
  return { ...state, liveVoice: { ...LIVE_VOICE_OFF, note: text }, said: { ...state.said, voiceNote: { text, say: { code: NOT_CONNECTED, values: {} } } } };
}

/** The bridge started after voice was lost says "off" without a reason: the loss stays readable. */
function voiceNote(state: OverlayState, event: Extract<AgentEvent, { type: "live_voice" }>): string {
  const lost = [NOT_CONNECTED, LOST_WITH_AGENT].includes(String(sayOf(state, "voiceNote")?.code));
  return !event.on && !event.reason && lost ? state.liveVoice.note : event.reason;
}

/** What voice was doing stays while it is on; the next session starts without it. */
const keptActivity = (on: boolean, { activity }: LiveVoice): Pick<LiveVoice, "activity"> => (on && activity ? { activity } : {});

/** What is known of a connection that is not open. */
function unconnected({ on, connected, reason, say }: Extract<AgentEvent, { type: "live_voice" }>, before: LiveVoice): Pick<LiveVoice, "dropped" | "failure"> {
  if (!on || connected) return {};
  const failed = say?.["reason"] === undefined ? reason.startsWith("Voice connection failed.") : say["reason"].code === "voiceLink.failed"; // an old bridge sends no code
  const failure = failed ? reason : before.failure;
  return { ...(before.connected || before.dropped ? { dropped: true } : {}), ...(failure === undefined ? {} : { failure }) };
}

const withMicTaken = (state: OverlayState): OverlayState => ({ ...state, micOn: false, micTaken: state.micTaken || state.micOn });

type VoicePanelEvent = Extract<AgentEvent, { type: "voice_reply" | "voice_queue" | "voice_number" }>;
const isVoicePanel = (event: AgentEvent): event is VoicePanelEvent =>
  event.type === "voice_reply" || event.type === "voice_queue" || event.type === "voice_number";

function clearReply(state: OverlayState): OverlayState {
  return state.liveVoice.reply ? { ...state, liveVoice: { ...state.liveVoice, reply: "" } } : state;
}

function keptReply(on: boolean, provider: VoiceProvider | undefined, { reply }: LiveVoice): Pick<LiveVoice, "reply"> {
  return on && provider === "asr-chat" && reply ? { reply } : {};
}

function reduceVoicePanel(state: OverlayState, event: VoicePanelEvent): OverlayState {
  if (event.type === "voice_queue") return reduceQueue(state, event);
  if (event.type === "voice_number") return reduceNumber(state, event);
  const { liveVoice, sharing } = state;
  if (!liveVoice.on || liveVoice.provider !== "asr-chat" || sharing.kind !== "all") return state;
  return { ...state, liveVoice: { ...liveVoice, reply: event.text } };
}

function reduceLiveVoice(state: OverlayState, event: Extract<AgentEvent, { type: "live_voice" }>): OverlayState {
  // What the bridge says, even in Private mode: a line that says on while Private is chosen must show it is on.
  const { on } = event;
  // A cold bridge announces "off" before it processes the queued request. It can still be cancelled.
  const { opening } = state.liveVoice;
  if (opening && !on && !event.reason) return state;
  const provider = event.voice_provider ?? opening ?? (on && state.liveVoice.on ? state.liveVoice.provider : undefined);
  const liveVoice = {
    ...keptReply(on, provider, state.liveVoice),
    ...(provider ? { provider } : {}), ...keptActivity(on, state.liveVoice), ...unconnected(event, state.liveVoice), on, listening: on && state.liveVoice.listening,
    connected: on && event.connected, spentUsd: event.spent_usd, note: voiceNote(state, event),
  };
  const next = { ...(on ? withMicTaken(state) : state), liveVoice, ...(on ? {} : { voiceNext: null, voiceNumber: null }) };
  return withSaid(next, event, { voiceNote: "reason", voiceFailure: "reason" });
}

/** What was heard and done, as the bar shows it: the user's words, then what voice did with them. */
function intentNote(event: Extract<AgentEvent, { type: "voice_intent" }>, locale: UiLocale): string {
  const text = textIn(locale).cloudVoice;
  const note = wordsOf(event, "note", locale);
  const heard = (outcome: string): string => (event.heard === "" ? outcome : fill(text.heard, { words: heardWords(event.heard), outcome }));
  if (event.intent === "cancel_next") return heard(text.cancelledNext);
  const intent = Object.hasOwn(text.intents, event.intent) ? text.intents[event.intent as keyof typeof text.intents] : event.intent;
  const what = event.intent === "answer" && event.done ? note || intent : event.text === "" ? intent : `${intent} "${inSentenceCase(event.text)}"`;
  return heard(event.done ? what : fill(text.notDone, { outcome: what, reason: note }));
}
