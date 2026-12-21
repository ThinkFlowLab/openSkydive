import type { OverlayState, Phase } from "../core/overlayState";
import { el } from "./dom";

export type Pose = "sitting" | "peek" | "left" | "laptop" | "hop" | "happy" | "sleepy";

/** Glide's pose for each phase: idle naps on a cloud, work carries the laptop, attention hops, done rolls, failed crashes. */
const POSES: Record<Phase, Pose> = {
  idle: "sitting",
  prompt: "peek",
  thinking: "left",
  working: "laptop",
  guiding: "left",
  paused: "hop",
  confirm: "hop",
  undone: "hop",
  done: "happy",
  failed: "sleepy",
  stopped: "sitting",
};

export const poseFor = (state: OverlayState): Pose => POSES[state.phase];

function headline(state: OverlayState): string {
  switch (state.phase) {
    case "idle":
      return "";
    case "prompt":
      return "Listening";
    case "thinking":
      return "Thinking";
    case "working":
      return state.step?.title ?? "Working";
    case "guiding":
      return state.guide?.title ?? "Guiding";
    case "confirm":
      return state.confirm?.question ?? "";
    default:
      return state.message;
  }
}

/** The mascot style: Glide in a corner shows what the agent is doing. Clicking it opens the bar. */
export function createMascotView(root: HTMLElement, onClick: () => void): (state: OverlayState) => void {
  const picture = el("img", { alt: "", draggable: "false" });
  const button = el("button", { type: "button", class: "mascot" }, [picture]);
  button.addEventListener("click", onClick);
  const bubble = el("div", { class: "glass bubble", "data-part": "bubble" });
  root.replaceChildren(button);
  let shown: Pose | undefined;
  let crashes = 0;
  return (state) => {
    const pose = poseFor(state);
    const line = headline(state);
    root.dataset["pose"] = pose;
    if (pose !== shown) {
      shown = pose;
      // The crash plays once and Glide stays down; a fresh copy per failure plays it again.
      const replay = pose === "sleepy" ? `?crash=${++crashes}` : "";
      picture.setAttribute("src", `/mascot/glide-${pose}.svg${replay}`);
    }
    button.setAttribute("aria-label", line === "" ? "openSkydive: ready. Click to open." : `openSkydive: ${line}`);
    if (line === "" || state.phase === "prompt") bubble.remove();
    else {
      bubble.textContent = line;
      root.prepend(bubble);
    }
  };
}
