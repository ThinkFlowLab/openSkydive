import { submittedFromBar } from "../core/windowEffects";
import {
  adoptedRequest,
  askedAgain,
  alertIn,
  canAllow,
  canRunForReal,
  replaceableVoiceRequest,
  clicks,
  guideFinished,
  initialState,
  isRunning,
  resumable,
  modeRefusal,
  reduce,
  SETTINGS_UNREAD,
  picturesOf,
  dictationReady,
  takesDictation,
  talksThrough,
  type Talk,
  takesSteering,
  taskMode,
  type OverlayInput,
  type OverlayState,
  type Phase,
  type Preferences,
  type SetupGaps,
  type Chosen,
  type VoicePictures,
} from "../core/overlayState";
import { reasonOf, wordsOf, type Said } from "../core/said";
import type { KeyTrouble } from "../core/shortcuts";
import { textIn } from "../i18n";
import { OVERLAY_UI, agentMode, isVoiceEar, parseEvent, type AgentCommand, type AgentEvent, type Mode, type OverlayMode, type VoiceEar, type VoiceOffWhy, type VoiceProvider } from "../core/protocol";
import type { AgentTransport } from "../transport/transport";
import type { Intent, Pane, PanelIntent } from "../core/intent";
import { routeShortcut } from "../core/shortcutRouter";
import type { Hearing } from "./voice";
import { detectLanguage, systemSpeaker, type AnswerSpeaker } from "./speak";
import { messageWords, questionOf } from "./ownWords";

const TICK_MS = 1000;
/** How long the bar shows how a task ended before it settles; a stopped task that cannot be followed up then goes away. */
export const NOTICE_MS = 4000;
/** The same for a finished task: its result is there to read. */
export const RESULT_MS = 8000;
/** How long the pill shows what voice could not pass on. */
export const VOICE_ALERT_MS = 4000;
/** How long a voice that started with the bar may take to connect before dictation gets the microphone back. */
export const VOICE_CONNECT_MS = 10_000;
/** The same while the bridge is still connecting: longer than its own limits, 15 s to connect and 15 s to set up. */
export const VOICE_CONNECT_MAX_MS = 32_000;
/** The bridge tells of a failure first and gives the sentence it was for right after: voice goes off once that is here. */
export const VOICE_DRAFT_MS = 500;
/** How long dictation must hear quiet before Cloud voice takes its microphone: longer than a pause inside a sentence. */
export const QUIET_MS = 1800;
/** How long Cloud voice waits for that in a room that is never quiet. It then takes no sentence that may be under way. */
export const QUIET_WAIT_MS = 10_000;

type LiveVoiceEvent = Extract<AgentEvent, { type: "live_voice" }>;

/** A bridge that still connects gives no reason. */
const failedToConnect = ({ connected, reason }: LiveVoiceEvent): boolean => !connected && reason !== "";

type VoiceStart = Extract<AgentCommand, { type: "set_live_voice"; on: true }>;

/** The task that runs, as the core tells a page that was loaded again (src-tauri/src/live_task.rs). */
export interface LiveTask {
  command: { task: string; text: string; mode?: Mode; background?: boolean };
  fromAgent: boolean;
  elapsedMs: number;
  events: unknown[];
}

/** Saves cloud voice as the person leaves it. `on(null)`: turned off, so it does not start with the bar. */
export interface VoiceKeeper {
  on: (source: VoiceEar | null) => Promise<void>;
  pictures: (source: VoiceProvider, pictures: VoicePictures) => Promise<void>;
}

export interface ControllerDeps {
  transport: AgentTransport;
  render: (state: OverlayState) => void;
  clock: () => number;
  newTaskId: () => string;
  /** Shows the Settings window on a pane; the overlay itself does not change. */
  openPane: (pane: Pane) => void;
  /** Opens the setup / permissions wizard window. */
  openWelcome?: () => void;
  /** Switches the saved model to Demo from the overlay panel. */
  useDemo?: () => Promise<void>;
  /** Tells the core the overlay did not take up another agent's waiting request, so that agent hears it now. */
  declineRemote?: (request: string) => void;
  /** Tells the agent whose request to set the mode this is that it was taken (null), or why not. */
  answerMode?: (request: string, refusal: string | null) => void;
  /** Keeps the speaker button's choice for the next start. */
  saveVoiceSound?: (on: boolean) => void;
  /** The person opened the bar, so a task may follow. */
  getReady?: () => void;
  /** The cloud voice that starts when the person opens the bar, or null for dictation. */
  voiceOnOpen?: () => Promise<VoiceProvider | null>;
  /** What dictation hears, which has the microphone before Cloud voice does. */
  dictationHears?: () => Hearing;
  keepVoice?: Pick<VoiceKeeper, "on"> | undefined;
  /** Saves the mode the person picked, for the next start. */
  keepMode?: ((mode: OverlayMode) => Promise<void>) | undefined;
  preferences?: Preferences;
  /** What the core has yet to say about a settings file it could not read; it says it once. */
  unreadSettings?: (() => Promise<Said | null>) | undefined;
  /** The overlay's part of the settings in force. */
  settingsNow?: (() => Promise<Chosen>) | undefined;
  /** Reads the final answer and each question aloud when the person turned that on (`speak.ts`). */
  speaker?: AnswerSpeaker;
  /** "My language" when set (not "auto"); otherwise the reading follows the text. */
  speakLanguage?: () => string | undefined;
}

/** The first key of the pause shortcut may pause the task by itself: its last key, no later than this, means Pause. */
export const PAUSE_KEY_MS = 1000;

