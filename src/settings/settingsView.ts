import { historyMeta, inSentenceCase } from "../core/format";
import { DEMO_MODEL, formatModelRef, isDemoModel, type ModelRef } from "../core/modelRef";
import { ACTIONS, findClashes, isGlobal, keysLabel, keysOf, recordedKeys, usedBy, type Action, type Bindings, type Platform, type PressedKeys } from "../core/shortcuts";
import { onboardingCopy, resolveUiLocale } from "../core/uiLocale";
import { el } from "../ui/dom";
import { repositoryLink } from "../ui/starPrompt";
import { dictationNote, VOICE_UNAVAILABLE } from "../ui/voice";
import type { View } from "../core/overlayState";
import { modelCheckHint, classifyModelConnection, type Appearance, type HistoryItem, type Install, type Language, type Settings, type SettingsApi, type UpdateStatus } from "./api";
import { Drafts, hasUnsaved } from "./drafts";
import { realtimeInUse, taskModelInUse, tasksInUse } from "./inUse";
import { createModelPicker, whileLocked } from "./modelPicker";
import { notesPane } from "./notesPane";
import { StoredSettings, type Change, type Draw } from "./storedSettings";
import { configuredName, createTaskModes, type TaskModes } from "./taskModes";
import { VoicePane } from "./voicePane";

export interface SettingsView {
  /** Settings another window saved: later changes here are made on top of them. */
  update(next: Settings): void;
  show(pane: string): Promise<void>;
  /** Whether a voice is on or a task runs, which locks the Voice page. */
  voiceBusy(on: boolean): void;
}

const PANES = [
  ["models", "Models"],
  ["voice", "Voice"],
  ["appearance", "Appearance"],
  ["shortcuts", "Shortcuts"],
  ["privacy", "Privacy and safety"],
  ["notes", "Notes for one app"],
  ["history", "History"],
  ["updates", "Updates"],
] as const;

type Pane = (typeof PANES)[number][0];
const ZH_PANES: Record<Pane, string> = {
  models: "模型", voice: "语音", appearance: "外观", shortcuts: "快捷键",
  privacy: "隐私与安全", notes: "应用备注", history: "任务历史", updates: "更新",
};
const RU_PANES: Record<Pane, string> = {
  models: "Модели", voice: "Голос", appearance: "Вид", shortcuts: "Горячие клавиши",
  privacy: "Конфиденциальность", notes: "Заметки для приложения", history: "История", updates: "Обновления",
};
const LABELS = Object.fromEntries(PANES) as Record<Pane, string>;

const ZH_ACTIONS: Record<Action, string> = {
  toggle: "打开或关闭面板", pause: "暂停或继续", mic: "麦克风", modeAct: "前台执行", modeDry: "预演",
  modeGuide: "引导", modeBackground: "后台执行", allow: "允许操作", skip: "跳过操作", rerun: "重新执行",
  history: "任务历史", settings: "设置",
};

const RU_ACTIONS: Record<Action, string> = {
  toggle: "Открыть или закрыть панель", pause: "Пауза или продолжить", mic: "Микрофон", modeAct: "Режим Действия", modeDry: "Пробный запуск",
  modeGuide: "Режим Подсказки", modeBackground: "Фоновый режим", allow: "Разрешить подтверждение", skip: "Пропустить подтверждение", rerun: "Повторить",
  history: "История", settings: "Настройки",
};

const ACTION_LABELS: Record<Action, string> = {
  toggle: "Open or close",
  pause: "Pause or resume",
  mic: "Microphone",
  modeAct: "Act mode",
  modeDry: "Dry run mode",
  modeGuide: "Guide mode",
  modeBackground: "Background mode",
  allow: "Allow a confirmation",
  skip: "Skip a confirmation",
  rerun: "Run again",
  history: "History",
  settings: "Settings",
};

const VIEWS: [View, string][] = [
  ["pill", "Current step"],
  ["panel", "All steps"],
];

const barPlaces = (platform: Platform): [Appearance, string][] => [
  ["pill", "Top of screen"],
  ["popover", platform === "mac" ? "Under the menu bar icon" : "By the tray icon"],
];

/** Each language by its own name, so a person who reads only that one finds it. */
export const LANGUAGES: [Language, string][] = [
  ["auto", "Automatic"],
  ["en", "English"],
  ["zh-CN", "中文（简体）"],
  ["ru", "Русский"],
  ["ja", "日本語"],
  ["ko", "한국어"],
  ["es", "Español"],
  ["fr", "Français"],
  ["de", "Deutsch"],
];

const isPane = (pane: string): pane is Pane => PANES.some(([id]) => id === pane);

const alert = (message: string): HTMLElement => el("p", { role: "alert", class: "alert" }, [message]);

function field(label: string, control: HTMLElement, hint = ""): HTMLElement {
  const parts: (Node | string)[] = [el("span", { class: "label" }, [label]), control];
  if (hint !== "") parts.push(el("span", { class: "hint" }, [hint]));
  return el("label", { class: "field-row" }, parts);
}

interface Saving {
  follow: (draw: Draw) => void;
  /** Saves one change; when it is refused, the reason shows under the control's row and the answer is false. */
  save: (change: Change, control: HTMLElement) => Promise<boolean>;
}

/** Says in view why a change was refused: under the control's row, or on top of the page now open when that row is gone. */
function explain(reason: string, control: HTMLElement, page: HTMLElement): HTMLElement {
  const around = control.closest(".field-row");
  const row = around === null ? control : around;
  const said = alert(row.isConnected ? reason : `Your last change was not saved: ${reason}`);
  if (row.isConnected) row.after(said);
  else page.prepend(said);
  said.scrollIntoView({ block: "nearest" });
  return said;
}

/** Why changes were refused, said where the person looks. */
class Refusals {
  private said: HTMLElement[] = [];
  /** Those said on a page that another one is about to replace. */
  private late: [string, HTMLElement][] = [];
  private loading = 0;

  constructor(private readonly page: HTMLElement) {}

  clear(): void {
    for (const said of this.said) said.remove();
    this.said = [];
    this.late = [];
  }

  say(reason: string, control: HTMLElement): void {
    this.sayAgainIfReplaced(reason, control);
    this.said.push(explain(reason, control, this.page));
  }

