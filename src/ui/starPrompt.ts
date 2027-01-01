import { clicks, endingOf, isRunning, taskMode, type OverlayState } from "../core/overlayState";
import { reasonOf } from "../core/said";
import { textIn, type UiLocale } from "../i18n";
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

export function repositoryLink(open: () => Promise<void>, locale: UiLocale): HTMLElement {
  const button = el("button", { type: "button", class: "btn" }, [textIn(locale).bar.star.open]);
  const row = el("div", { class: "actions" }, [button]);
  button.onclick = async () => {
    save("shown");
    row.querySelector("[role=alert]")?.remove();
    try {
      await open();
    } catch (error) {
      row.append(el("span", { role: "alert" }, [reasonOf(error, locale)]));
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

function countCompletion(): void {
  const current = progress();
  if (current === "shown") return;
  save(String(Math.min(Number(current) + 1, AFTER)));
}

export function starPrompt(open: (() => Promise<void>) | undefined) {
  const node = el("div", { class: "star-prompt" });
  if (!open) return { node, update: () => {} };
  const hide = () => { if (node.firstChild) node.replaceChildren(); };
  const ask = (locale: UiLocale): (string | HTMLElement)[] => {
    const { star } = textIn(locale).bar;
    const link = repositoryLink(async () => {
      await open();
      hide();
    }, locale);
    for (const label of [star.already, star.hide]) {
      const button = el("button", { type: "button", class: "btn" }, [label]);
      button.onclick = hide;
      link.append(button);
    }
    return [star.ask, link];
  };
  const due = trackCompletions();
  let locale: UiLocale = "en";
  function update(state: OverlayState): void {
    const ready = due(state);
    if (state.view !== "panel" || endingOf(state) !== "done") return hide();
    if (ready || (node.firstChild !== null && locale !== state.uiLocale)) node.replaceChildren(...ask(state.uiLocale));
    locale = state.uiLocale;
  }
  return { node, update };
}

function trackCompletions() {
  let previous: OverlayState["phase"] = "idle";
  let qualifyingResult: boolean | undefined;
  return (state: OverlayState): boolean => {
    if (previous !== state.phase) {
      qualifyingResult = isRunning(previous) && endingOf(state) === "done" && eligible(state);
      previous = state.phase;
      if (qualifyingResult) countCompletion();
    }
    if (!qualifyingResult || state.view !== "panel") return false;
    return progress() === String(AFTER) && save("shown");
  };
}