/** Nothing is on the bar that the card about the settings would cover. */
const RESTS: readonly Phase[] = ["idle", "prompt"];
/** Where Retry is offered. */
const ENDED: readonly Phase[] = ["done", "failed"];
const onCard = (state: OverlayState): boolean => state.phase === "failed" && state.message === SETTINGS_UNREAD;
const takesCard = (state: OverlayState): boolean => RESTS.includes(state.phase) || onCard(state);

/** Whether the person dismisses the card about the settings or sends a request from it; another agent's request does neither. */
const leavesCard = (state: OverlayState, input: OverlayInput): boolean =>
  onCard(state) && (input.type === "ui/dismiss" || input.type === "ui/submit") && input.fromAgent !== true;

/** What a follow-up tells the agent about the task before it: the last turn kept. */
function recap(state: OverlayState): { previous_request: string; previous_summary: string } {
  const turn = state.turns.at(-1);
  if (turn === undefined) throw new Error("A follow-up needs an earlier turn");
  return { previous_request: turn.request, previous_summary: turn.summary };
}

/** GPT-Live reads back no number. */
function voiceFeatures(provider: VoiceProvider | undefined): Pick<VoiceStart, "ui"> {
  if (provider === "gpt-live") return {};
  return { ui: provider === "asr-chat" ? ["voice_number", "voice_reply"] : ["voice_number"] };
}
const soundField = (state: OverlayState): { voice_sound?: false } => (state.voiceSound ? {} : { voice_sound: false });

/** What the bar alone does, with an action of the same name. */
type PlainIntent = Extract<PanelIntent, { type: "newTask" | "listen" | "heldWords" }>;
const PLAIN: readonly string[] = ["newTask", "listen", "heldWords"] satisfies PlainIntent["type"][];
const isPlain = (intent: PanelIntent): intent is PlainIntent => PLAIN.includes(intent.type);

/** Joins the three parts: intents and agent events go into the reducer; the result is drawn. */
export class Controller {
  private state: OverlayState;
  private closingVoice = false;
  /** The mic was turned off while a voice was on its way: nothing the bridge says of that voice concerns the bar. */
  private micTurnedOff = false;
  /** The person stopped cloud voice: opening the bar does not turn it on until they want one again (`wantVoice`). */
  private voiceDeclined = false;
  /** Set while cloud voice was last started by the bar, not by its switch: when it ends, dictation listens again. */
  private barVoice: "connecting" | "connected" | null = null;
  /** Runs from that start until the voice connects. */
  private connectTimer: ReturnType<typeof setTimeout> | null = null;
  /** `VOICE_CONNECT_MS` is over and the bridge still connects: its first word of a failure ends the wait. */
  private connectOverdue = false;
  private connectFailed = false;
  /** The voice asked for, from then until the bridge says it is on; `sent` once the bridge was told, and how. */
  private voiceStart: { command: VoiceStart; provider: VoiceProvider; sent: false | "quiet" | "unheard" } | null = null;
  private quietTimer: ReturnType<typeof setTimeout> | undefined;
  private waitTimer: ReturnType<typeof setTimeout> | undefined;
  private waitedLong = false;
  /** The bar was opened again before the bridge said the last voice is off: the voice starts once it is. */
  private reopened = false;
  /** The bridge was told to keep the queue's request until the guide on screen is over, and not yet that it is. */
  private waitsForGuide = false;
  /** When the task was paused by your hands or voice; null when Pause did it. */
  private pausedAt: number | null = null;
  /** Stands for that pause until the task is paused another time, whatever has been pressed since. */
  private unaskedPause: object | null = null;
  /** The task Pause was pressed for, until the bridge says "paused". */
  private pauseAsked: string | null = null;
  /** When the task shown last ended, while the bar still shows it fresh. */
  private endedAt: number | null = null;
  /** What the core said about the settings, until the person dismisses the card or sends a request from it. */
  private unread: Said | null = null;
  private readonly unsubscribe: () => void;
  private readonly ticker: ReturnType<typeof setInterval>;
  private voiceAlertTimer: ReturnType<typeof setTimeout> | null = null;
  /** Which reading is current: an older one's end must not clear a newer one's `speaking`. */
  private reading = 0;
  private speakerCache: AnswerSpeaker | null = null;
  /** When a reading last ended: dictation takes nothing for a moment after, lest it hear the echo. */
  private readingEndedAt = -Infinity;

  constructor(private readonly deps: ControllerDeps) {
    this.state = initialState(deps.preferences ?? {});
    if (deps.speaker === undefined) this.speaker(); // load the system voices from startup (macOS lists none at first)
    this.unsubscribe = deps.transport.onEvent((event) => {
      if (this.saidOfVoiceCalledOff(event)) return;
      // The GPT-Live preview is for conversation only, including when a typed task is running.
      if (this.state.liveVoice.provider === "gpt-live" && (event.type === "voice_request" || event.type === "voice_steer")) return;
      this.notePause(event);
      this.apply(event);
      this.speakEvent(event);
      if (this.state.voiceAlert === alertIn(event)) this.expireVoiceAlert(this.state.voiceAlert);
      if (event.type === "voice_request") this.spoken(event.text, event.submit);
      if (event.type === "voice_steer") this.spokenSteer(event.task, event.text);
      if (event.type === "voice_answer") this.spokenAnswer(event.task, event.id, event.allow);
      if (event.type === "live_voice") this.followVoice(event);
    });
    this.ticker = setInterval(() => this.tick(), TICK_MS);
    deps.render(this.state);
  }

  get current(): OverlayState {
    return this.state;
  }

  get pausedUnasked(): object | null {
    return this.unaskedPause;
  }

  /** The global hotkey: opens the panel and takes the keyboard, or lets go of it again. */
  toggle(): void {
    const intent = routeShortcut("toggle", this.state);
    if (intent !== null) this.handle(intent);
  }

