import type { OverlayState, Phase } from "./overlayState";
import { adoptedRequest, isRunning, isTyping, taskMode } from "./overlayState";
import type { OverlayMode } from "./protocol";

export interface HistoryRecord {
  /** The core knows whether this task began in Private mode, and then writes nothing. */
  task: string;
  request: string;
  mode: OverlayMode;
  outcome: "done" | "failed" | "stopped";
  summary: string;
  steps: number;
  durationMs: number;
}

/** What the desktop shell must do because the overlay changed. */
export type WindowEffect =
  | { type: "show" }
  | { type: "hide" }
  | { type: "takeFocus" }
  | { type: "returnFocus" }
  | { type: "escape"; on: boolean }
  | { type: "record"; entry: HistoryRecord };

function outcomeOf(prev: OverlayState, next: OverlayState): HistoryRecord["outcome"] | null {
  if (!isRunning(prev.phase)) return null;
  if (next.phase === "done" || next.phase === "failed") return next.phase;
  if (next.phase === "stopped" || next.phase === "idle") return "stopped";
  const withdrawn = next.phase === "prompt" || backInGuide(prev, next);
  return withdrawn && prev.steps.length > 0 ? "stopped" : null; // it had done something
}

/** The guide set aside for a sentence's first words shows again: they were no request. */
const backInGuide = (prev: OverlayState, next: OverlayState): boolean =>
  prev.guideLeft !== null && next.guides === prev.guideLeft.guides;

// The running state holds the elapsed time: stopping a task forgets it in the next state.
function entry(ran: OverlayState, outcome: HistoryRecord["outcome"], summary: string): WindowEffect[] {
  if (ran.task === null) return [];
  const durationMs = Math.max(0, Math.round(ran.elapsedMs));
  return [{ type: "record", entry: { task: ran.task, request: adoptedRequest(ran), mode: taskMode(ran), outcome, summary, steps: ran.steps.length, durationMs } }];
}

/** The guide set aside before, once it is clear that it does not come back. */
const guideOver = (prev: OverlayState, next: OverlayState): OverlayState | null =>
  next.guideLeft === null && !backInGuide(prev, next) ? prev.guideLeft : null;

/** One entry for each task that ended; none yet for a guide that is only set aside. */
function record(prev: OverlayState, next: OverlayState): WindowEffect[] {
  const guide = guideOver(prev, next);
  const outcome = prev.guideLeft === null && next.guideLeft !== null ? null : outcomeOf(prev, next);
  return [
    ...(guide === null ? [] : entry(guide, "done", guide.message)),
    ...(outcome === null ? [] : entry(prev, outcome, outcome === "stopped" ? "" : next.message)),
  ];
}

/** Phases where the bar may hold the keyboard; leaving them for the agent's work hands it back. */
const YOUR_MOVE: readonly Phase[] = ["prompt", "paused", "confirm"];

/** True while the bar holds the keyboard: the prompt, or a panel the person opened or typed in. */
const holdsKeyboard = (state: OverlayState): boolean => state.phase !== "idle" && state.focused;

/** The agent goes on after the person's move, unless they are in the middle of words in the bar. */
const handsBack = (prev: OverlayState, next: OverlayState): boolean =>
  YOUR_MOVE.includes(prev.phase) && isRunning(next.phase) && !YOUR_MOVE.includes(next.phase) && !isTyping(next);

/** The shell's side of a state change. Pure, so the rules can be tested without windows. */
export function windowEffects(prev: OverlayState, next: OverlayState): WindowEffect[] {
  if (prev === next) return [];
  const effects: WindowEffect[] = [];
  const wasRunning = isRunning(prev.phase);
  const running = isRunning(next.phase);
  if (prev.phase === "idle" && next.phase !== "idle") effects.push({ type: "show" });
  if (holdsKeyboard(next) && !holdsKeyboard(prev) && !isTyping(next)) effects.push({ type: "takeFocus" });
  const letGo = holdsKeyboard(prev) && !holdsKeyboard(next) && next.phase !== "idle";
  // A stopped task's notice stays on screen a few seconds, but the keyboard goes back at once, as when the bar hid.
  const stoppedNow = next.phase === "stopped" && prev.phase !== "stopped";
  if (handsBack(prev, next) || letGo || stoppedNow) effects.push({ type: "returnFocus" });
  if (running !== wasRunning) effects.push({ type: "escape", on: running });
  effects.push(...record(prev, next));
  if (next.phase === "idle" && prev.phase !== "idle") effects.push({ type: "hide" }, { type: "returnFocus" });
  return effects;
}
