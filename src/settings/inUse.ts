// What runs the tasks and hears the person now, in words. Settings and setup both say it from here.
import { resolveUiLocale } from "../core/uiLocale";
import { formatModelRef, isDemoModel } from "../core/modelRef";
import { el, setText } from "../ui/dom";
import { CLOUD_SOURCES, type VoiceSource } from "../ui/voiceChecklist";
import type { BrainId, Settings, TaskModel } from "./api";

export type TaskChoice = Pick<Settings, "model" | "taskModel" | "privateMode"> & Partial<Pick<Settings, "uiLanguage">>;

const REALTIME: Record<BrainId, { name: string; maker: string }> = {
  "gemini-live": { name: "Streaming", maker: "Google" },
  "qwen-omni": { name: "Qwen Omni", maker: "Alibaba Cloud Model Studio" },
};

/** What decides the steps of the next task: Private mode keeps the realtime models off. */
export const taskModelInUse = ({ privateMode, taskModel }: TaskChoice): TaskModel => (privateMode ? "configured" : taskModel);

export function tasksInUse(settings: TaskChoice): string {
  const running = taskModelInUse(settings);
  const locale = resolveUiLocale(settings.uiLanguage);
  if (locale === "zh-CN") {
    if (running === "configured") return `任务模型为 ${formatModelRef(settings.model)}。`;
    const { name, maker } = REALTIME[running];
    return `任务由 ${name} 执行，${maker} 会收到请求、窗口文字和截图。`;
  }
  if (locale === "ru") {
    if (running === "configured") return `Рабочая модель задач — ${formatModelRef(settings.model)}.`;
    const { name, maker } = REALTIME[running];
    return `Задачи выполняет ${name}: ${maker} получает запрос, текст окон и скриншоты.`;
  }
  if (running === "configured") return `Your tasks are set to run on ${formatModelRef(settings.model)}.`;
  const { name, maker } = REALTIME[running];
  return `Your tasks are set to run on ${name}: ${maker} gets your request, window text and screenshots.`;
}

/** The realtime model that runs the tasks while the configured one waits; null where none does, as in Demo. */
export function realtimeInUse(settings: TaskChoice): string | null {
  const running = taskModelInUse(settings);
  return running === "configured" || isDemoModel(settings.model) ? null : REALTIME[running].name;
}

function voiceSet(source: VoiceSource, privateMode: boolean, dictates: boolean): string {
  if (source === "dictation") return dictates ? " Your voice is set to dictation." : "";
  return privateMode ? " Cloud voice is off in Private mode." : ` Your voice is set to ${CLOUD_SOURCES[source].label}.`;
}

/** Both in one line; `voice` is null where it is not known. Demo runs no model and has no cloud voice: empty. */
function inUseLine(settings: TaskChoice, voice: VoiceSource | null, dictates: boolean): string {
  if (isDemoModel(settings.model)) return "";
  const locale2 = resolveUiLocale(settings.uiLanguage);
  if (voice && locale2 === "zh-CN") {
    const hearing = voice === "dictation" ? (dictates ? "已选择系统听写。" : "")
      : settings.privateMode ? "隐私模式下已关闭云端语音。" : `语音使用 ${CLOUD_SOURCES[voice].label}。`;
    return tasksInUse(settings) + hearing;
  }
  if (voice && locale2 === "ru") {
    const hearing = voice === "dictation" ? (dictates ? " Голос — системная диктовка." : "")
      : settings.privateMode ? " В приватном режиме облачный голос выключен." : ` Голос — ${CLOUD_SOURCES[voice].label}.`;
    return tasksInUse(settings) + hearing;
  }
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