  /** Says that the settings file could not be read. While a task or its result has the bar, that waits. */
  async tellUnreadSettings(): Promise<void> {
    const ask = this.deps.unreadSettings;
    if (ask === undefined || !takesCard(this.state)) return;
    try {
      const said = await ask();
      if (said !== null) this.unread = said;
    } catch (error) {
      console.error("openSkydive: could not ask about the settings file", error);
    }
    if (this.unread !== null && takesCard(this.state)) this.apply({ type: "ui/settingsUnread", detail: wordsOf(this.unread, this.state.uiLocale) });
  }

  /** The voice picked in Settings, or what is set up for it, was read again. */
  setTalk(talk: Talk): void {
    const waited = !this.state.talkRead;
    this.apply({ type: "ui/talk", talk });
    if (waited) void this.startVoice(); // for a bar opened before the first answer
  }

  /** Updates which prerequisites are missing for running real tasks, as reported by the core. */
  setSetupGaps(gaps: SetupGaps): void {
    this.apply({ type: "ui/setupGaps", gaps });
  }

  /** Which global keys do not work, as reported by the core. */
  setKeyTrouble(trouble: KeyTrouble): void {
    this.apply({ type: "ui/keyTrouble", trouble });
  }

  /** The person turned a voice on by hand, picked one in Settings or ticked it there to start with the bar: that ends an earlier stop. */
  wantVoice(): void {
    this.voiceDeclined = false;
    this.apply({ type: "ui/micWanted" });
  }

  /** Shows the task that ran before this page was loaded, as far as it has come. */
  pickUp({ command, fromAgent, elapsedMs, events }: LiveTask): void {
    const mode = command.background ? "background" : command.mode;
    const at = this.deps.clock() - elapsedMs;
    this.apply({ type: "ui/pickUp", task: command.task, text: command.text, at, fromAgent, ...(mode === undefined ? {} : { mode }) });
    for (const line of events) {
      const event = parseEvent(JSON.stringify(line));
      if (event !== null) this.apply(event);
    }
  }

  handle(intent: Intent): void {
    switch (intent.type) {
      case "open":
        return this.open(intent.remote === true, intent.followUp);
      case "close":
        this.stopReading(); // Esc in the panel closes the bar, and the reading with it
        return this.apply({ type: "ui/close" });
      case "submit":
        this.stopReading(); // a new request is not read over
        return this.submit(intent.text, false, intent.remote, {}, intent.remote !== undefined, intent.mode);
      case "drive":
        return this.submit(intent.text, true, intent.remote, {}, true, intent.mode);
      case "declineRemote":
        return this.deps.declineRemote?.(intent.request);
      case "stop":
        return this.stop();
      case "stopReading":
        return this.stopReading();
      case "pause":
        return this.pause();
      case "resume":
        return intent.byKey === true && this.pausedJustNow() ? this.pause() : this.resume();
      case "toggleMic":
        return this.toggleMic();
      case "toggleLiveVoice":
        return this.switchVoice(intent);
      case "replacePaused":
        return this.replacePaused(intent.task, intent.text);
      case "cancelVoiceQueue":
        return this.deps.transport.send({ type: "voice_queue_cancel" });
      case "answerNumber":
        return this.answerNumber(intent.id, intent.yes);
      case "setMode":
        return this.setMode(intent.mode);
      case "agentSetsMode":
        return this.agentSetsMode(intent.mode, intent.request);
      case "answer":
        return this.answer(intent.allow, "pressed");
      case "picture":
        return this.pictureDrawn(intent.id, intent.shown);
      case "seen":
        return this.apply({ type: "ui/partSeen", id: intent.id, part: intent.part });
      case "guideNext":
        return this.apply({ type: "ui/guideNext" });
      case "setPreferences":
        return this.setPreferences(intent.chosen);
      case "dismiss":
        this.stopReading(); // the bar goes away, and the reading with it
        return this.apply({ type: "ui/dismiss", fromAgent: intent.remote === true });
      case "retry":
        return this.retry();
      case "openPane":
        return this.deps.openPane(intent.pane);
      case "openWelcome":
        return this.deps.openWelcome?.();
      case "useDemo":
        return this.saved(this.deps.useDemo?.());
      default:
        return this.handlePanel(intent);
    }
  }

  private handlePanel(intent: PanelIntent): void {
    // A passing stop leaves the dictation session requested. Release it before asking again.
    if (intent.type === "listen" && intent.restart && takesDictation(this.state)) this.apply({ type: "ui/micStopped" });
    if (isPlain(intent)) return this.apply({ type: `ui/${intent.type}` });
    switch (intent.type) {
      case "typed":
        return this.apply({ type: "ui/typed", text: intent.text });
      case "toggleVoiceSound":
        return this.toggleVoiceSound();
      case "askGptLive":
        return this.apply({ type: "ui/askGptLive", asking: intent.asking });
      case "toggleDrawer":
        return this.apply({ type: "ui/toggleDrawer", drawer: intent.drawer });
      case "reuse":
        return this.apply({ type: "ui/reuse", text: intent.text });
      case "runForReal":
        return this.runForReal();
      case "tallQuestion":
        return this.apply({ type: "ui/tallQuestion", id: intent.id });
    }
  }

  /** Words heard so far, shown in the bar before they are run. */
  hear(text: string): void {
    if (this.state.speaking || this.deps.clock() - this.readingEndedAt < 500) return;
    this.apply({ type: "heard", task: "", text, final: false });
    this.awaitQuiet();
  }

