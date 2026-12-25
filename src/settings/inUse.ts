// What runs the tasks and hears the person now, in words. Settings and setup both say it from here.
import { fill, resolveUiLocale, textIn, type UiText } from "../i18n";
import { formatModelRef, isDemoModel } from "../core/modelRef";
import { el, setText } from "../ui/dom";
import { CLOUD_SOURCES, voiceName, type VoiceSource } from "../ui/voiceChecklist";
import type { BrainId, Settings, TaskModel } from "./api";

export type TaskChoice = Pick<Settings, "model" | "taskModel" | "privateMode"> & Partial<Pick<Settings, "uiLanguage">>;

/** What the realtime models are called, and who runs them. */
export const realtimeText = (model: BrainId, { uiLanguage }: Partial<Pick<Settings, "uiLanguage">>): { name: string; maker: string } =>
  textIn(resolveUiLocale(uiLanguage)).settings.realtime[model];

/** What decides the steps of the next task: Private mode keeps the realtime models off. */
export const taskModelInUse = ({ privateMode, taskModel }: TaskChoice): TaskModel => (privateMode ? "configured" : taskModel);

const textFor = ({ uiLanguage }: TaskChoice): UiText["settings"]["inUse"] => textIn(resolveUiLocale(uiLanguage)).settings.inUse;

export function tasksInUse(settings: TaskChoice): string {
  const running = taskModelInUse(settings);
  const text = textFor(settings);
  return running === "configured" ? fill(text.configured, { model: formatModelRef(settings.model) }) : fill(text.realtime, realtimeText(running, settings));
}

/** The realtime model that runs the tasks while the configured one waits; null where none does, as in Demo. */
export function realtimeInUse(settings: TaskChoice): string | null {
  const running = taskModelInUse(settings);
  return running === "configured" || isDemoModel(settings.model) ? null : realtimeText(running, settings).name;
}

function voiceSet(source: VoiceSource, settings: TaskChoice, dictates: boolean): string {
  const text = textFor(settings);
  if (source === "dictation") return dictates ? text.dictation : "";
  return settings.privateMode ? text.cloudOff : fill(text.cloud, { voice: voiceName(CLOUD_SOURCES[source], resolveUiLocale(settings.uiLanguage)) });
}

/** Both in one line; `voice` is null where it is not known. Demo runs no model and has no cloud voice: empty. */
function inUseLine(settings: TaskChoice, source: VoiceSource | null, dictates: boolean): string {
  if (isDemoModel(settings.model)) return "";
  const tasks = tasksInUse(settings);
  const voice = source === null ? "" : voiceSet(source, settings, dictates);
  return voice === "" ? tasks : fill(textFor(settings).both, { tasks, voice });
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
