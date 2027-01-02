import type { Ending, OverlayState, Phase } from "./overlayState";
import { bridgeWords } from "./bridgeWords";
import { adoptedRequest, endingOf, isRunning, isTyping, sayOf, takesRequest, taskMode } from "./overlayState";
import type { OverlayMode } from "./protocol";

export interface HistoryRecord {
  /** The core knows whether this task began in Private mode, and then writes nothing. */
  task: string;
  request: string;
  mode: OverlayMode;
  outcome: Ending;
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
  if (next.phase === "done" || next.phase === "failed") return endingOf(next);
  // "prompt": another request takes its place at once.
  if (next.phase === "stopped" || next.phase === "idle" || next.phase === "prompt") return "stopped";
  return null;
}

function record(prev: OverlayState, next: OverlayState): WindowEffect[] {
  const outcome = outcomeOf(prev, next);
  if (outcome === null || prev.task === null) return [];
  const say = sayOf(next, "message");
  const summary = outcome === "stopped" ? "" : (say && bridgeWords(say, next.uiLocale)) ?? next.message;
  // The running state holds the elapsed time: stopping a task forgets it in the next state.
  const entry = { task: prev.task, request: adoptedRequest(prev), mode: taskMode(prev), outcome, summary, steps: prev.steps.length, durationMs: Math.max(0, Math.round(prev.elapsedMs)) };
  return [{ type: "record", entry }];
}

/** Phases where the bar may hold the keyboard; leaving them for the agent's work hands it back. */
const YOUR_MOVE: readonly Phase[] = ["prompt", "paused", "confirm"];

/** True while the bar holds the keyboard: the prompt, or a panel the person opened or typed in. */
const holdsKeyboard = (state: OverlayState): boolean => state.phase !== "idle" && state.focused;

export const submittedFromBar = (prev: OverlayState, next: OverlayState): boolean =>
  holdsKeyboard(prev) && takesRequest(prev.phase) && next.phase === "thinking" && next.localSubmission;

/** The agent goes on after the person's move, unless they are in the middle of words in the bar. */
const handsBack = (prev: OverlayState, next: OverlayState): boolean =>
  YOUR_MOVE.includes(prev.phase) && isRunning(next.phase) && !YOUR_MOVE.includes(next.phase) && !isTyping(next);

/** The shell's side of a state change. Pure, so the rules can be tested without windows. */
export function windowEffects(prev: OverlayState, next: OverlayState): WindowEffect[] {
  if (prev === next) return [];
  const effects: WindowEffect[] = [];
  // Esc stays held while an answer is read aloud after the task ends, so Esc Esc can stop the reading.
  const escapeHeld = (s: OverlayState): boolean => isRunning(s.phase) || s.speaking;
  if (prev.phase === "idle" && next.phase !== "idle") effects.push({ type: "show" });
  if (holdsKeyboard(next) && !holdsKeyboard(prev) && !isTyping(next)) effects.push({ type: "takeFocus" });
  const letGo = holdsKeyboard(prev) && !holdsKeyboard(next) && next.phase !== "idle";
  // A stopped task's notice stays on screen a few seconds, but the keyboard goes back at once, as when the bar hid.
  const stoppedNow = next.phase === "stopped" && prev.phase !== "stopped";
  if (handsBack(prev, next) || letGo || stoppedNow) effects.push({ type: "returnFocus" });
  if (escapeHeld(next) !== escapeHeld(prev)) effects.push({ type: "escape", on: escapeHeld(next) });
  effects.push(...record(prev, next));
  if (next.phase === "idle" && prev.phase !== "idle") effects.push({ type: "hide" }, { type: "returnFocus" });
  return effects;
}