  /**
   * Whoever began a sentence finishes it: one that changes listeners loses its start. Dictation has the microphone first,
   * so the voice that starts is asked for once dictation has heard quiet for longer than a pause. Call again whenever what
   * dictation hears is told.
   */
  awaitQuiet(): void {
    clearTimeout(this.quietTimer);
    const hears = this.dictationHears();
    // A voice asked for whatever is heard gives way to a sentence only.
    if (hears === "words" || (hears === "sound" && this.voiceStart?.sent === "quiet")) this.recallVoice();
    if (this.voiceStart?.sent === false) this.waitWhile(hears);
  }

  private dictationHears(): Hearing | undefined {
    return this.deps.dictationHears?.();
  }

  private waitWhile(hears: Hearing | undefined): void {
    if (hears === undefined) return this.sendVoiceStart(true);
    // The end of the sentence calls again, or sends the task and the voice with it. A recognizer may never tell it.
    if (hears === "words") return void (this.quietTimer = setTimeout(() => this.sendVoiceStart(false), QUIET_WAIT_MS));
    if (hears === "nothing" || this.waitedLong) return this.sendVoiceStart(false);
    this.waitTimer ??= setTimeout(() => this.stopWaitingForQuiet(), QUIET_WAIT_MS);
    if (hears === "quiet") this.quietTimer = setTimeout(() => this.afterQuiet(), QUIET_MS);
  }

  /** Dictation may have started over meanwhile, when the person erased its words: it then heard no such quiet. */
  private afterQuiet(): void {
    if (this.dictationHears() === "quiet") this.sendVoiceStart(true);
  }

  /** The person speaks before the bridge has said that voice is on: dictation keeps the microphone, and voice waits again. */
  private recallVoice(): void {
    const { opening } = this.state.liveVoice;
    if (!this.voiceStart?.sent || !opening) return;
    this.stopConnectTimer();
    this.voiceStart.sent = false;
    this.closingVoice = true;
    this.deps.transport.send({ type: "set_live_voice", on: false, why: "dictating" });
    this.apply({ type: "ui/openingVoice", provider: opening, note: textIn(this.state.uiLocale).cloudVoice.waitsForQuiet });
  }

  /** `heardQuiet`: nothing was being said. Without it the bridge waits for quiet itself, and a sound does not call voice back. */
  private sendVoiceStart(heardQuiet: boolean): void {
    if (this.voiceStart === null) return;
    const { command, provider } = this.voiceStart;
    this.voiceStart.sent = heardQuiet ? "quiet" : "unheard";
    this.closingVoice = this.micTurnedOff = false;
    this.apply({ type: "ui/openingVoice", provider });
    this.deps.transport.send(heardQuiet ? command : { ...command, voice_unheard: true });
    this.limitConnecting();
  }

  private stopWaitingForQuiet(): void {
    this.waitedLong = true;
    if (this.dictationHears() !== "words") this.awaitQuiet();
  }

  /** The bridge said that voice is on, or it was given up. */
  private forgetVoiceStart(): void {
    clearTimeout(this.quietTimer);
    clearTimeout(this.waitTimer);
    this.waitTimer = undefined;
    this.waitedLong = false;
    this.voiceStart = null;
  }

  /** Turned off, no microphone opens: a Cloud voice on its way is called off, and what it still says is not followed. */
  private toggleMic(): void {
    this.apply({ type: "ui/toggleMic" });
    if (this.state.micOn) return;
    if (talksThrough(this.state).source !== "dictation") {
      // Dictation listened in the place of a cloud voice, which would start again after a restart.
      this.saved(this.deps.keepVoice?.on(null));
    }
    this.closingVoice = this.micTurnedOff = true;
    this.barVoice = null;
    this.closeVoice("switch");
  }

  /** Whether a line is about a voice that was called off. One that comes on all the same is refused. */
  private saidOfVoiceCalledOff(event: AgentEvent): boolean {
    if (event.type !== "live_voice") return this.closingVoice && event.type.startsWith("voice_");
    if (this.micTurnedOff) this.refuseLateVoice(event.on);
    return this.micTurnedOff;
  }

  dispose(): void {
    this.stopReading();
    this.closeVoice("closing");
    this.unsubscribe();
    clearInterval(this.ticker);
    if (this.voiceAlertTimer !== null) clearTimeout(this.voiceAlertTimer);
  }

  /** The newest alert gets its own full time; an older timer would clear the same words early. */
  private expireVoiceAlert(text: string): void {
    if (this.voiceAlertTimer !== null) clearTimeout(this.voiceAlertTimer);
    this.voiceAlertTimer = setTimeout(() => {
      this.voiceAlertTimer = null;
      this.apply({ type: "ui/voiceAlertExpired", text });
    }, VOICE_ALERT_MS);
  }

  private apply(input: OverlayInput): void {
    const next = reduce(this.state, input);
    if (next === this.state) return;
    // A stopped task's notice closes the overlay for voice as going idle does: it shows no listening.
    const closing = next.phase === "idle" || next.phase === "stopped";
    const closed = this.state.phase !== "idle" && this.state.phase !== "stopped" && closing;
    if (next.fresh && !this.state.fresh) this.endedAt = this.deps.clock();
    const before = this.state.phase;
    if (this.state.speaking && !next.speaking) { this.reading++; this.readingEndedAt = this.deps.clock(); if (input.type !== "ui/speaking") this.speaker().stop(); }
    if (leavesCard(this.state, input)) this.unread = null;
    this.state = next;
    this.deps.render(next);
    // A closed overlay shows nothing: cloud voice does not listen unseen. The bridge says when it is off.
    if (closed) this.closeVoice("overlay_closed");
    this.moved(before, next.phase);
  }

  /** The person is through a guide, and the next request may start; or there may be something to say about the settings. */
  private moved(from: Phase, to: Phase): void {
    if (from === "guiding" && to !== "guiding") this.waitForGuide(false);
    if (from !== to && RESTS.includes(to)) void this.tellUnreadSettings();
  }

