// How tasks run: the configured model decides each step, or a realtime model does.
import { resolveUiLocale } from "../core/uiLocale";
import { isDemoModel, type ModelRef } from "../core/modelRef";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
import type { Platform } from "../core/shortcuts";
import { el, setShown, setText } from "../ui/dom";
import { CLOUD_SOURCES, QWEN_KEY, reasonOf, workspaceFields, type QwenWorkspace } from "../ui/voiceChecklist";
import type { BrainId, BrainStatus, Settings, SettingsApi, TaskModel } from "./api";
import { inUseNote, taskModelInUse, type ReadVoice } from "./inUse";

export interface TaskModesDeps {
  api: Pick<SettingsApi, "brainStatus" | "storeKey" | "platform" | "voiceInUse" | "voiceSetup">;
  /** Whether speech can be typed for the person without cloud voice. */
  dictates: boolean;
  settings: () => Settings;
  /** Looks again which realtime models have their key, on the page shown now: the one the key was typed on may be gone. */
  keyStored: () => Promise<void>;
  /** Saves the pick, and says why when it could not; false then. */
  pick: (taskModel: TaskModel) => Promise<boolean>;
}

export interface TaskModes {
  node: HTMLElement;
  /** Shows the settings as they are now. */
  sync(): void;
  busy(on: boolean): void;
  /** Looks again which realtime models have their key, and shows it. */
  refresh(): Promise<void>;
}

const GOOGLE = PROVIDER_LIST.find(({ id }) => id === "google") as ProviderInfo;
const GEMINI_KEY = GOOGLE.keyVariable as string;
type Brains = Record<BrainId, BrainStatus>;
const NOT_CHECKED: BrainStatus = { available: false, missing: [], capUsd: 0 };

/** "Cloud model", or "Your model" where it may run on this computer. */
export function configuredName({ provider }: ModelRef, zh = false, ru = false): string {
  const address = PROVIDER_LIST.find(({ id }) => id === provider)?.address;
  if (address === null || address?.startsWith("http://localhost")) return zh ? "自定义模型" : ru ? "Ваша модель" : "Your model";
  return zh ? "云端模型" : ru ? "Облачная модель" : "Cloud model";
}

const spend = ({ capUsd }: BrainStatus): string => `Actions stop at $${capUsd.toFixed(2)} until the agent restarts.`;

function brainHint(id: BrainId, status: BrainStatus, settings: Settings, platform: Platform): string {
  if (resolveUiLocale(settings.uiLanguage) === "zh-CN") {
    if (id === "gemini-live" && platform === "linux") return "Linux 暂不支持。";
    if (settings.privateMode) return "隐私模式下停用实时模型，所有任务使用下方模型。";
    const qwen = id === "qwen-omni";
    if (status.missing.length) return qwen ? "请在下方配置阿里云百炼工作空间。" : `请前往 ${GOOGLE.keyPage} 获取 Gemini API 密钥。`;
    const provider = qwen ? "阿里云百炼" : "Google";
    const intro = qwen ? "" : "Gemini Live 边听边执行，但可能操作出错。";
    return `${intro}${provider} 会收到请求、窗口文字和截图，并按密钥计费。费用达到 $${status.capUsd.toFixed(2)} 时停止操作，重启助手后恢复。`;
  }
  if (resolveUiLocale(settings.uiLanguage) === "ru") {
    if (id === "gemini-live" && platform === "linux") return "В Linux пока недоступно.";
    if (settings.privateMode) return "В приватном режиме realtime-модели выключены: все задачи выполняет модель ниже.";
    const qwen = id === "qwen-omni";
    if (status.missing.length) return qwen ? "Настройте рабочее пространство Alibaba Cloud Model Studio ниже." : `Получите ключ Gemini API на ${GOOGLE.keyPage}.`;
    const provider = qwen ? "Alibaba Cloud Model Studio" : "Google";
    const intro = qwen ? "" : "Одна сессия Gemini Live слушает вас и действует. Может ошибиться в шагах. ";
    return `${intro}${provider} получает запрос, текст окон и скриншоты. Расход по вашему ключу. Действия остановятся на $${status.capUsd.toFixed(2)} до перезапуска агента.`;
  }
  if (id === "gemini-live" && platform === "linux") return "Not available on Linux yet.";
  if (settings.privateMode) {
    const back = settings.taskModel === id ? " It comes back when you turn Private mode off." : "";
    return `Off in Private mode: your model below runs every task.${back}`;
  }
  if (id === "qwen-omni") {
    if (status.missing.length > 0) return "Set up your Alibaba Cloud Model Studio workspace below.";
    return `Alibaba Cloud Model Studio gets your request, window text and screenshots of the apps it works in. Billed to your DashScope key. ${spend(status)}`;
  }
  const what = "One Gemini Live session hears you and acts. It may get steps wrong.";
  if (status.missing.length > 0) return `${what} Needs a Gemini API key. Get one at ${GOOGLE.keyPage}.`;
  return `${what} Google gets your request, window text and screenshots. Billed to your Gemini key. ${spend(status)}`;
}

