// How tasks run: the configured model decides each step, or a realtime model does.
import { fill, resolveUiLocale, textIn, type UiLocale, type UiText } from "../i18n";
import { isDemoModel, type ModelRef } from "../core/modelRef";
import { PROVIDER_LIST, type ProviderInfo } from "../core/providers";
import { reasonOf } from "../core/said";
import type { Platform } from "../core/shortcuts";
import { el, setShown, setText } from "../ui/dom";
import { CLOUD_SOURCES, makerOf, QWEN_KEY, workspaceFields, type QwenWorkspace } from "../ui/voiceChecklist";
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
export function configuredName({ provider }: ModelRef, locale: UiLocale): string {
  const { yourModel, cloudModel } = textIn(locale).settings.models;
  const address = PROVIDER_LIST.find(({ id }) => id === provider)?.address;
  if (address === null || address?.startsWith("http://localhost")) return yourModel;
  return cloudModel;
}

type ModesText = UiText["settings"]["modes"];
const textFor = ({ uiLanguage }: Settings): ModesText => textIn(resolveUiLocale(uiLanguage)).settings.modes;

function brainHint(id: BrainId, status: BrainStatus, settings: Settings, platform: Platform): string {
  const text = textFor(settings);
  if (id === "gemini-live" && platform === "linux") return text.notOnLinux;
  if (settings.privateMode) return settings.taskModel === id ? text.privatePicked : text.private;
  const cap = `$${status.capUsd.toFixed(2)}`;
  if (id === "qwen-omni") return status.missing.length > 0 ? text.qwenMissing : fill(text.qwenReady, { cap });
  return status.missing.length > 0 ? fill(text.geminiMissing, { page: GOOGLE.keyPage as string }) : fill(text.geminiReady, { cap });
}

/** Whether to ask for the Gemini key: it is missing, and Streaming could be picked with it. */
const asksForKey = ({ missing }: BrainStatus, settings: Settings, platform: Platform): boolean =>
  platform !== "linux" && !settings.privateMode && missing.length > 0;

/** What the person has to know beside the pick: that Demo ignores it, or how to talk to Streaming. */
function noteFor(settings: Settings): string {
  const text = textFor(settings);
  if (isDemoModel(settings.model)) return text.demo;
  if (taskModelInUse(settings) !== "gemini-live") return "";
  switch (settings.voiceSource) {
    case null: // Streaming uses the Gemini key, so Gemini is the voice too.
    case "gemini":
      return text.talkGemini;
    case "dictation":
      return text.talkTyped;
    default:
      return fill(text.talkOther, { maker: makerOf(CLOUD_SOURCES[settings.voiceSource], resolveUiLocale(settings.uiLanguage)) });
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
function geminiKeyField(text: ModesText, store: (key: string) => Promise<void>): HTMLFormElement {
  const key = el("input", { type: "password", spellcheck: "false", autocomplete: "off", placeholder: text.pasteGeminiKey, "aria-label": text.geminiKey });
  const button = el("button", { type: "submit", class: "btn" }, [text.saveKey]);
  const error = el("p", { class: "alert", role: "alert" });
  const form = el("form", { class: "mode-key", "data-part": "task-model-key", "data-draft": "gemini-key" }, [key, button, error]);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const pasted = key.value.trim();
    setText(error, pasted === "" ? text.noGeminiKey : "");
    if (pasted === "") return key.focus();
    button.disabled = true;
    try {
      await store(pasted);
      key.value = "";
    } catch {
      setText(error, fill(text.keyNotSaved, { variable: GEMINI_KEY }));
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
  const locale = resolveUiLocale(settings().uiLanguage);
  const text = textFor(settings());
  const { qwenSetup } = text;
  const inUse = inUseNote(readVoice(api), dictates);
  const unchecked = el("p", { class: "alert", role: "alert" });
  let brains: Brains = { "qwen-omni": NOT_CHECKED, "gemini-live": NOT_CHECKED };

  const refresh = async (): Promise<void> => {
    try {
      brains = await api.brainStatus();
      setText(unchecked, "");
    } catch (error) {
      setText(unchecked, fill(text.unchecked, { reason: reasonOf(error, locale) }));
    }
    sync();
  };

  const keyField = geminiKeyField(text, async (key) => {
    await api.storeKey(GEMINI_KEY, key);
    await keyStored();
  });
  const configured = modeRow("configured", "", []);
  const streaming = modeRow("gemini-live", text.streaming, [keyField]);
  streaming.name.after(el("span", { class: "mode-tag" }, [text.experimental]));
  const fields = el("fieldset", { "aria-label": qwenSetup.title });
  const change = el("button", { type: "button", class: "btn link" }, [qwenSetup.change]);
  const locked = el("span", { class: "hint", hidden: "" }, [qwenSetup.locked]);
  const missing = el("span");
  const advanced = el("details", { class: "hint" }, [
    el("summary", {}, [qwenSetup.advanced]),
    `${qwenSetup.variables} `,
    missing,
  ]);
  const setup = el("div", { class: "voice-page" }, [change, fields, locked, advanced]);
  const qwen = modeRow("qwen-omni", text.qwen, [setup]);
  const other = el("details", { class: "mode-other" }, [el("summary", { class: "hint" }, [text.anotherModel]), qwen.node]);
  const saved = el("p", { class: "ok", role: "status", "data-part": "task-model-saved" });
  const note = el("p", { class: "hint", "data-part": "task-model-note" });
  setText(configured.hint, text.configured);

  let busy = false;
  let saving = false;
  const lock = (): void => {
    fields.disabled = busy || saving;
    change.disabled = busy;
    setShown(locked, busy);
  };
  const store = async (workspace: QwenWorkspace | null, pasted: string): Promise<string> => {
    if (busy || saving || settings().privateMode) return qwenSetup.unavailable;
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
      setText(saved, qwenSetup.saved);
      return "";
    } catch (error) {
      if (workspace && !workspaceSaved) return reasonOf(error, locale);
      return workspaceSaved ? qwenSetup.onlyWorkspaceSaved : qwenSetup.keyNotSaved;
    } finally {
      saving = false;
      lock();
    }
  };
  const edit = (): void => {
    const current = settings().qwenWorkspace;
    const gaps = brains["qwen-omni"].missing;
    const fromEnv = !current && gaps.every((name) => name === QWEN_KEY);
    const boxes = workspaceFields(current, gaps.includes(QWEN_KEY), qwenSetup.save, locale, store,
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
    setText(configured.name, configuredName(now.model, locale));
    syncBrain("gemini-live", streaming, now);
    syncBrain("qwen-omni", qwen, now);
    const status = brains["qwen-omni"];
    const shown = !now.privateMode && (status.available || status.missing.length > 0);
    setShown(setup, shown);
    setText(missing, status.missing.length ? fill(qwenSetup.missing, { variables: status.missing.join(", ") }) : "");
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
    if (done) setText(saved, text.saved);
  };
  for (const { value, input } of [configured, streaming, qwen]) {
    input.addEventListener("change", () => input.checked && void picked(value));
  }

  await refresh();
  const group = el("div", { role: "radiogroup", "aria-label": text.title }, [configured.node, streaming.node, other]);
  const node = el("section", {}, [el("h3", {}, [text.title]), inUse.node, group, unchecked, saved, note]);
  return { node, sync, refresh, busy(on) { busy = on; lock(); } };
}
