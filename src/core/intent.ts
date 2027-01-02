import type { AskPart, Chosen, Drawer } from "./overlayState";
import type { Mode, OverlayMode, VoiceProvider } from "./protocol";

/** The Settings panes the overlay opens. */
export type Pane = "models" | "voice" | "shortcuts" | "privacy";

/** What the panel, or a finished task's pill, offers. */
export type PanelIntent =
  /** The person changed the words in the box to these. */
  | { type: "typed"; text: string }
  /** Opens History inside the panel, or closes it. */
  | { type: "toggleDrawer"; drawer: Drawer }
  /** Shows or takes back the question that comes before each GPT-Live session. */
  | { type: "askGptLive"; asking: boolean }
  /** The speaker button: whether Cloud voice may be heard. */
  | { type: "toggleVoiceSound" }
  /** The next request starts a task of its own, not a follow-up of the last one. */
  | { type: "newTask" }
  /** The microphone of a finished task's pill, with dictation: listens for what is next there, or stops. */
  | { type: "listen"; restart?: boolean }
  /** Dictation heard words that wait to be run by hand. */
  | { type: "heldWords" }
  /** Puts a past request back in the box, to edit; it does not run. */
  | { type: "reuse"; text: string }
  /** Runs what a finished dry run planned, in Act mode. */
  | { type: "runForReal" }
  /** The pill has no room for the whole of the open question, which goes to the panel. */
  | { type: "tallQuestion"; id: string };

/** What a person asked the overlay to do, by click or by key. */
export type Intent =
  /**
   * `remote`: another agent's request opens the bar, which turns no cloud voice on. `followUp`: the next request goes on
   * from the task that ended.
   */
  | { type: "open"; remote?: true; followUp?: true }
  | { type: "close" }
  /** `remote`: the waiting request of another agent this starts, which only it may name. `mode`: the one that agent asked for. */
  | { type: "submit"; text: string; remote?: string; mode?: OverlayMode }
  /** Start a task that another agent carries out step by step, through MCP. */
  | { type: "drive"; text: string; remote?: string; mode?: OverlayMode }
  /** The overlay cannot take up another agent's waiting request now. */
  | { type: "declineRemote"; request: string }
  | { type: "stop" }
  /** One Esc in the panel: silence the reading only, the task goes on. */
  | { type: "stopReading" }
  | { type: "pause" }
  /** `byKey`: with the shortcut that also pauses. */
  | { type: "resume"; byKey?: true }
  | { type: "toggleMic" }
  /**
   * Turns cloud voice on or off. Only the person can give consent to continuous audio and to each screen scope.
   */
  | { type: "toggleLiveVoice"; provider?: VoiceProvider; continuous?: boolean; screen?: boolean; screenIdle?: boolean }
  /** Drops the request cloud voice has queued to start when the task ends. */
  | { type: "cancelVoiceQueue" }
  /** Answers the number that cloud voice read back, if `id` is still the one on screen. */
  | { type: "answerNumber"; id: string; yes: boolean }
  | { type: "replacePaused"; task: string; text: string }
  | { type: "setMode"; mode: OverlayMode }
  /** Another agent's request to set the person's mode, answered under `request`. It lasts until the app closes. */
  | { type: "agentSetsMode"; mode: Mode; request?: string }
  | { type: "answer"; allow: boolean }
  /** The panel drew the open question's picture (`shown`), or could not. */
  | { type: "picture"; id: string; shown: boolean }
  /** A part of the open question has been wholly within the panel's visible scroll area. */
  | { type: "seen"; id: string; part: AskPart }
  | { type: "guideNext" }
  /** The settings changed: the view a task goes to, and what the agent may see. */
  | { type: "setPreferences"; chosen: Chosen }
  /** `remote`: another agent's request clears the bar for its task. */
  | { type: "dismiss"; remote?: true }
  /** Opens the Settings window on a pane. */
  | { type: "openPane"; pane: Pane }
  /** Opens the first-run setup / permissions wizard. */
  | { type: "openWelcome" }
  /** Switches the saved model to Demo so the person can try the bar without a key. */
  | { type: "useDemo" }
  | { type: "retry" }
  | PanelIntent;