/** Whether to ask for the Gemini key: it is missing, and Streaming could be picked with it. */
const asksForKey = ({ missing }: BrainStatus, settings: Settings, platform: Platform): boolean =>
  platform !== "linux" && !settings.privateMode && missing.length > 0;

/** What the person has to know beside the pick: that Demo ignores it, or how to talk to Streaming. */
function noteFor(settings: Settings): string {
  if (isDemoModel(settings.model)) return "Demo is on, so a scripted task plays in any mode.";
  if (taskModelInUse(settings) !== "gemini-live") return "";
  switch (settings.voiceSource) {
    case null: // Streaming uses the Gemini key, so Gemini is the voice too.
    case "gemini":
      return "Gemini listens when you open the bar, once it is set up under Voice. Typed tasks work too.";
    case "dictation":
      return "Typed tasks work now. To talk to it, pick Gemini under Voice.";
    default:
      return `Your voice goes to ${CLOUD_SOURCES[settings.voiceSource].maker} and your tasks to Google. To use one session for both, pick Gemini under Voice.`;
  }
}

const readVoice = (api: TaskModesDeps["api"]): ReadVoice => (api.platform() === "linux" ? null : () => api.voiceInUse());

interface Row {
  value: TaskModel;
  node: HTMLElement;
  input: HTMLInputElement;
  name: HTMLElement;
  hint: HTMLElement;
}

function modeRow(value: TaskModel, label: string, extras: HTMLElement[]): Row {
  const hintId = `task-model-${value}-hint`;
  const input = el("input", { type: "radio", name: "taskModel", value, "aria-describedby": hintId });
  const name = el("span", { class: "mode-name" }, [label]);
  const hint = el("span", { class: "hint", id: hintId });
  const node = el("div", { class: "mode-row", "data-part": `task-model-${value}` }, [el("label", {}, [input, name]), hint, ...extras]);
  return { value, node, input, name, hint };
}

/** The Gemini key, asked for where it is missing: the model form below would also change the configured model. */
function geminiKeyField(zh: boolean, store: (key: string) => Promise<void>, ru = false): HTMLFormElement {
  const key = el("input", { type: "password", spellcheck: "false", autocomplete: "off", placeholder: zh ? "粘贴 Gemini 密钥" : ru ? "Вставьте ключ Gemini" : "Paste your Gemini key", "aria-label": "Gemini API key" });
  const button = el("button", { type: "submit", class: "btn" }, [zh ? "保存密钥" : ru ? "Сохранить ключ" : "Save key"]);
  const error = el("p", { class: "alert", role: "alert" });
  const form = el("form", { class: "mode-key", "data-part": "task-model-key", "data-draft": "gemini-key" }, [key, button, error]);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const pasted = key.value.trim();
    setText(error, pasted === "" ? zh ? "请粘贴 Gemini 密钥。" : ru ? "Вставьте ключ Gemini." : "Paste your Gemini key." : "");
    if (pasted === "") return key.focus();
    button.disabled = true;
    try {
      await store(pasted);
      key.value = "";
    } catch {
      setText(error, `Could not confirm that ${GEMINI_KEY} was saved. Check your system keychain and try again.`);
    } finally {
      button.disabled = false;
    }
  });
  return form;
}

