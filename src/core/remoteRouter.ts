import type { Intent } from "./intent";
import { isRunning, takesRequest, type OverlayState } from "./overlayState";
import type { Mode, OverlayMode } from "./protocol";

/**
 * A request from another agent, passed on by the core. `request` names one that waits for the overlay: its start
 * brings the id back, or the overlay says it could not take it up.
 */
export type RemoteRequest =
  | { type: "run_task"; text: string; mode: OverlayMode; request?: string }
  | { type: "drive"; text: string; mode: OverlayMode; request?: string }
  | { type: "stop" }
  | { type: "set_mode"; mode: Mode; request?: string };

/** Whether the bar's box is the person's now: it is open to type in, or has words under an earlier answer. */
const boxInUse = ({ phase, view, draft }: OverlayState): boolean =>
  view === "panel" && (phase === "prompt" || (takesRequest(phase) && draft !== ""));

type TaskRequest = Extract<RemoteRequest, { type: "run_task" | "drive" }>;

function startOf({ type: asked, text, mode, request: remote }: TaskRequest): Intent {
  const type = asked === "run_task" ? "submit" : "drive";
  return remote === undefined ? { type, text, mode } : { type, text, mode, remote };
}

/**
 * What a remote request means for the overlay: the same intents a person would make. `atKeyboard`: the bar has the
 * keyboard now, so what the person types goes to its box; a task is turned down then.
 */
export function routeRemote(request: RemoteRequest, state: OverlayState, atKeyboard: boolean): Intent[] {
  switch (request.type) {
    case "run_task":
    case "drive": {
      const remote = request.request;
      if (isRunning(state.phase) || (atKeyboard && boxInUse(state))) return remote === undefined ? [] : [{ type: "declineRemote", request: remote }];
      return [{ type: "dismiss", remote: true }, { type: "open", remote: true }, startOf(request)];
    }
    case "stop":
      return [{ type: "stop" }];
    case "set_mode":
      return [{ ...request, type: "agentSetsMode" }];
    default:
      return [];
  }
}
