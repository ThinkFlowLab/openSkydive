// What runs the tasks and hears the person now, in words. Settings and setup both say it from here.
import { formatModelRef, isDemoModel } from "../core/modelRef";
import { el, setText } from "../ui/dom";
import { CLOUD_SOURCES, type VoiceSource } from "../ui/voiceChecklist";
import type { BrainId, Settings, TaskModel } from "./api";

export type TaskChoice = Pick<Settings, "model" | "taskModel" | "privateMode">;

const REALTIME: Record<BrainId, string> = {
  "gemini-live": "Your tasks are set to run on Streaming: Google gets your request, window text and screenshots.",
  "qwen-omni": "Your tasks are set to run on Qwen Omni: Alibaba Cloud Model Studio gets your request, window text and screenshots.",
};

/** What decides the steps of the next task: Private mode keeps the realtime models off. */
export const taskModelInUse = ({ privateMode, taskModel }: TaskChoice): TaskModel => (privateMode ? "configured" : taskModel);

export function tasksInUse(settings: TaskChoice): string {
  const running = taskModelInUse(settings);
  return running === "configured" ? `Your tasks are set to run on ${formatModelRef(settings.model)}.` : REALTIME[running];
}

function voiceSet(source: VoiceSource, privateMode: boolean, dictates: boolean): string {
  if (source === "dictation") return dictates ? " Your voice is set to dictation." : "";
  return privateMode ? " Cloud voice is off in Private mode." : ` Your voice is set to ${CLOUD_SOURCES[source].label}.`;
}

/** Both in one line; `voice` is null where it is not known. Demo runs no model and has no cloud voice: empty. */
function inUseLine(settings: TaskChoice, voice: VoiceSource | null, dictates: boolean): string {
  if (isDemoModel(settings.model)) return "";
  return tasksInUse(settings) + (voice === null ? "" : voiceSet(voice, settings.privateMode, dictates));
}

/** Reads the voice in use; null where no cloud voice runs, as on Linux, whatever voice the keys decide. */
export type ReadVoice = (() => Promise<VoiceSource>) | null;

/** The line on a page. `draw` asks which voice is set, and shows only what the last draw was answered. */
export function inUseNote(readVoice: ReadVoice, dictates: boolean): { node: HTMLElement; draw: (now: TaskChoice) => void } {
  const node = el("p", { class: "hint", "data-part": "in-use" });
  const voiceInUse = readVoice === null ? async (): Promise<VoiceSource> => "dictation" : readVoice;
  let latest = {};
  const show = (now: TaskChoice, voice: VoiceSource | null): void => setText(node, inUseLine(now, voice, dictates));
  const draw = (now: TaskChoice): void => {
    const turn = (latest = {});
    show(now, null);
    void voiceInUse().then((voice) => turn === latest && show(now, voice), () => {}); // Unread, no voice is named.
  };
  return { node, draw };
}
