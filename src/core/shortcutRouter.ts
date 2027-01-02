import type { Intent } from "./intent";
import { awaitsInvite, canAllow, isRunning, picturesOf, takesDictation, takesRequest, talksThrough, voiceActive, type OverlayState } from "./overlayState";
import type { VoiceProvider } from "./protocol";
import { actionFor, type Bindings, type Platform, type PressedKeys } from "./shortcuts";

/** How much of the keyboard the overlay claims: more shortcuts are live the more is going on. */
export type Activity = "idle" | "prompt" | "running";

export function activityOf(state: OverlayState): Activity {
  if (state.phase === "idle") return "idle";
  return isRunning(state.phase) ? "running" : "prompt";
}

/** Starts the picked cloud voice. GPT-Live asks first. */
function startIntent(state: OverlayState, source: VoiceProvider): Intent {
  if (source === "gpt-live") return { type: "askGptLive", asking: !state.asksGptLive };
  const { task, idle } = picturesOf(state, source);
  return { type: "toggleLiveVoice", provider: source, screen: task, screenIdle: idle };
}

/** What the mic and its key do: stop what listens, or start the voice picked in Settings. `null` while it is greyed out. */
export function micIntent(state: OverlayState): Intent | null {
  if (voiceActive(state)) return { type: "toggleLiveVoice" };
  if (isRunning(state.phase) || !state.talkRead) return null;
  const { source, ready } = talksThrough(state);
  if (source === "dictation") return { type: awaitsInvite(state) ? "open" : "toggleMic" };
  if (takesDictation(state)) return { type: "toggleMic" };
  return ready && takesRequest(state.phase) ? startIntent(state, source) : null;
}

/** The warning about the settings is a failure without a request. */
const canRerun = (state: OverlayState): boolean => state.phase === "failed" && state.request !== "";

/** Turns a global shortcut into what it means right now, or `null` when it means nothing. */
export function routeShortcut(action: string, state: OverlayState): Intent | null {
  const running = isRunning(state.phase);
  switch (action) {
    case "toggle":
      return state.phase !== "idle" && state.focused ? { type: "close" } : { type: "open" };
    case "pause":
      if (!running) return null;
      if (state.phase !== "paused") return { type: "pause" };
      return state.resumable ? { type: "resume", byKey: true } : null;
    case "mic":
      return micIntent(state);
    case "modeAct":
      return { type: "setMode", mode: "act" };
    case "modeDry":
      return { type: "setMode", mode: "dry" };
    case "modeGuide":
      return { type: "setMode", mode: "guide" };
    case "modeBackground":
      return { type: "setMode", mode: "background" };
    case "allow":
      // A question sent with a picture is allowed only once the picture is on screen.
      return canAllow(state) ? { type: "answer", allow: true } : null;
    case "skip":
      return state.phase === "confirm" ? { type: "answer", allow: false } : null;
    case "rerun":
      return canRerun(state) ? { type: "retry" } : null;
    case "history":
      return { type: "toggleDrawer", drawer: "history" };
    case "settings":
      return { type: "openPane", pane: "models" };
    case "stop":
      // Esc Esc also stops a reading of the answer, which outlives the task that produced it.
      return running || state.speaking ? { type: "stop" } : null;
    default:
      return null;
  }
}

/** Turns keys pressed in the focused panel into what they mean right now, or `null`. */
export function routeKey(pressed: PressedKeys, bindings: Bindings, platform: Platform, state: OverlayState): Intent | null {
  const action = actionFor(pressed, bindings, platform);
  return action === undefined ? null : routeShortcut(action, state);
}
