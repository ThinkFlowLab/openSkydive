// The line under the panel's box that shows only while the microphone cannot simply start: the picked voice is not set
// up, or GPT-Live waits for the person's agreement.
import type { Intent } from "../core/intent";
import { isRunning, picturesOf, talksThrough, voiceActive, type OverlayState } from "../core/overlayState";
import type { VoiceProvider } from "../core/protocol";
import { fill, textIn } from "../i18n";
import { el, setShown, setText } from "./dom";
import { CLOUD_SOURCES, voiceName } from "./voiceChecklist";

/** Which pictures are ticked for a voice, as the texts about them are named. */
export function picturesSeen(state: OverlayState, provider: VoiceProvider): "none" | "task" | "idle" | "both" {
  const { task, idle } = picturesOf(state, provider);
  return task ? (idle ? "both" : "task") : idle ? "idle" : "none";
}

function agreedGptLive(state: OverlayState): Intent {
  const { task: screen, idle: screenIdle } = picturesOf(state, "gpt-live");
  return { type: "toggleLiveVoice", provider: "gpt-live", continuous: true, screen, screenIdle };
}

/** The picked cloud voice that lacks something, by its name; "" when none does or a task runs. */
function unsetVoice(state: OverlayState): string {
  const { source, ready } = talksThrough(state);
  return ready || source === "dictation" || isRunning(state.phase) || voiceActive(state) ? "" : voiceName(CLOUD_SOURCES[source], state.uiLocale);
}

export class TalkLine {
  private readonly text = el("p", { class: "cloud-note", role: "status" });
  private readonly go = el("button", { type: "button", class: "btn cloud-off", "data-part": "talk-button" });
  private readonly cancel = el("button", { type: "button", class: "btn cloud-off", "data-part": "talk-cancel" });
  readonly node = el("div", { class: "cloud-status", "data-part": "talk-line" }, [this.text, this.go, this.cancel]);
  private clicked: Intent = { type: "openPane", pane: "voice" };

  constructor(emit: (intent: Intent) => void) {
    this.go.addEventListener("click", () => emit(this.clicked));
    this.cancel.addEventListener("click", () => emit({ type: "askGptLive", asking: false }));
  }

  update(state: OverlayState): void {
    const { bar } = textIn(state.uiLocale);
    const asks = state.asksGptLive;
    setText(this.cancel, bar.cancel);
    const unset = unsetVoice(state);
    this.clicked = asks ? agreedGptLive(state) : { type: "openPane", pane: "voice" };
    setText(this.text, asks ? bar.gptLiveAsks[picturesSeen(state, "gpt-live")] : unset && fill(bar.voiceNotSetUp, { voice: unset }));
    setText(this.go, asks ? bar.gptLiveAgree : bar.setUp);
    setShown(this.cancel, asks);
    setShown(this.node, asks || unset !== "");
  }
}