  private waitForGuide(on: boolean): void {
    if (on || this.waitsForGuide) this.deps.transport.send({ type: "voice_queue_wait", on });
    this.waitsForGuide = on;
  }

  private open(remote: boolean, followUp?: true): void {
    this.apply({ type: "ui/open", ...(followUp && { followUp }) });
    if (remote) return;
    this.deps.getReady?.();
    this.reopened = this.closingVoice && this.state.liveVoice.on;
    void this.startVoice();
  }

  /**
   * What the bridge says of the voice. A slow bridge may still answer for an earlier opening ("on", then "off") before
   * the last one, so only the switch ends `barVoice`.
   */
  private followVoice(event: LiveVoiceEvent): void {
    const { on, connected, loading } = event;
    // Loading the speech models is no part of connecting: the limit begins once voice is on.
    if (loading) return this.stopConnectTimer();
    if (on) {
      this.refuseLateVoice(on);
      this.forgetVoiceStart();
    }
    // A cold bridge says "off" before it takes the request up: the voice is still opening then.
    if (this.state.liveVoice.opening) return;
    this.connectFailed = failedToConnect(event);
    if (on && !connected) return this.limitConnecting();
    this.stopConnectTimer();
    if (this.barVoice !== null) this.barVoice = on ? "connected" : "connecting";
    if (!on) this.voiceEnded();
  }

  /** Turned on just before the overlay closed: it does not listen unseen either. */
  private refuseLateVoice(on: boolean): void {
    if (!on || (this.state.phase !== "idle" && !this.closingVoice)) return;
    this.deps.transport.send({ type: "set_live_voice", on: false, why: "overlay_closed" });
  }

  private limitConnecting(): void {
    if (this.barVoice !== "connecting" || this.voiceStart?.sent === false) return;
    if (this.connectOverdue && this.connectFailed) return this.giveUpSoon();
    this.connectTimer ??= setTimeout(() => this.connectLate(), VOICE_CONNECT_MS);
  }

  private connectLate(): void {
    if (this.connectFailed || !this.state.liveVoice.on) return this.giveUpUnlessSpeaking();
    this.connectOverdue = true;
    this.connectTimer = setTimeout(() => this.giveUpVoice(), VOICE_CONNECT_MAX_MS - VOICE_CONNECT_MS);
  }

  private giveUpSoon(): void {
    this.stopConnectTimer();
    this.connectTimer = setTimeout(() => this.giveUpUnlessSpeaking(), VOICE_DRAFT_MS);
  }

  /** Voice that goes off drops the sentence being said. */
  private giveUpUnlessSpeaking(): void {
    if (this.state.liveVoice.activity?.state === "hearing") return this.giveUpSoon();
    this.giveUpVoice();
  }

  private voiceEnded(): void {
    this.waitsForGuide = false; // the bridge dropped its queue
    // Over a request put back in the box it stays off: a sentence heard would replace it.
    if (this.barVoice !== null && this.state.micTaken && !this.state.typed && this.state.phase !== "idle") this.apply({ type: "ui/micBack" });
    const { reopened } = this;
    this.reopened = false;
    if (reopened) void this.startVoice();
  }

  private stopConnectTimer(): void {
    if (this.connectTimer !== null) clearTimeout(this.connectTimer);
    this.connectTimer = null;
    this.connectOverdue = false;
  }

  private giveUpVoice(): void {
    this.closeVoice("not_connected");
    this.apply({ type: "ui/voiceNotConnected" });
    this.voiceEnded();
  }

  /** Whether cloud voice may take over from dictation: the bar starts it, it listens, and nothing was said to it yet. */
  private awaitsVoice(): boolean {
    const { liveVoice, sharing, draft } = this.state;
    return this.state.micAtOpen && !this.voiceDeclined && dictationReady(this.state) && liveVoice.opening === undefined && sharing.kind === "all" && draft === "";
  }

  /** Turns on the voice that starts with the bar, if there is one and dictation still waits for the first word. */
  private async startVoice(): Promise<void> {
    const { voiceOnOpen } = this.deps;
    if (voiceOnOpen === undefined || !this.awaitsVoice()) return;
    try {
      const provider = await voiceOnOpen();
      if (provider === null || !this.awaitsVoice()) return;
      const { task: screen, idle: screenIdle } = picturesOf(this.state, provider);
      this.toggleLiveVoice({ type: "toggleLiveVoice", provider, screen, screenIdle });
      this.barVoice = "connecting";
      this.limitConnecting();
    } catch (error) {
      console.error("openSkydive: could not tell whether cloud voice starts with the bar", error);
    }
  }

  /** The person's pick is kept for the next start. While a task runs, none is taken. */
  private setMode(mode: OverlayMode): void {
    if (isRunning(this.state.phase)) return;
    this.apply({ type: "ui/setMode", mode });
    this.saved(this.deps.keepMode?.(mode));
  }

  private agentSetsMode(mode: Mode, request?: string): void {
    const refusal = modeRefusal(this.state, mode);
    this.apply({ type: "ui/agentSetsMode", mode });
    if (request !== undefined) this.deps.answerMode?.(request, refusal);
  }

  /** The person's own switch, which is kept, but not for the GPT-Live preview, which asks each time; a voice that started with the bar changes nothing kept. */
  private switchVoice(intent: Extract<Intent, { type: "toggleLiveVoice" }>): void {
    const { on, opening: before = on ? this.state.liveVoice.provider : undefined } = this.state.liveVoice;
    this.toggleLiveVoice(intent);
    const { opening } = this.state.liveVoice;
    if (isVoiceEar(before)) this.saved(this.deps.keepVoice?.on(null));
    if (isVoiceEar(opening)) this.saved(this.deps.keepVoice?.on(opening));
  }