  /** The model form says its own reasons, which are lost with its page. */
  sayForForm(reason: string, form: HTMLElement): void {
    if (form.isConnected) this.sayAgainIfReplaced(reason, form);
    else this.say(reason, form);
  }

  /** Replaces the page once `load` is done, and says again there what was refused meanwhile. */
  async whileLoading(load: () => Promise<void>): Promise<void> {
    this.loading += 1;
    try {
      await load();
    } finally {
      this.loading -= 1;
    }
    if (this.loading > 0) return;
    for (const [reason, control] of this.late.splice(0)) this.say(reason, control);
  }

  private sayAgainIfReplaced(reason: string, control: HTMLElement): void {
    if (this.loading > 0) this.late.push([reason, control]);
  }
}

/** One choice out of a few, side by side in one row. */
function segments<K extends "appearance" | "defaultView">(name: K, label: string, options: [Settings[K], string][], { follow, save }: Saving, hint: string): HTMLElement {
  const buttons = options.map(([value, text]) => {
    const input = el("input", { type: "radio", name, value });
    follow((stored) => (input.checked = value === stored[name]));
    input.addEventListener("change", () => input.checked && void save(() => ({ [name]: value }), input));
    return el("label", {}, [input, el("span", {}, [text])]);
  });
  return el("div", { class: "field-row" }, [
    el("span", { class: "label" }, [label]),
    el("div", { class: "segments", role: "radiogroup", "aria-label": label, "aria-describedby": `${name}-hint` }, buttons),
    el("span", { class: "hint", id: `${name}-hint` }, [hint]),
  ]);
}

/** What saving a model did: nothing for the next task while a realtime model runs the tasks. Empty once another model was saved elsewhere. */
function savedLine(model: ModelRef, now: Settings): string {
  const name = formatModelRef(model);
  if (name !== formatModelRef(now.model)) return "";
  const copy = onboardingCopy(resolveUiLocale(now.uiLanguage));
  if (taskModelInUse(now) === "configured") return copy.savedLocally(name);
  return copy.savedNotInUse(name, tasksInUse(now), configuredName(model, resolveUiLocale(now.uiLanguage) === "zh-CN", resolveUiLocale(now.uiLanguage) === "ru"));
}

interface SavedNote {
  node: HTMLElement;
  say: (model: ModelRef, now: Settings) => void;
  clear: () => void;
}

/** What the last save of the model form did, kept true while the page is open: the person may pick what runs the tasks after it. */
function savedNote(follow: Saving["follow"]): SavedNote {
  const node = el("p", { class: "ok", role: "status", "data-part": "model-saved" });
  let lineFor = (_now: Settings): string => "";
  const clear = (): void => {
    lineFor = () => "";
    node.textContent = "";
  };
  const say = (model: ModelRef, now: Settings): void => {
    lineFor = (then) => savedLine(model, then);
    node.textContent = lineFor(now);
  };
  follow((now) => (node.textContent = lineFor(now)));
  return { node, say, clear };
}

/** Whether folding the section would hide something: typed text, a save that is still running, or why one was refused. */
const isBusy = (section: HTMLElement): boolean => hasUnsaved(section) || section.querySelector("fieldset:disabled, .alert:not(:empty)") !== null;

/** The model form under its title. It folds away when a realtime model takes over the tasks, unless it is busy. */
function modelSection(follow: Saving["follow"], content: HTMLElement[]): HTMLElement {
  const title = el("h3");
  const why = el("span", { class: "hint" });
  const node = el("details", { class: "model-form", "data-part": "model-form" }, [el("summary", {}, [title, why]), ...content]);
  let wasUsed: boolean | null = null;
  follow((now) => {
    const instead = realtimeInUse(now);
    title.textContent = configuredName(now.model, resolveUiLocale(now.uiLanguage) === "zh-CN", resolveUiLocale(now.uiLanguage) === "ru");
    why.textContent = instead === null ? "" : ` (not used while ${instead} is on)`;
    const used = instead === null;
    if (used !== wasUsed) node.open = used || isBusy(node);
    wasUsed = used;
  });
  return node;
}

/** What the last check says: that this is the latest version, that there is a newer one, or why it is not known. */
function checkResult({ available, lastCheck }: UpdateStatus, zh: boolean, ru = false): HTMLElement[] {
  const lines: HTMLElement[] = [];
  if (typeof lastCheck === "object") lines.push(el("p", { class: "warn" }, [zh ? `检查失败：${lastCheck.failed}` : ru ? `Не удалось проверить: ${lastCheck.failed}` : `Could not check: ${lastCheck.failed}`]));
  if (available !== null) lines.push(el("p", { class: "ok" }, [zh ? `有新版本 ${available.version}` : ru ? `Доступно обновление: ${available.version}` : `Update available: ${available.version}`]));
  if (lines.length > 0) return lines;
  return [el("p", { class: "hint" }, [lastCheck === "notYet" ? (zh ? "尚未检查" : ru ? "Ещё не проверялось" : "Not checked yet") : (zh ? "已是最新版本" : ru ? "У вас последняя версия" : "Up to date")])];
}

/** Where an install stands, in words; nothing when none was asked for. */
function installResult(install: Install, zh: boolean, ru = false): HTMLElement[] {
  switch (install.state) {
    case "idle":
      return [];
    case "downloading":
      return [el("p", { class: "hint" }, [(zh ? "下载中…" : ru ? "Загружаюсь…" : "Downloading…") + (install.percent === null ? "" : ` ${install.percent}%`)])];
    case "ready":
      return [el("p", { class: "warn" }, [zh ? `已下载。${install.why}` : ru ? `Загружено. ${install.why}` : `Downloaded. ${install.why}`])];
    case "installing":
      return [el("p", { class: "hint" }, [zh ? "正在安装，openSkydive 将自动重启。" : ru ? "Устанавливаюсь; openSkydive перезапустится сам." : "Installing. openSkydive closes and opens again."])];
    case "failed":
      return [el("p", { class: "warn" }, [zh ? `安装失败：${install.why}` : ru ? `Не удалось установить: ${install.why}` : `Could not install: ${install.why}`])];
  }
}