/** A key left in the field would stay where the person cannot see or clear it. */
function showKeyField(field: HTMLFormElement, shown: boolean): void {
  if (!shown) field.reset();
  setShown(field, shown);
}

/**
 * The modes to pick from. A realtime model is greyed out in Private mode and without its key; the core refuses it there
 * too. A change applies from the next task: a running task keeps its model.
 */
export async function createTaskModes({ api, dictates, keyStored, settings, pick }: TaskModesDeps): Promise<TaskModes> {
  const platform = api.platform();
  const zh = resolveUiLocale(settings().uiLanguage) === "zh-CN";
  const ru = resolveUiLocale(settings().uiLanguage) === "ru";
  const inUse = inUseNote(readVoice(api), dictates);
  const unchecked = el("p", { class: "alert", role: "alert" });
  let brains: Brains = { "qwen-omni": NOT_CHECKED, "gemini-live": NOT_CHECKED };

  const refresh = async (): Promise<void> => {
    try {
      brains = await api.brainStatus();
      setText(unchecked, "");
    } catch (error) {
      setText(unchecked, ru ? `Streaming и Qwen Omni: не проверены (${error instanceof Error ? error.message : String(error)})` : `Streaming and Qwen Omni: not checked (${error instanceof Error ? error.message : String(error)})`);
    }
    sync();
  };

  const keyField = geminiKeyField(zh, async (key) => {
    await api.storeKey(GEMINI_KEY, key);
    await keyStored();
  }, ru);
  const configured = modeRow("configured", "", []);
  const streaming = modeRow("gemini-live", zh ? "边听边执行（Streaming）" : ru ? "Потоковая передача (Streaming)" : "Streaming", [keyField]);
  streaming.name.after(el("span", { class: "mode-tag" }, [zh ? "实验功能" : ru ? "Эксперимент" : "Experimental"]));
  const fields = el("fieldset", { "aria-label": "Qwen setup" });
  const change = el("button", { type: "button", class: "btn link" }, [zh ? "修改通义千问配置" : ru ? "Изменить настройку Qwen" : "Change Qwen setup"]);
  const locked = el("span", { class: "hint", hidden: "" }, [zh ? "请先停止任务或语音，再修改通义千问配置。" : ru ? "Остановите задачу или голос, чтобы менять настройку Qwen." : "Stop the task or voice to change Qwen setup."]);
  const missing = el("span");
  const advanced = el("details", { class: "hint" }, [
    el("summary", {}, [zh ? "高级选项 · 环境变量" : ru ? "Дополнительно · Переменные окружения" : "Advanced · Environment variables"]),
    zh ? "DASHSCOPE_API_KEY 优先于已保存的密钥。未保存工作空间时使用 DASHSCOPE_REGION 和 DASHSCOPE_WORKSPACE_ID。" : ru ? "DASHSCOPE_API_KEY важнее сохранённого ключа. DASHSCOPE_REGION и DASHSCOPE_WORKSPACE_ID применяются, когда рабочее пространство не сохранено. " : "DASHSCOPE_API_KEY overrides a saved key. DASHSCOPE_REGION and DASHSCOPE_WORKSPACE_ID apply when no workspace is saved. ",
    missing,
  ]);
  const setup = el("div", { class: "voice-page" }, [change, fields, locked, advanced]);
  const qwen = modeRow("qwen-omni", zh ? "通义千问 Omni（实时）" : ru ? "Qwen Omni (реальное время)" : "Qwen Omni (realtime)", [setup]);
  const other = el("details", { class: "mode-other" }, [el("summary", { class: "hint" }, [zh ? "其他实时模型" : ru ? "Другая realtime-модель" : "Another realtime model"]), qwen.node]);
  const saved = el("p", { class: "ok", role: "status", "data-part": "task-model-saved" });
  const note = el("p", { class: "hint", "data-part": "task-model-note" });
  setText(configured.hint, zh ? "由下方模型逐步决策，更可靠。" : ru ? "Модель ниже решает на каждом шаге. Надёжнее." : "The model you set below decides each step. More reliable.");

  let busy = false;
  let saving = false;
  const lock = (): void => {
    fields.disabled = busy || saving;
    change.disabled = busy;
    setShown(locked, busy);
  };
  const store = async (workspace: QwenWorkspace | null, pasted: string): Promise<string> => {
    if (busy || saving || settings().privateMode) return "Qwen setup is unavailable right now.";
    saving = true;
    lock();
    setText(saved, "");
    let workspaceSaved = false;
    try {
      if (workspace) {
        await api.voiceSetup.saveWorkspace(workspace);
        workspaceSaved = true;
      }
      if (pasted) await api.storeKey(QWEN_KEY, pasted);
      fields.replaceChildren();
      await keyStored();
      setText(saved, "Qwen setup saved. Your task model and voice selections are unchanged.");
      return "";
    } catch (error) {
      if (workspace && !workspaceSaved) return reasonOf(error);
      return (workspaceSaved ? "Workspace saved. " : "") + "Could not confirm the DashScope key was saved. Check your system keychain and try again.";
    } finally {
      saving = false;
      lock();
    }
  };
  const edit = (): void => {
    const current = settings().qwenWorkspace;
    const gaps = brains["qwen-omni"].missing;
    const fromEnv = !current && gaps.every((name) => name === QWEN_KEY);
    const boxes = workspaceFields(current, gaps.includes(QWEN_KEY), "Save Qwen setup", store,
      fromEnv ? (key) => store(null, key) : undefined);
    fields.replaceChildren(el("div", { class: "voice-item" }, boxes));
    setShown(change, false);
  };
  change.addEventListener("click", edit);

  const syncBrain = (id: BrainId, { input, hint }: Row, now: Settings): void => {
    input.disabled = now.privateMode || !brains[id].available;
    setText(hint, brainHint(id, brains[id], now, platform));
  };

  const sync = (): void => {
    const now = settings();
    inUse.draw(now);
    const running = taskModelInUse(now);
    for (const { value, input } of [configured, streaming, qwen]) input.checked = value === running;
    setText(configured.name, configuredName(now.model, zh, ru));
    syncBrain("gemini-live", streaming, now);
    syncBrain("qwen-omni", qwen, now);
    const status = brains["qwen-omni"];
    const shown = !now.privateMode && (status.available || status.missing.length > 0);
    setShown(setup, shown);
    setText(missing, status.missing.length ? `Missing ${status.missing.join(", ")}.` : "");
    if (!shown) fields.replaceChildren();
    else if (!fields.childElementCount && status.missing.length) edit();
    setShown(change, !fields.childElementCount);
    if (running === "qwen-omni") other.open = true;
    showKeyField(keyField, asksForKey(brains["gemini-live"], now, platform));
    setText(note, noteFor(now));
  };

  const picked = async (value: TaskModel): Promise<void> => {
    setText(saved, "");
    const done = await pick(value);
    sync(); // after a refusal this shows the mode still in effect
    if (done) setText(saved, "Saved. It applies from the next task. If Cloud voice was on, turn it on again in the panel, or open the bar again.");
  };
  for (const { value, input } of [configured, streaming, qwen]) {
    input.addEventListener("change", () => input.checked && void picked(value));
  }

  await refresh();
  const group = el("div", { role: "radiogroup", "aria-label": zh ? "任务执行方式" : ru ? "Как выполняются задачи" : "How tasks run" }, [configured.node, streaming.node, other]);
  const node = el("section", {}, [el("h3", {}, [zh ? "任务执行方式" : ru ? "Как выполняются задачи" : "How tasks run"]), inUse.node, group, unchecked, saved, note]);
  return { node, sync, refresh, busy(on) { busy = on; lock(); } };
}