  private saved(done: Promise<void> | undefined): void {
    const say = (reason: string): void => this.apply({ type: "ui/unsaved", reason });
    done?.then(() => say(""), (error: unknown) => say(reasonOf(error, this.state.uiLocale)));
  }

  private closeVoice(why: VoiceOffWhy): void {
    this.stopConnectTimer();
    const untold = this.voiceStart?.sent === false;
    this.forgetVoiceStart();
    if (!this.state.liveVoice.opening && !this.state.liveVoice.on) return;
    if (this.state.liveVoice.opening) this.apply({ type: "ui/openingVoice", provider: null });
    if (untold) return; // the bridge knows of no voice, and a line to no bridge would start one
    // Keep rejecting delayed actions until the person explicitly switches on again.
    this.closingVoice = true;
    this.deps.transport.send({ type: "set_live_voice", on: false, why });
  }

  /**
   * A driven task's steps come from another agent through MCP; openSkydive's own agent runs none of them. `remote`:
   * the waiting request of another agent this starts; the start names it, or the core hears it was not taken up.
   * Only the person's own words change a running task's course; another agent's request never does. `agentsMode`: the
   * mode that agent asked for; without one the task runs in the person's.
   */
  private submit(text: string, driven: boolean, remote?: string, more: { retry_of?: string } = {}, fromAgent = false, agentsMode?: OverlayMode, taskId = this.deps.newTaskId): void {
    if (!driven && remote === undefined && takesSteering(this.state)) return this.steer(text);
    const before = this.state;
    this.apply({ type: "ui/submit", task: taskId(), text, at: this.deps.clock(), fromAgent, agentsMode });
    const { task, request, followUp } = this.state;
    const mode = taskMode(this.state);
    const taken = remote !== undefined && this.state !== before && task !== null && !followUp;
    if (remote !== undefined && !taken) this.deps.declineRemote?.(remote);
    if (this.state === before) return;
    // A request taken without a task is one Private mode held back until an app is picked.
    if (task === null) return this.deps.openPane("privacy");
    // Background goes as Act that leaves the app where it is (`agentMode`): the bridge's gate and pauses are Act's.
    // Said before every follow-up, which has no mode of its own: a bridge restarted since would run it in Act.
    this.voiceBeforeTask(fromAgent);
    if (followUp) this.deps.transport.send({ type: "set_mode", ...agentMode(mode) });
    const asked = taken ? { remote } : {};
    this.deps.transport.send(
      driven
        ? { type: "drive", task, text: request, ...agentMode(mode), ...asked }
        : followUp
          ? {
              type: "follow_up",
              task,
              text: request,
              ...recap(this.state),
              ui: [...OVERLAY_UI],
              ...more,
            }
          : { type: "start", task, text: request, ...agentMode(mode), ui: [...OVERLAY_UI], ...asked, ...more },
      submittedFromBar(before, this.state),
    );
  }

  /** A voice that waited for quiet comes on with the person's task, to steer and stop it. Never with another agent's. */
  private voiceBeforeTask(fromAgent: boolean): void {
    if (this.voiceStart?.sent !== false) return;
    if (fromAgent) this.closeVoice("switch");
    else this.sendVoiceStart(false);
  }

  /** Words typed while the task works: the agent takes them as its new instruction, in the same run. */
  private steer(text: string): void {
    const before = this.state;
    this.apply({ type: "ui/steer", text });
    const { steering } = this.state;
    if (this.state === before || steering === null) return;
    this.sendForTask((task) => ({ type: "follow_up", task, text: steering.text, steer: true, ui: [...OVERLAY_UI] }));
  }

  /**
   * Turning cloud voice on is for the person alone, with its switch or by opening the bar: never in Private mode, and
   * never while a task runs, when the agent's own clicks could reach the switch. Turning it off works at any time.
   */
  private toggleLiveVoice(intent: Extract<Intent, { type: "toggleLiveVoice" }>): void {
    const { provider, continuous, screen, screenIdle } = intent;
    const { provider: opening = "gemini" } = intent;
    if (this.state.liveVoice.opening || this.state.liveVoice.on) {
      this.voiceDeclined = true;
      this.barVoice = null;
      this.apply({ type: "ui/micStopped" });
      return this.closeVoice("switch");
    }
    if (this.state.sharing.kind !== "all" || isRunning(this.state.phase)) return;
    if (provider === "gpt-live" && (continuous !== true || this.state.phase === "idle")) return;
    this.stopReading();
    this.wantVoice();
    this.barVoice = null;
    this.apply({ type: "ui/openingVoice", provider: opening, note: textIn(this.state.uiLocale).cloudVoice.waitsForQuiet });
    const pictures = isVoiceEar(provider) || provider === "gpt-live";
    const command: VoiceStart = {
      type: "set_live_voice",
      on: true,
      ...(provider === "gpt-live" ? { voice_provider: provider, voice_continuous: true } : provider ? { voice_provider: provider } : {}),
      ...(pictures && screen === true ? { voice_screen: true } : {}),
      ...(pictures && screenIdle === true ? { voice_screen_idle: true } : {}),
      ...(isVoiceEar(provider) && this.state.voiceApprovals ? { voice_answers: true } : {}),
      ...soundField(this.state),
      ...voiceFeatures(provider),
    };
    this.voiceStart = { command, provider: opening, sent: false };
    this.awaitQuiet();
  }

