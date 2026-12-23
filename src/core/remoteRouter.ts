import type { Intent } from "./intent";
import { isRunning, type OverlayState } from "./overlayState";
import type { Mode } from "./protocol";

/**
 * A request passed on by the core: `open` from the person, who started the app again, the others from another agent. `request` names one that waits for the overlay: its start
 * brings the id back, or the overlay says it could not take it up.
 */
export type RemoteRequest =
  | { type: "open" }
  | { type: "run_task"; text: string; mode: Mode; request?: string }
  | { type: "drive"; text: string; mode: Mode; request?: string }
  | { type: "stop" }
  | { type: "set_mode"; mode: Mode };

/** Another agent's start is not made while a task runs. */
function routeStart(request: Extract<RemoteRequest, { text: string }>, state: OverlayState): Intent[] {
  const remote = request.request;
  if (isRunning(state.phase)) return remote === undefined ? [] : [{ type: "declineRemote", request: remote }];
  const start = request.type === "run_task" ? "submit" : "drive";
  return [
    { type: "dismiss" },
    { type: "setMode", mode: request.mode, remote: true },
    { type: "open", remote: true },
    remote === undefined ? { type: start, text: request.text } : { type: start, text: request.text, remote },
  ];
}

/** What a remote request means for the overlay: the same intents a person would make. */
export function routeRemote(request: RemoteRequest, state: OverlayState): Intent[] {
  switch (request.type) {
    case "open":
      return [{ type: "open" }];
    case "run_task":
    case "drive":
      return routeStart(request, state);
    case "stop":
      return [{ type: "stop" }];
    case "set_mode":
      return [{ type: "setMode", mode: request.mode, remote: true }];
    default:
      return [];
  }
}
