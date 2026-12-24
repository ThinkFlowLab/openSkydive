// The line under the panel's box that shows only while the microphone cannot simply start: the picked voice is not set
// up, or GPT-Live waits for the person's agreement.
import type { Intent } from "../core/intent";
import { isRunning, picturesOf, talksThrough, voiceActive, type OverlayState } from "../core/overlayState";
import type { VoiceProvider } from "../core/protocol";
import { el, setShown, setText } from "./dom";
import { CLOUD_SOURCES } from "./voiceChecklist";

/** What the pictures ticked for a voice show, in words; "" when none is. */
export function picturesSeen(state: OverlayState, provider: VoiceProvider): string {
  const { task, idle } = picturesOf(state, provider);
  return [task && "the task's window", idle && "your whole screen while no task runs"].filter(Boolean).join(" and ");
}

function gptLiveAsks(state: OverlayState): string {
  const seen = picturesSeen(state, "gpt-live");
  if (state.uiLocale === "zh-CN") {
    const { task, idle } = picturesOf(state, "gpt-live");
    const screens = [task && "任务窗口", idle && "无任务时的整个屏幕"].filter(Boolean).join("和");
    return "在你停止前，所有麦克风音频（包括停顿和简短指令）都会发送给 OpenAI。" +
      (screens ? `还会发送${screens}的画面，每秒最多一张。` : "");
  }
  const pictures = seen === "" ? "" : ` So does up to 1 picture per second of ${seen}.`;
  return `All microphone audio goes to OpenAI until you stop it, with pauses and short commands.${pictures}`;
}

function agreedGptLive(state: OverlayState): Intent {
  const { task: screen, idle: screenIdle } = picturesOf(state, "gpt-live");
  return { type: "toggleLiveVoice", provider: "gpt-live", continuous: true, screen, screenIdle };
}

/** The picked cloud voice that lacks something, by its name; "" when none does or a task runs. */
function unsetVoice(state: OverlayState): string {
  const { source, ready } = talksThrough(state);
  return ready || source === "dictation" || isRunning(state.phase) || voiceActive(state) ? "" : CLOUD_SOURCES[source].label;
}

export class TalkLine {
  private readonly text = el("p", { class: "cloud-note", role: "status" });
  private readonly go = el("button", { type: "button", class: "btn cloud-off", "data-part": "talk-button" });
  private readonly cancel = el("button", { type: "button", class: "btn cloud-off", "data-part": "talk-cancel" }, ["Cancel"]);
  readonly node = el("div", { class: "cloud-status", "data-part": "talk-line" }, [this.text, this.go, this.cancel]);
  private clicked: Intent = { type: "openPane", pane: "voice" };

  constructor(emit: (intent: Intent) => void) {
    this.go.addEventListener("click", () => emit(this.clicked));
    this.cancel.addEventListener("click", () => emit({ type: "askGptLive", asking: false }));
  }

  update(state: OverlayState): void {
    const zh = state.uiLocale === "zh-CN";
    const asks = state.asksGptLive;
    setText(this.cancel, zh ? "取消" : "Cancel");
    const unset = unsetVoice(state);
    this.clicked = asks ? agreedGptLive(state) : { type: "openPane", pane: "voice" };
    setText(this.text, asks ? gptLiveAsks(state) : unset && (zh ? `${unset} 尚未配置。` : `${unset} is not set up yet.`));
    setText(this.go, asks ? (zh ? "同意并开始" : "Agree and start") : (zh ? "前往设置" : "Set up in Settings"));
    setShown(this.cancel, asks);
    setShown(this.node, asks || unset !== "");
  }
}