  /** Works at any time, also while a task runs. A line to no bridge would start one, so it goes only while voice is on. */
  private toggleVoiceSound(): void {
    this.apply({ type: "ui/toggleVoiceSound" });
    const { voiceSound, liveVoice } = this.state;
    this.deps.saveVoiceSound?.(voiceSound);
    if (liveVoice.on || liveVoice.opening) this.deps.transport.send({ type: "voice_sound", on: voiceSound });
  }

  /** A task asked for aloud: the same path as typed text, so the same mode, sharing and questions. */
  private spoken(text: string, submit: boolean): void {
    const words = text.trim();
    if (this.closingVoice || !this.state.liveVoice.on || this.state.sharing.kind !== "all" || words === "") return;
    if (guideFinished(this.state)) return this.spokenOverGuide(words, submit);
    if (!isRunning(this.state.phase)) this.takeSpoken(words, submit);
  }

  private takeSpoken(words: string, submit: boolean): void {
    this.apply({ type: "ui/open" });
    if (submit) this.submit(words, false);
    else if (!this.state.typed) this.apply({ type: "ui/draft", text: words });
  }

  /** The bridge is done with a guide while the person still goes through its pointers. */
  private spokenOverGuide(words: string, submit: boolean): void {
    // The queue's request: starting now would take away pointers the person has not followed yet.
    if (this.state.voiceNext?.text.trim() === words) return this.waitForGuide(true);
    this.apply({ type: "ui/endGuide" });
    this.takeSpoken(words, submit);
  }

  /** A change said aloud while the task runs: the same path as typed words, so one at a time, kept with the task. */
  private spokenSteer(task: string, text: string): void {
    if (this.closingVoice || !this.state.liveVoice.on || this.state.sharing.kind !== "all" || this.state.task !== task) return;
    if (takesSteering(this.state) && text.trim() !== "") this.steer(text.trim());
  }

  /**
   * A yes or no said aloud to the open question, with "Approve confirmations by voice" on: the same path as its
   * buttons, so the same checks (all of it seen, no new instruction on its way), and only for that question. A yes that
   * is not taken shows the person more of the question or what it waits for, and says so: they may talk and not look.
   */
  private spokenAnswer(task: string, id: string, allow: boolean): void {
    const { provider } = this.state.liveVoice;
    if (this.closingVoice || !this.state.liveVoice.on || !isVoiceEar(provider)) return;
    if (!this.state.voiceApprovals || this.state.sharing.kind !== "all") return;
    if (this.state.task !== task || this.state.confirm?.id !== id) return;
    this.answerAloud(allow);
  }

  private answerAloud(allow: boolean): void {
    if (!allow || (canAllow(this.state) && this.state.steering?.state !== "sending")) return this.answer(allow, "spoken");
    const before = this.state;
    this.apply({ type: "ui/unseenYes" });
    if (this.state !== before) this.expireVoiceAlert(this.state.voiceAlert);
  }

  private replacePaused(paused: string, text: string): void {
    const { task, voiceNext } = this.state;
    if (!replaceableVoiceRequest(this.state) || task !== paused || voiceNext?.text !== text) return;
    // Explicit replacement only. Stop clears the queue and the old context. Use normal submission
    // so the new request gets a fresh task ID, current sharing policy and all confirmation checks.
    this.deps.transport.send({ type: "voice_queue_cancel" });
    this.sendForTask((id) => ({ type: "stop", task: id }));
    this.apply({ type: "ui/makeWay", turns: [] });
    return this.submit(text, false);
  }

  private answerNumber(id: string, yes: boolean): void {
    if (this.closingVoice || this.state.voiceNumber?.id !== id) return;
    this.deps.transport.send({ type: "voice_number_answer", id, yes });
  }

  private pause(): void {
    if (this.state.phase === "paused") this.pausedAt = null; // the pause stays, now as Pause's own
    else this.pauseAsked = this.state.task;
    this.sendForTask((task) => ({ type: "pause", task }));
  }

  /** Whether the task was paused, and not from here, too short a time ago for this press to be an answer to it. */
  private pausedJustNow(): boolean {
    return this.pausedAt !== null && this.deps.clock() - this.pausedAt < PAUSE_KEY_MS;
  }

  /** Remembers when the task was paused by something else than Pause. */
  private notePause(event: AgentEvent): void {
    if (event.type !== "paused" || event.task !== this.state.task) return;
    if (this.pauseAsked === event.task) this.pausedAt = this.unaskedPause = null;
    else if (this.state.phase !== "paused") {
      this.pausedAt = this.deps.clock();
      this.unaskedPause = {};
    }
    this.pauseAsked = null;
  }

  private resume(): void {
    if (!isRunning(this.state.phase)) return this.resumeStopped();
    this.apply({ type: "ui/goOn" });
    this.sendForTask((task) => ({ type: "resume", task }));
  }

  /** Stop has ended the run: a new task goes on from what is on the screen. */
  private resumeStopped(): void {
    const stopped = resumable(this.state);
    if (stopped === undefined) return;
    const mode = stopped.mode === this.state.mode ? undefined : stopped.mode;
    this.apply({ type: "ui/open", followUp: true });
    this.submit(textIn(this.state.uiLocale).bar.goOn, false, undefined, {}, false, mode);
    this.apply({ type: "ui/resumes", request: stopped.request });
  }

  private speaker(): AnswerSpeaker {
    if (this.deps.speaker !== undefined) return this.deps.speaker;
    this.speakerCache ??= systemSpeaker(); // created once, so its voices load from startup
    return this.speakerCache;
  }