type UpdateCalls = Pick<SettingsApi, "checkForUpdate" | "installUpdate" | "cancelInstall" | "openUpdate">;

/** The running version, what the last check and an install say, and the buttons that go with it. While a check is
 * `running`, `api.checkForUpdate` returns that one. Give `moved` each step of an install. */
function updateLine(first: UpdateStatus, running: boolean, api: UpdateCalls, zh: boolean, ru = false): { line: HTMLElement; moved: (install: Install) => void } {
  let status = first;
  const line = el("div", { "data-part": "update" });
  const result = el("div", { role: "status" });
  const press = (label: string, kind: string, pressed: () => void): HTMLButtonElement => {
    const button = el("button", { type: "button", class: kind }, [label]);
    button.addEventListener("click", pressed);
    return button;
  };
  const checkNow = press(zh ? "立即检查" : ru ? "Проверить сейчас" : "Check now", "btn", () => askNow());
  const cancel = press(zh ? "取消" : ru ? "Отмена" : "Cancel", "btn", () => void api.cancelInstall());
  const install = press(zh ? "安装并重启" : ru ? "Установить и перезапустить" : "Install and restart", "btn primary", () => {
    if (status.available === null) return;
    if (status.install.state !== "ready") moved({ state: "downloading", percent: null });
    api.installUpdate(status.available.version).catch((error: unknown) => moved({ state: "failed", why: messageOf(error) }));
  });
  const download = (kind: string): HTMLButtonElement =>
    press(zh ? "下载" : ru ? "Скачать" : "Download", kind, () => {
      line.querySelector("[role=alert]")?.remove();
      api.openUpdate().catch((error: unknown) => line.append(alert(messageOf(error))));
    });
  const buttons = (): HTMLButtonElement[] => {
    if (status.install.state === "downloading") return [cancel];
    if (status.install.state === "installing") return [];
    if (status.available === null) return [checkNow];
    return status.canInstall ? [install, download("btn"), checkNow] : [download("btn primary"), checkNow];
  };
  const show = (): void => {
    result.replaceChildren(...checkResult(status, zh, ru), ...installResult(status.install, zh, ru));
    line.replaceChildren(el("p", {}, [`openSkydive ${status.current}`]), result, el("div", { class: "actions" }, buttons()));
  };
  const moved = (now: Install): void => {
    status = { ...status, install: now };
    show();
  };
  const askNow = (): void => {
    checkNow.disabled = true;
    result.replaceChildren(el("p", { class: "hint" }, [zh ? "检查中…" : ru ? "Проверяем…" : "Checking…"]));
    void api
      .checkForUpdate()
      .catch((error: unknown): UpdateStatus => ({ ...status, lastCheck: { failed: messageOf(error) } }))
      .then((found) => {
        status = found;
        show();
        checkNow.disabled = false;
      });
  };
  show();
  if (running) askNow();
  return { line, moved };
}

/** An action whose default keys you gave to another action: it has none until you set some. */
const NOT_SET = "Not set (its key is taken)";

/** Why, when this very key has another action already under another name: by its place, from an earlier version. */
function usedElsewhere(action: Action, pressed: PressedKeys, bindings: Bindings, platform: Platform): string | null {
  const now = usedBy(pressed, bindings, platform);
  return now === undefined || now === action ? null : `${keysLabel(pressed.letter, platform)} is used by ${ACTION_LABELS[now]}`;
}

/** Why these keys cannot be bound to the action, or `null` when they can. */
function refusal(action: Action, pressed: PressedKeys, bindings: Bindings, platform: Platform): string | null {
  const keys = recordedKeys(action, pressed, platform);
  if (isGlobal(action) && !keys.includes("+")) {
    const modifiers = platform === "mac" ? "Ctrl, ⌥, ⇧ or ⌘" : "Ctrl, Alt, Shift or Win";
    return `The open shortcut needs ${modifiers} with the key.`;
  }
  const clash = findClashes({ ...bindings, [action]: keys })[0];
  if (clash === undefined) return usedElsewhere(action, pressed, bindings, platform);
  return `${keysLabel(clash.keys, platform)} is used by ${clash.actions.map((a) => ACTION_LABELS[a]).join(" and ")}`;
}

/** Tab alone moves on to the next control, so it is not recorded. */
const isLeaving = (keys: string): boolean => keys === "Tab" || keys === "Shift+Tab";

/** A button that shows an action's keys; click it, then press new keys. Esc or leaving it cancels. */
function keyRecorder(action: Action, shown: string, pressed: (keys: PressedKeys) => void): HTMLButtonElement {
  const button = el("button", { type: "button", class: "btn key-recorder", "data-action": action }, [shown]);
  let recording = false;
  const showKeys = (text: string, listening: boolean): void => {
    recording = listening;
    button.textContent = text;
  };
  button.addEventListener("click", () => {
    showKeys("Press keys…", true);
    button.focus(); // WebKit on a Mac gives a clicked button no focus, and the keys go elsewhere.
  });
  button.addEventListener("blur", () => recording && showKeys(shown, false));
  button.addEventListener("keydown", (event) => {
    const keys = recording && !event.isComposing && event.keyCode !== 229 ? keysOf(event) : null;
    if (keys === null) return;
    showKeys(shown, false);
    if (isLeaving(keys.place)) return;
    event.preventDefault();
    if (keys.place !== "Escape") pressed(keys);
  });
  return button;
}

/** One action's row: its name, its keys to record, Reset when it was changed, and `note` under the keys when given. */
function shortcutRow(
  action: Action,
  shown: string,
  changed: boolean,
  note: string | null,
  record: (action: Action, keys: PressedKeys) => void,
  reset: (action: Action) => void,
  zh: boolean,
  ru = false,
): HTMLElement {
  const parts: HTMLElement[] = [el("span", { class: "label" }, [(zh ? ZH_ACTIONS : ru ? RU_ACTIONS : ACTION_LABELS)[action]]), keyRecorder(action, shown, (keys) => record(action, keys))];
  if (changed) {
    const button = el("button", { type: "button", class: "btn link" }, [zh ? "重置" : ru ? "Сброс" : "Reset"]);
    button.addEventListener("click", () => reset(action));
    parts.push(button);
  }
  if (note !== null) parts.push(el("span", { class: "hint" }, [note]));
  return el("div", { class: "field-row shortcut-row" }, parts);
}

const messageOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));

interface PrivateModeDeps extends Saving {
  running: () => Promise<string[]>;
}

/** The Private mode switch and, while it is on, the app it shares. */
function privateModeRows({ follow, save, running }: PrivateModeDeps, zh: boolean, ru = false): HTMLElement[] {
  const input = el("input", { type: "checkbox" });
  const row = field(zh ? "隐私模式" : ru ? "Приватный режим" : "Private mode", input, zh ? "仅查看和操作所选应用，不记录历史。开启或切换应用会结束当前任务。" : ru ? "Агент видит и работает только в выбранном приложении. История не пишется. Включение или смена приложения завершает текущую задачу." : "The agent sees and acts in only the app you pick. Nothing is written to History. Turning this on, or picking another app, ends a task that runs.");
  const shared = el("div", { "data-part": "shared-app" });
  let drawShared: Draw = () => {};
  input.addEventListener("change", () => {
    const privateMode = input.checked;
    void save(() => ({ privateMode }), input);
  });
  follow((stored) => {
    input.checked = stored.privateMode;
    if (!stored.privateMode) shared.replaceChildren();
    else if (!shared.hasChildNodes()) drawShared = addSharedApp(shared, stored, running(), save);
    drawShared(stored);
  });
  return [row, shared];
}

/** Adds the choice of the running app to share, with the app picked earlier on top when it is not running now. */
function addSharedApp(into: HTMLElement, initial: Settings, running: Promise<string[]>, save: Saving["save"]): Draw {
  const select = el("select");
  const locale = resolveUiLocale(initial.uiLanguage);
  const zh = locale === "zh-CN";
  const ru = locale === "ru";
  const row = field(zh ? "共享应用" : ru ? "Разрешённое приложение" : "Shared app", select, zh ? "仅列出运行中的应用，拒绝访问其他应用或整个屏幕。" : ru ? "Перечислены запущенные приложения. Шаги, касающиеся другого приложения или всего экрана, будут отклонены." : "Running apps are listed. Steps that reach another app or the whole screen are refused.");
  let stored = initial;
  let apps: string[] = [];
  const draw: Draw = (next) => {
    stored = next;
    const picked = stored.privateApp;
    const names = picked === null || apps.includes(picked) ? apps : [picked, ...apps];
    select.replaceChildren(el("option", { value: "" }, [zh ? "选择应用…" : ru ? "Выберите приложение…" : "Pick an app…"]), ...names.map((name) => el("option", { value: name }, [name])));
    select.value = picked === null ? "" : picked;
  };
  running.then(
    (found) => {
      apps = found;
      draw(stored);
    },
    (error: unknown) => row.after(alert(messageOf(error))),
  );
  select.addEventListener("change", () => {
    const privateApp = select.value === "" ? null : select.value;
    void save(() => ({ privateApp }), select);
  });
  into.append(row);
  return draw;
}

/**
 * The Settings window. It reads and writes through the api and holds no rules of its own beyond checking input.
 * `voice` says whether speech recognition exists here; without it the mic switch is greyed out and the mic shortcut says why
 * (`voiceWhy`, when known). `onDevice`: speech becomes text on this computer only.
 */
