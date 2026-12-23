import { clicks, isRunning, taskMode, type OverlayState } from "../core/overlayState";
import { el } from "./dom";

const KEY = "openskydive.starPrompt";
const AFTER = 3;

function save(value: string): boolean {
  try {
    localStorage.setItem(KEY, value);
    return true;
  } catch (error) {
    console.warn("Could not save the GitHub link preference", error);
    return false;
  }
}

export function repositoryLink(open: () => Promise<void>): HTMLElement {
  const button = el("button", { type: "button", class: "btn" }, ["Star on GitHub"]);
  const row = el("div", { class: "actions" }, [button]);
  button.onclick = async () => {
    save("shown");
    row.querySelector("[role=alert]")?.remove();
    try {
      await open();
    } catch (error) {
      row.append(el("span", { role: "alert" }, [String(error)]));
    }
  };
  return row;
}

// The bridge reports a task model only for a real run. A follow-up can reuse the same task ID.
function eligible(state: OverlayState): boolean {
  return state.taskModel !== null && !state.fromAgent && clicks(taskMode(state));
}

function progress(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch (error) {
    console.warn("Could not read the GitHub link preference", error);
    return "shown";
  }
}

function offerReady(): boolean {
  const current = progress();
  if (current === "shown") return false;
  const count = Math.min(Number(current) + 1, AFTER);
  return save(String(count)) && count === AFTER;
}

export function starPrompt(open: (() => Promise<void>) | undefined) {
  const node = el("div", { class: "star-prompt" });
  if (!open) return { node, update: () => {} };
  const hide = () => { if (node.firstChild) node.replaceChildren(); };
  const link = repositoryLink(async () => {
    await open();
    hide();
  });
  for (const label of ["Already starred", "Hide"]) {
    const button = el("button", { type: "button", class: "btn" }, [label]);
    button.onclick = hide;
    link.append(button);
  }
  const due = trackCompletions();
  function update(state: OverlayState): void {
    const ready = due(state);
    if (state.view !== "panel" || state.phase !== "done") return hide();
    if (ready) node.append("Enjoying openSkydive?", link);
  }
  return { node, update };
}

function trackCompletions() {
  let previous: OverlayState["phase"] = "idle";
  let waiting = false;
  return (state: OverlayState): boolean => {
    const ended = isRunning(previous) && state.phase === "done";
    previous = state.phase;
    if (ended) waiting = eligible(state) && offerReady();
    if (state.phase !== "done") waiting = false;
    if (!waiting || state.view !== "panel") return false;
    waiting = false;
    return progress() === String(AFTER) && save("shown");
  };
}