  /**
   * With "Speak answers aloud" on, the final answer and each question are read in the words on screen, with this
   * computer's own voice. Silent in Private mode, and while Cloud voice is on or opening: it says them itself.
   * Only an event the bar took up is read: a stale task's ending or question changes nothing and says nothing.
   */
  private speakEvent(event: AgentEvent): void {
    const { speakAnswers, sharing, liveVoice, uiLocale } = this.state;
    if (!speakAnswers || sharing.kind !== "all" || liveVoice.on || liveVoice.opening) return;
    if (event.type === "done" && (this.state.phase === "done" || this.state.phase === "guiding") && this.state.task === event.task) {
      const words = messageWords(this.state);
      if (words.trim() === "") this.stopReading(); else this.readAloud(words, this.deps.speakLanguage?.() ?? detectLanguage(words, uiLocale));
    } else if (event.type === "confirm" && this.state.confirm?.id === event.id) {
      const words = questionOf(this.state);
      this.readAloud(words, this.deps.speakLanguage?.() ?? detectLanguage(words, uiLocale));
    }
  }

  /** Starts a reading and marks it in the state, so Esc Esc and the panel's Esc can stop it. */
  private readAloud(text: string, lang: string): void {
    const reading = ++this.reading;
    const started = this.speaker().speak(text, lang, () => {
      if (this.reading === reading) this.apply({ type: "ui/speaking", on: false });
    });
    if (started) this.apply({ type: "ui/speaking", on: true });
    else this.apply({ type: "ui/speaking", on: false });
  }

  private stopReading(): void {
    if (!this.state.speaking) return;
    this.reading++; // its end, whenever it comes, clears nothing newer
    this.speaker().stop();
    this.apply({ type: "ui/speaking", on: false });
  }

  private stop(): void {
    const reading = this.state.speaking;
    this.stopReading();
    // After the task, Esc Esc stops only the reading: the answer stays on screen.
    if (!isRunning(this.state.phase)) {
      if (!reading) this.apply({ type: "ui/stop" });
      return;
    }
    this.sendForTask((task) => ({ type: "stop", task }));
    this.apply({ type: "ui/stop" });
  }

  private pictureDrawn(id: string, shown: boolean): void {
    this.apply({ type: shown ? "ui/pictureShown" : "ui/pictureFailed", id });
  }

  /** A press, unlike a spoken answer, also says that the person is done typing. */
  private answer(allow: boolean, by: "pressed" | "spoken"): void {
    const { confirm } = this.state;
    if (confirm === null) return;
    // No allow goes out for a question whose picture is not on screen, whoever asks.
    if (allow && !canAllow(this.state)) return;
    // A new instruction is on its way: the question it may withdraw is not allowed meanwhile.
    if (allow && this.state.steering?.state === "sending") return;
    this.stopReading(); // the question is answered; its reading is over
    if (by === "pressed") this.apply({ type: "ui/goOn" });
    this.sendForTask((task) => ({ type: "answer", task, id: confirm.id, allow }));
    this.apply({ type: "ui/answer", allow });
  }

  /** Asks for the settings first: the core may have taken up an edit of their file by hand, and the bar shows them with the task. */
  private retry(as?: OverlayMode): void {
    const { settingsNow } = this.deps;
    if (settingsNow === undefined) return this.tryAgain(as);
    const { task } = this.state;
    void settingsNow()
      .then((chosen) => this.setPreferences(chosen))
      .catch((error: unknown) => console.error("openSkydive: could not read the settings before a retry", error))
      .then(() => {
        if (this.state.task === task && ENDED.includes(this.state.phase)) this.tryAgain(as);
      });
  }

  /** Runs the task again as last asked, with the changes the agent read. A follow-up stays one, in its conversation. */
  private tryAgain(as?: OverlayMode): void {
    const { fromAgent, task, turns, agentsMode, sent } = this.state; // pressing Retry does not make another agent's words the person's
    // An agent's plan stays a plan. What it asked to do goes by the person's mode, which may only plan.
    const again = fromAgent && agentsMode !== undefined && clicks(agentsMode) ? undefined : agentsMode;
    const mode = as === undefined ? again : as;
    const shown = adoptedRequest(this.state);
    const request = askedAgain(this.state);
    const taskId = turns.length === 0 || task === null ? this.deps.newTaskId : (): string => task;
    this.apply({ type: "ui/makeWay", turns });
    // The core knows whether that task was private, and then keeps this one out of History too.
    this.submit(request, false, undefined, { retry_of: task === null ? "" : task }, fromAgent, mode, taskId);
    if (sent !== null) this.apply({ type: "ui/resumes", request: shown });
  }

  private setPreferences(chosen: Chosen): void {
    const { micAtOpen: before } = this.state;
    this.apply({ type: "ui/setPreferences", chosen });
    const { micAtOpen } = this.state;
    // The switch ended the bar's voice: late answers about it give an open bar no microphone.
    if (micAtOpen && !before) this.barVoice = null;
    // Private mode: the core tells the bridge that runs now itself (`private_mode`); this asks too, when voice shows
    // on. Not always: a line to no bridge would start one.
    if (!this.state.speakAnswers || chosen.sharing.kind !== "all") this.stopReading();
    if (chosen.sharing.kind !== "all") this.closeVoice("private");
    else if (before && !micAtOpen) this.closeVoice("switch");
  }

  private runForReal(): void {
    if (!canRunForReal(this.state)) return;
    this.retry("act"); // the person's own mode stays Dry run
  }

  private tick(): void {
    const now = this.deps.clock();
    if (isRunning(this.state.phase)) this.apply({ type: "ui/tick", at: now });
    else if (this.state.fresh && this.endedAt !== null && now - this.endedAt >= (this.state.phase === "done" ? RESULT_MS : NOTICE_MS)) this.apply({ type: "ui/settle" });
  }

  private sendForTask(command: (task: string) => AgentCommand): void {
    if (this.state.task !== null) this.deps.transport.send(command(this.state.task));
  }
}