export async function createSettingsView(root: HTMLElement, api: SettingsApi, initial: string, voice: boolean, voiceWhy?: string | null, onDevice?: boolean): Promise<SettingsView> {
  const stored = new StoredSettings(await api.load(), (next) => api.save(next));
  const follow = (draw: Draw): void => stored.follow(draw);
  const chinese = (): boolean => resolveUiLocale(stored.now.uiLanguage) === "zh-CN";
  const russian = (): boolean => resolveUiLocale(stored.now.uiLanguage) === "ru";
  let pane: Pane = isPane(initial) ? initial : "models";
  const body = el("section", { class: "pane" });
  const nav = el("nav", { "aria-label": chinese() ? "设置" : russian() ? "Настройки" : "Settings" });
  root.replaceChildren(el("div", { class: "settings" }, [nav, body]));

  /** Looks again, on the open Models page, which modes can be picked: a key may have been saved elsewhere. */
  let activeModes: TaskModes | undefined;
  let busy = false;

  const refusals = new Refusals(body);
  const drafts = new Drafts<Pane>(body);
  const save = async (change: Change, control: HTMLElement): Promise<boolean> => {
    refusals.clear();
    try {
      await stored.change(change);
      return true;
    } catch (error) {
      refusals.say(messageOf(error), control);
      return false;
    }
  };

  let checking: Promise<UpdateStatus> | null = null;
  /** One check at a time, also when the pane is left and opened again while it runs. */
  const checkForUpdate = (): Promise<UpdateStatus> => {
    checking ??= api.checkForUpdate().finally(() => (checking = null));
    return checking;
  };

  const updateCalls: UpdateCalls = {
    checkForUpdate,
    installUpdate: (version) => api.installUpdate(version),
    cancelInstall: () => api.cancelInstall(),
    openUpdate: () => api.openUpdate(),
  };
  let installMoved: (install: Install) => void = () => {};
  api.onInstall((install) => installMoved(install));

  type Switch = "showMascot" | "confirmRisky" | "confirmAll" | "pauseOnInput" | "backgroundInput" | "voiceApprovals" | "keepHistory" | "mcpEnabled" | "micOn" | "showShortcutHints" | "checkUpdates";
  const toggle = (label: string, key: Switch, hint: string) => {
    const input = el("input", { type: "checkbox" });
    follow((now) => (input.checked = now[key]));
    input.addEventListener("change", () => {
      const on = input.checked;
      void save(() => ({ [key]: on }), input);
    });
    return field(label, input, hint);
  };

  /** A switch shown off and greyed out, which saves nothing. */
  const unavailableToggle = (label: string, why: string) => {
    const input = el("input", { type: "checkbox" });
    input.disabled = true;
    return field(label, input, why);
  };
  const voiceUnavailable = voiceWhy ?? `${VOICE_UNAVAILABLE}.`;

  const setupCheck = (): HTMLElement => {
    const zh = chinese();
    const ru = russian();
    const run = el("button", { type: "button", class: "btn" }, [zh ? "检查配置" : ru ? "Проверить настройку" : "Check setup"]);
    const online = el("input", { type: "checkbox" });
    const results = el("div", { role: "status" });
    let revision = 0;
    let localOnly = true;
    follow((now) => {
      revision++;
      results.replaceChildren();
      localOnly = now.privateMode || isDemoModel(now.model);
      online.checked = false;
      online.disabled = localOnly || run.disabled;
    });
    run.addEventListener("click", async () => {
      const current = revision;
      const testedOnline = online.checked;
      run.disabled = online.disabled = true;
      const copy = onboardingCopy(resolveUiLocale(stored.now.uiLanguage));
      results.textContent = copy.checking;
      try {
        const rows = await api.checkSetup(testedOnline);
        if (revision !== current) return;
        const verdict = classifyModelConnection(rows, testedOnline);
        const summaryText =
          verdict === "verified"
            ? copy.connectionVerified
            : verdict === "failed"
              ? copy.connectionFailed
              : copy.connectionNotTested;
        const summary = testedOnline
          ? [
              el(
                "p",
                { class: verdict === "verified" ? "ok" : "warn", "data-part": "connection-status", "data-connection": verdict },
                [summaryText],
              ),
            ]
          : [];
        results.replaceChildren(
          ...summary,
          ...rows.map((row) => {
            const { name, status, text } = row;
            const label = status === "ok" ? copy.localCheckOk : status === "missing" ? copy.localCheckActionNeeded : copy.localCheckWarn;
            const hint = modelCheckHint(row, resolveUiLocale(stored.now.uiLanguage));
            return el("p", { class: status === "ok" ? "ok" : "warn", ...(name === undefined ? {} : { "data-row": name }) }, [
              label + " · " + text + hint,
            ]);
          }),
        );
      } catch (error) {
        if (revision === current) results.textContent = messageOf(error);
      } finally {
        run.disabled = online.checked = false;
        online.disabled = localOnly;
      }
    });
    return el("div", { "data-part": "setup-check" }, [
      run,
      field(zh ? "同时测试连接（可能产生费用）" : ru ? "Также тестировать связь (возможен расход)" : "Include connection tests (may incur charges)", online,
        zh ? "默认仅在本机检查已保存的配置。测试连接可能发送固定提示词或建立会话，不发送音频或截图。" : ru ? "По умолчанию сохранённая настройка проверяется локально. Тест связи может отправить фиксированный запрос или открыть сессию. Без аудио и скриншотов." : "Checks saved settings locally by default. Connection tests may send a fixed prompt or open a session. No audio or screenshots."),
      results,
    ]);
  };

  /** Filled in when the check answers, a few seconds later; the pane is usable meanwhile. */
  const localModelLine = (): HTMLElement => {
    const line = el("div", { "data-part": "local-model" }, [el("p", { class: "hint" }, [chinese() ? "检查中…" : russian() ? "Проверяем…" : "Checking…"])]);
    api.localModelStatus().then(
      (found) => {
        const parts = [el("p", { class: found.status === "ok" ? "ok" : "warn" }, [found.text])];
        if (found.fix !== null) parts.push(el("p", { class: "hint" }, [found.fix]));
        line.replaceChildren(...parts);
      },
      (error: unknown) => line.replaceChildren(el("p", { class: "warn" }, [russian() ? `Быстрая локальная модель: не проверена (${messageOf(error)})` : `Fast local model: not checked (${messageOf(error)})`])),
    );
    return line;
  };

  /** The Start at login switch. The system's login item is its only state, so it asks the system each time it is drawn. */
  const startAtLoginRow = async (): Promise<HTMLElement> => {
    const label = chinese() ? "登录时启动" : russian() ? "Запуск при входе" : "Start at login";
    const row = el("div", { "data-part": "start-at-login" });
    /** Draws what the system says and returns it, or null when the system cannot be read. */
    const fill = async (): Promise<boolean | null> => {
      let on: boolean;
      try {
        on = await api.startAtLogin();
      } catch (error) {
        row.replaceChildren(unavailableToggle(label, `Not available: ${messageOf(error)}`));
        return null;
      }
      const input = el("input", { type: "checkbox" });
      input.checked = on;
      input.addEventListener("change", async () => {
        refusals.clear();
        const asked = input.checked;
        // Locked until fill() draws a fresh switch, so a second change cannot be compared with the first one's answer.
        input.disabled = true;
        try {
          await api.setStartAtLogin(asked);
        } catch (error) {
          await fill();
          refusals.say(messageOf(error), row);
          return;
        }
        // The system can accept a change and keep the item as it was, for example one it cannot remove.
        const now = await fill();
        if (now !== null && now !== asked) {
          refusals.say(russian() ? `Система не изменила «Запуск при входе». Сейчас: ${now ? "вкл" : "выкл"}.` : `The system did not change Start at login. It is still ${now ? "on" : "off"}.`, row);
        }
      });
      row.replaceChildren(field(label, input, chinese() ? "登录后打开 openSkydive，不开启麦克风或启动任务。" : russian() ? "Открывает openSkydive при входе в систему. Микрофон остаётся выключенным, задачи не запускаются." : "Opens openSkydive when you sign in. The microphone stays off and no task starts."));
      return on;
    };
    await fill();
    return row;
  };

  // Cloud voice does not start with the bar on Linux (`voiceOnOpen` in main.ts).
  const makeVoicePane = () => new VoicePane({ zh: chinese(), ru: russian(), setup: api.voiceSetup, keeper: api.voiceKeeper, startsWithBar: api.platform() !== "linux",
    dictation: chinese() && voice
      ? "说话时，文字会出现在输入框中。" + (onDevice ? "语音仅在这台 Mac 上转写。" : "系统听写可能将音频发送给系统提供商，例如 Windows 上的微软。")
      : dictationNote({ available: voice, reason: voiceWhy, onDevice, ru: russian() }) });

  let voicePane = makeVoicePane();
  let displayed = resolveUiLocale(stored.now.uiLanguage);
  const panes: Record<Pane, (into: HTMLElement) => Promise<void>> = {
    async models(into) {
      const zh = chinese();
      const ru = russian();
      const demoOn = el("p", { class: "ok" }, [zh ? "演示模式已开启，保存模型后退出。" : ru ? "Демо включено. Сохраните модель, чтобы выключить." : "Demo is on. Save a model to turn it off."]);
      const demo = el("button", { type: "button", class: "btn" }, [zh ? "使用演示模式" : ru ? "Включить демо" : "Use Demo"]);
      const modes: TaskModes = await createTaskModes({
        api,
        dictates: voice,
        keyStored: async () => activeModes?.refresh(),
        settings: () => stored.now,
        pick: (taskModel) => save(() => ({ taskModel }), modes.node),
      });
      activeModes = modes;
      modes.busy(busy);
      follow(({ model }) => {
        modes.sync();
        demoOn.hidden = !isDemoModel(model);
        demo.disabled = isDemoModel(model);
      });
      const saved = savedNote(follow);
      const verifyHint = el("p", { class: "hint", "data-part": "saved-verify-hint", hidden: "" });
      const picker = createModelPicker(
        {
          keyStatus: (provider) => api.keyStatus(provider),
          storeKey: async (variable, key) => {
            await api.storeKey(variable, key);
            await modes.refresh();
          },
          saveModel: async (change) => {
            await stored.change(() => change);
            refusals.clear();
          },
          ...(api.openKeyPage === undefined ? {} : { openKeyPage: (provider) => api.openKeyPage!(provider) }),
        },
        {
          inUse: stored.now,
          saveLabel: zh ? "保存" : ru ? "Сохранить" : "Save",
          locale: resolveUiLocale(stored.now.uiLanguage),
          actions: [demo],
          saved: ({ model }) => {
            saved.say(model, stored.now);
            const copy = onboardingCopy(resolveUiLocale(stored.now.uiLanguage));
            verifyHint.textContent = copy.savedCheckPrompt;
            verifyHint.hidden = isDemoModel(model) || stored.now.privateMode;
            drafts.forget("models", picker, () => void render());
          },
          refused: (reason) => refusals.sayForForm(reason, picker),
        },
      );
      picker.dataset["draft"] = "model";
      picker.addEventListener("input", () => {
        saved.clear();
        verifyHint.hidden = true;
      });
      demo.addEventListener("click", async () => {
        if (!(await whileLocked(demo, () => save(() => ({ model: DEMO_MODEL }), picker)))) return;
        picker.reset();
        drafts.forget("models", picker, () => {});
        await show("models");
      });
      into.append(
        setupCheck(),
        modes.node,
        modelSection(follow, [
          demoOn,
          picker,
          el("p", { class: "hint" }, [
            zh ? "演示模式只播放预设任务，无需密钥，不调用模型、不联网，也不会实际点击或输入。" : ru ? "Демо проигрывает записанную задачу, чтобы показать openSkydive в работе, без ключа. Модель не запускается, ничего не отправляется в сеть, ничего не нажимается и не печатается." : "Demo plays a scripted task so you can see openSkydive work with no key. No model runs, nothing is sent over the network, and nothing is clicked or typed.",
          ]),
        ]),
        saved.node,
        verifyHint,
      );
      into.append(el("h3", {}, [zh ? "快速本地模型" : ru ? "Быстрая локальная модель" : "Fast local model"]), localModelLine());
    },
    async voice(into) {
      into.append(voicePane.node);
      follow((now) => voicePane.draw(now));
      voicePane.open();
    },
    async appearance(into) {
      const zh = chinese();
      const ru = russian();
      into.append(
        toggle(zh ? "显示吉祥物" : ru ? "Показывать маскота" : "Show mascot", "showMascot", zh ? "点击吉祥物打开面板，拖动可移动位置，右键可暂时隐藏。" : ru ? "Glide показывает ход задачи. Нажмите — откроется панель, перетащите куда нужно, правый клик — спрятать до следующего запуска. Выключите и включите, чтобы вернуть раньше." : "Glide shows how the task is going. Click it to open the bar, drag it anywhere, or right-click it to hide it until the next start. Turn this off and on to bring it back sooner."),
        segments("appearance", zh ? "面板位置" : ru ? "Положение панели" : "Bar position", zh ? [["pill", "屏幕顶部"], ["popover", api.platform() === "mac" ? "菜单栏图标下方" : "托盘图标旁"]] : ru ? [["pill", "Сверху экрана"], ["popover", api.platform() === "mac" ? "Под значком в строке меню" : "У значка в трее"]] : barPlaces(api.platform()), { follow, save },
          zh ? (api.platform() === "linux" ? "Linux 上面板始终显示在屏幕顶部。" : "选择面板打开的位置。") : ru ? (api.platform() === "linux" ? "В Linux панель всегда открывается сверху экрана." : "Где открывается панель.") : api.platform() === "linux" ? "On Linux the bar opens at the top of the screen either way." : "Where the bar opens."),
        segments("defaultView", zh ? "任务执行时" : ru ? "Во время задачи" : "While a task runs", zh ? [["pill", "当前步骤"], ["panel", "全部步骤"]] : ru ? [["pill", "Текущий шаг"], ["panel", "Все шаги"]] : VIEWS, { follow, save },
          zh ? "从下个任务开始生效。执行中使用唤出快捷键可查看全部步骤。" : ru ? "Применяется к следующей задаче. Горячая клавиша вызова переключает текущую задачу на все шаги." : "Applies to the next task you send. The open shortcut switches a running task to all steps."),
      );
      const micLabel = zh ? "打开面板时开启麦克风" : ru ? "Микрофон при открытии панели" : "Microphone on when the bar opens";
      into.append(voice ? toggle(micLabel, "micOn", zh ? "关闭麦克风也会结束云端语音。你仍可输入文字。" : ru ? "Выключение также завершает облачный голос. Печатать можно всегда." : "Turning it off also ends Cloud voice. You can always type instead.") : unavailableToggle(micLabel, voiceUnavailable));
      into.append(await startAtLoginRow());
      const language = el("select", { name: "language" });
      language.replaceChildren(...LANGUAGES.map(([value, label]) => el("option", { value }, [zh && value === "auto" ? "自动" : label])));
      follow((now) => (language.value = now.language));
      language.addEventListener("change", () => {
        const picked = language.value as Language;
        void save(() => ({ language: picked }), language);
      });
      into.append(
        el("h3", {}, [zh ? "语音与回复" : ru ? "Язык" : "Language"]),
        field(
          zh ? "我的语言" : ru ? "Мой язык" : "My language",
          language,
          zh ? "用于语音识别和任务回复。自动模式会根据输入判断语言。云端语音将在下次开启时生效。" : ru ? "Язык, на котором вы говорите и печатаете. Распознавание слушает его, и агент пишет на нём шаги и ответы. Автоматический режим угадывает по вводу. Смена облачного голоса применится при следующем включении." : "The language you speak and type in. Speech recognition listens for it, and the agent writes its steps and answers in it. " +
            "Automatic guesses from what you say and type. Cloud voice takes a change the next time you turn it on.",
        ),
      );
    },
    async shortcuts(into) {
      const zh = chinese();
      const ru = russian();
      const bindings = (await api.bindings()) as Bindings;
      const platform = api.platform();
      const recorderOf = (action: Action): HTMLElement => into.querySelector(`[data-action="${action}"]`) as HTMLElement;
      const store = async (action: Action, change: (shortcuts: Record<string, string>) => Record<string, string>): Promise<void> => {
        if (await save((now) => ({ shortcuts: change(now.shortcuts) }), recorderOf(action))) await show("shortcuts");
      };
      const record = (action: Action, pressed: PressedKeys): void => {
        refusals.clear();
        const refused = refusal(action, pressed, bindings, platform);
        if (refused !== null) return refusals.say(refused, recorderOf(action));
        void store(action, (shortcuts) => ({ ...shortcuts, [action]: recordedKeys(action, pressed, platform) }));
      };
      const reset = (action: Action): void => void store(action, ({ [action]: _dropped, ...rest }) => rest);
      const row = (action: Action): HTMLElement =>
        shortcutRow(
          action,
          bindings[action] === "" ? NOT_SET : keysLabel(bindings[action], platform),
          action in stored.now.shortcuts,
          action === "mic" && !voice ? voiceUnavailable : null,
          record,
          reset, zh, ru,
        );
      into.append(
        el("h3", {}, [zh ? "全局快捷键" : ru ? "Глобальные" : "Anywhere"]),
        ...ACTIONS.filter(isGlobal).map(row),
        el("p", { class: "hint" }, [zh ? "执行任务时，在一秒内连按两次 Esc 停止任务。此快捷键不可更改。" : ru ? "Стоп: Esc Esc (двойное Esc в течение секунды), пока задача идёт. Это сочетание неизменно." : "Stop: Esc Esc (press Esc twice within a second) while a task runs. This one is fixed."]),
        el("h3", {}, [zh ? "面板快捷键" : ru ? "В панели" : "In the panel"]),
        ...ACTIONS.filter((action) => !isGlobal(action)).map(row),
        el("p", { class: "hint" }, [zh ? "面板获得焦点时生效。点击快捷键后，按下新的组合键。" : ru ? "Работают, когда панель открыта и клавиатура на ней. Нажмите на сочетание, затем введите новое." : "These work while the panel is open and has the keyboard. Click a shortcut, then press the new keys."]),
        toggle(zh ? "在按钮上显示快捷键" : ru ? "Показывать клавиши на кнопках" : "Show shortcuts on buttons", "showShortcutHints", zh ? "显示面板按钮对应的快捷键。" : ru ? "Каждая кнопка на панели показывает свою клавишу." : "Each button in the overlay shows its key."),
      );
    },
    async privacy(into) {
      const zh = chinese();
      const ru = russian();
      into.append(
        toggle(
          zh ? "发送、删除或付款前询问" : ru ? "Спрашивать перед отправкой, удалением и оплатой" : "Ask before sending, deleting or paying",
          "confirmRisky",
          zh ? "根据步骤名称识别这些操作并提前询问，可能漏检。" : ru ? "Агент спрашивает перед шагами, похожими на эти. Как получится: он судит по названию шага." : "The agent asks before steps that look like these. This is best effort: it goes by how the agent names each step.",
        ),
        toggle(zh ? "每次点击或按键前询问" : ru ? "Спрашивать перед каждым нажатием" : "Ask before every click or keystroke", "confirmAll", zh ? "每次执行会产生更改的步骤前都要求确认。" : ru ? "Надёжный способ: агент спрашивает перед каждым шагом, который что-то меняет." : "The sure way: the agent asks before each step that changes anything."),
        toggle(
          zh ? "使用鼠标或键盘时暂停" : ru ? "Пауза, когда я пользуюсь мышью или клавиатурой" : "Pause when I use the mouse or keyboard",
          "pauseOnInput",
          zh ? "执行模式下，在助手操作前使用鼠标或键盘会暂停任务，可点击继续。后台模式仅在接管鼠标和键盘时暂停。" : ru ? "Только в режиме Действия: если тронуть мышь или клавиатуру прямо перед кликом или вводом агента, он поставит задачу на паузу. «Продолжить» — продолжит. В фоновом режиме пауза только во время шага, перехватывающего мышь и клавиатуру." : "Act mode only: if you touch the mouse or keyboard just before the agent clicks or types, it pauses. Resume carries on. " +
            "In Background mode they pause it only during a step that takes over the mouse and keyboard.",
        ),
        toggle(
          zh ? "允许语音确认" : ru ? "Подтверждать голосом" : "Approve confirmations by voice",
          "voiceApprovals",
          zh ? "云端语音开启后，说“确认”或“yes”允许操作，说“不要”或“no”拒绝。“好的”和“Okay”不作答。语音可能误识别且无法区分说话人。关闭后仅可点击确认，下次开启云端语音时生效。" : ru ? "С облачным голосом: скажите «yes» или «да», чтобы разрешить шаг, «no» или «нет» — отклонить. «Окей» оставляет вопрос открытым. Голос может ослышаться и не различает говорящих. Выключите, чтобы отвечать только нажатием. Применится при следующем включении облачного голоса." : "With cloud voice on, say “yes” or “确认” to approve a step, or “no” or “不要” to decline. “Okay” and “好的” leave the question open. " +
            "Voice can mishear you and cannot identify speakers. Turn off to answer only by clicking. Applies the next time you turn cloud voice on.",
        ),
      );
      if (api.platform() === "windows") {
        into.append(
          toggle(
            zh ? "直接向控件发送输入（Windows）" : ru ? "Прямой ввод в элементы управления (Windows)" : "Send input directly to controls (Windows)",
            "backgroundInput",
            zh ? "在支持的窗口中直接点击和输入，无需全局输入。应用仍可能切到前台，执行模式下的暂停设置仍有效。" : ru ? "Нажимать и печатать в поддерживаемых окнах без глобального ввода. Приложение всё ещё может выйти на передний план. Настройка паузы выше в режиме Действия сохраняется." : "Click and type in supported windows without using global input. Apps may still come forward. Your pause setting above still applies in Act mode.",
          ),
        );
      }
      into.append(
        ...privateModeRows({
          follow,
          save,
          running: () => api.runningApps(),
        }, zh, russian()),
        toggle(zh ? "保留任务历史" : ru ? "Хранить историю задач" : "Keep history", "keepHistory", zh ? "记录任务请求和结果，不保存截图。" : ru ? "Что вы просили и чем закончилось. Без скриншотов." : "What you asked and how it ended. No screenshots."),
        toggle(zh ? "允许其他智能体使用 openSkydive（MCP）" : ru ? "Разрешить другим агентам использовать openSkydive (MCP)" : "Let other agents use openSkydive (MCP)", "mcpEnabled", zh ? "允许 Claude Code 等工具在此发起任务。" : ru ? "Позволяет инструментам вроде Claude Code запускать задачи отсюда." : "Lets tools like Claude Code start tasks here."),
      );
    },
    notes: (into) => notesPane(into, api, chinese(), russian()),
    async history(into) {
      const zh = chinese();
      const ru = russian();
      const list = el("ul", { "data-part": "history", class: "history" });
      const fill = (entries: HistoryItem[]) => {
        if (entries.length === 0) return list.replaceChildren(el("li", { class: "empty" }, [zh ? "暂无任务。" : ru ? "Задач пока нет." : "No tasks yet."]));
        list.replaceChildren(
          ...entries.map((entry) =>
            el("li", { "data-outcome": entry.outcome }, [
              el("span", { class: "request" }, [inSentenceCase(entry.request)]),
              el("span", { class: "summary" }, [entry.summary || entry.outcome]),
              el("span", { class: "meta" }, [historyMeta(entry.steps, entry.durationMs, zh, ru)]),
              el("span", { class: "when" }, [new Date(entry.atMs).toLocaleString()]),
            ]),
          ),
        );
      };
      const clear = el("button", { type: "button", class: "btn" }, [zh ? "清空历史记录" : ru ? "Очистить историю" : "Clear history"]);
      clear.addEventListener("click", async () => {
        await api.clearHistory();
        fill([]);
      });
      fill(await api.history());
      into.append(list, clear);
    },
    async updates(into) {
      const zh = chinese();
      const ru = russian();
      const update = updateLine(await api.updateStatus(), checking !== null, updateCalls, zh, ru);
      installMoved = update.moved;
      into.append(
        update.line,
        toggle(zh ? "检查更新" : ru ? "Проверять обновления" : "Check for updates", "checkUpdates", zh ? "每天向 GitHub 查询一次最新版本。仅在你点击后安装。" : ru ? "Спрашивает GitHub о новой версии раз в день. Установка только по вашему нажатию." : "Asks GitHub once a day for the latest release. Nothing is installed until you click."),
        repositoryLink(() => api.openRepository()),
      );
    },
  };

  const brand = el("div", { class: "brand" }, [
    el("img", { src: "/brand/logo.svg", alt: "", width: "28", height: "28" }),
    el("span", {}, ["openSkydive"]),
  ]);

  const uiLanguage = el("select", { name: "uiLanguage" }, [
    el("option", { value: "en" }, ["English"]),
    el("option", { value: "zh-CN" }, ["简体中文"]),
    el("option", { value: "ru" }, ["Русский"]),
  ]);
  uiLanguage.addEventListener("change", async () => {
    const picked = uiLanguage.value === "zh-CN" || uiLanguage.value === "ru" ? uiLanguage.value : "en";
    uiLanguage.disabled = true;
    try {
      if (await save(() => ({ uiLanguage: picked }), uiLanguage)) await refreshLanguage();
    } finally {
      uiLanguage.value = resolveUiLocale(stored.now.uiLanguage);
      uiLanguage.disabled = false;
    }
  });

  const refreshLanguage = async (): Promise<void> => {
    const next = resolveUiLocale(stored.now.uiLanguage);
    if (next === displayed) return;
    displayed = next;
    voicePane = makeVoicePane();
    voicePane.busy(busy);
    await render();
  };

  let revision = 0;
  const render = async (): Promise<void> => {
    const current = ++revision;
    const labels = chinese() ? ZH_PANES : russian() ? RU_PANES : LABELS;
    root.lang = displayed;
    nav.setAttribute("aria-label", chinese() ? "设置" : russian() ? "Настройки" : "Settings");
    uiLanguage.value = displayed;
    nav.replaceChildren(
      brand,
      ...PANES.map(([id]) => {
        const item = el("button", { type: "button", class: "nav-item" }, [labels[id]]);
        if (id === pane) item.setAttribute("aria-current", "page");
        item.addEventListener("click", () => void show(id));
        return item;
      }),
      el("label", { class: "ui-language" }, [chinese() ? "界面语言" : russian() ? "Язык интерфейса" : "Interface language", uiLanguage]),
    );
    const drawn = pane;
    const content = el("div", { class: "pane-body" });
    const shown = stored.startPage();
    await refusals.whileLoading(async () => {
      await panes[drawn](content);
      if (current !== revision) return; // another page was asked for meanwhile
      drafts.show(drawn, [el("h1", {}, [labels[drawn]]), content]);
      shown();
    });
  };

  const show = async (next: string): Promise<void> => {
    pane = isPane(next) ? next : "models";
    await render();
  };

  await render();
  const update = (next: Settings): void => {
    stored.update(next);
    if (resolveUiLocale(next.uiLanguage) !== displayed) return void refreshLanguage();
    if (pane === "models") void activeModes?.refresh();
  };

  return { show, update, voiceBusy(on) { busy = on; voicePane.busy(on); activeModes?.busy(on); } };
}
