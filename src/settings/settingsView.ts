import { historyDate, historyMeta, outcomeText, shownRequest } from "../core/format";
import { DEMO_MODEL, formatModelRef, isDemoModel, type ModelRef } from "../core/modelRef";
import { reasonOf, wordsIfAny, wordsOf, type Said } from "../core/said";
import { openKeyLost } from "../core/keyTrouble";
import { ACTIONS, findClashes, isGlobal, keysLabel, keysOf, recordedKeys, usedBy, type Action, type Bindings, type Platform, type PressedKeys } from "../core/shortcuts";
import { fill, listed, LOCALES, resolveUiLocale, textIn, type UiLocale, type UiText } from "../i18n";
import { el } from "../ui/dom";
import { repositoryLink } from "../ui/starPrompt";
import { dictationNote } from "../ui/voice";
import { signsIn } from "../core/providers";
import type { View } from "../core/overlayState";
import { modelCheckHint, classifyModelConnection, type HistoryItem, type Install, type Language, type Settings, type SettingsApi, type UpdateStatus } from "./api";
import { Drafts, hasUnsaved } from "./drafts";
import { realtimeInUse, taskModelInUse, tasksInUse } from "./inUse";
import { changed, createModelPicker, whileLocked, TASKS_CHANGED } from "./modelPicker";
import { notesPane } from "./notesPane";
import { savedModels } from "./savedModels";
import { StoredSettings, type Change, type Draw } from "./storedSettings";
import { configuredName, createTaskModes, type TaskModes } from "./taskModes";
import { updatedNotice } from "./updatedNotice";
import { VoicePane } from "./voicePane";

export interface SettingsView {
  /** Settings another window saved: later changes here are made on top of them. */
  update(next: Settings): void;
  show(pane: string): Promise<void>;
  /** Whether a voice is on or a task runs, which locks the Voice page. */
  voiceBusy(on: boolean): void;
}

const PANES = ["models", "voice", "appearance", "shortcuts", "privacy", "notes", "history", "updates"] as const;

type Pane = (typeof PANES)[number];
type SettingsText = UiText["settings"];
/** The settings' text in the language they name. */
const textFor = ({ uiLanguage }: Pick<Settings, "uiLanguage">): SettingsText => textIn(resolveUiLocale(uiLanguage)).settings;
/** Each language by its own name, so a person who reads only that one finds it. */
export const LANGUAGES: [Exclude<Language, "auto">, string][] = [
  ["en", "English"],
  ["zh-CN", "中文（简体）"],
  ["ja", "日本語"],
  ["ko", "한국어"],
  ["es", "Español"],
  ["fr", "Français"],
  ["de", "Deutsch"],
];

const isPane = (pane: string): pane is Pane => PANES.some((id) => id === pane);

/** What the core opens on the first start of a newer version: the Updates page, with a notice. */
const UPDATED = "updated";
const paneOf = (asked: string): Pane => (asked === UPDATED ? "updates" : isPane(asked) ? asked : "models");

const alert = (message: string): HTMLElement => el("p", { role: "alert", class: "alert" }, [message]);

/** What a control is called and does. */
type Named = { label: string; help: string };

function field({ label, help }: Named, control: HTMLElement): HTMLElement {
  return el("label", { class: "field-row" }, [el("span", { class: "label" }, [label]), control, el("span", { class: "hint" }, [help])]);
}

interface Saving {
  follow: (draw: Draw) => void;
  /** Saves one change; when it is refused, the reason shows under the control's row and the answer is false. */
  save: (change: Change, control: HTMLElement) => Promise<boolean>;
}

/** Says in view why a change was refused: under the control's row, or on top of the page now open when that row is gone. */
function explain(reason: string, control: HTMLElement, page: HTMLElement, text: SettingsText): HTMLElement {
  const around = control.closest(".field-row");
  const row = around === null ? control : around;
  const said = alert(row.isConnected ? reason : fill(text.unsavedChange, { reason }));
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

  constructor(private readonly page: HTMLElement, private readonly text: () => SettingsText) {}

  clear(): void {
    for (const said of this.said) said.remove();
    this.said = [];
    this.late = [];
  }

  say(reason: string, control: HTMLElement): void {
    this.sayAgainIfReplaced(reason, control);
    this.said.push(explain(reason, control, this.page, this.text()));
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

/** What saving a model did: nothing for the next task while a realtime model runs the tasks. Empty once another model was saved elsewhere. */
function savedLine(model: ModelRef, now: Settings): string {
  const name = formatModelRef(model);
  if (name !== formatModelRef(now.model)) return "";
  const copy = textIn(resolveUiLocale(now.uiLanguage)).onboarding;
  if (taskModelInUse(now) === "configured") return fill(copy.savedLocally, { model: name });
  return fill(copy.savedNotInUse, {
    model: name, inUse: tasksInUse(now), configuredName: configuredName(model, resolveUiLocale(now.uiLanguage)),
  });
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

const checkPrompt = (id: string, text: SettingsText): string => (signsIn({ id }) ? text.checkPromptPlan : text.checkPrompt);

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
    title.textContent = textIn(resolveUiLocale(now.uiLanguage)).onboarding.addModel;
    why.textContent = instead === null ? "" : ` ${fill(textFor(now).models.notUsed, { name: instead })}`;
    const used = instead === null;
    if (used !== wasUsed) node.open = used || isBusy(node);
    wasUsed = used;
  });
  return node;
}

const fold = (title: string, open: boolean, content: HTMLElement[]): HTMLDetailsElement =>
  el("details", { class: "model-form", ...(open ? { open: "" } : {}) }, [el("summary", {}, [el("h3", {}, [title])]), ...content]);

/** What the last check says: that this is the latest version, that there is a newer one, or why it is not known. */
function checkResult({ available, lastCheck }: UpdateStatus, locale: UiLocale): HTMLElement[] {
  const text = textIn(locale).settings.updates;
  const lines: HTMLElement[] = [];
  if (typeof lastCheck === "object") lines.push(el("p", { class: "warn" }, [fill(text.failed, { reason: wordsOf(lastCheck.failed, locale) })]));
  if (available !== null) lines.push(el("p", { class: "ok" }, [fill(text.available, { version: available.version })]));
  if (lines.length > 0) return lines;
  return [el("p", { class: "hint" }, [lastCheck === "notYet" ? text.notYet : text.latest])];
}

/** Where an install stands, in words; nothing when none was asked for. */
function installResult(install: Install, locale: UiLocale): HTMLElement[] {
  const text = textIn(locale).settings.updates;
  switch (install.state) {
    case "idle":
      return [];
    case "downloading":
      return [el("p", { class: "hint" }, [install.percent === null ? text.downloading : fill(text.downloadingPercent, { percent: install.percent })])];
    case "ready":
      return [el("p", { class: "warn" }, [fill(text.ready, { why: wordsOf(install.why, locale) })])];
    case "installing":
      return [el("p", { class: "hint" }, [text.installing])];
    case "failed":
      return [el("p", { class: "warn" }, [fill(text.notInstalled, { why: wordsOf(install.why, locale) })])];
  }
}

type UpdateCalls = Pick<SettingsApi, "checkForUpdate" | "installUpdate" | "cancelInstall" | "openUpdate">;

/** The running version, what the last check and an install say, and the buttons that go with it. While a check is
 * `running`, `api.checkForUpdate` returns that one. Give `moved` each step of an install. */
function updateLine(first: UpdateStatus, running: boolean, api: UpdateCalls, locale: UiLocale): { line: HTMLElement; moved: (install: Install) => void } {
  const text = textIn(locale).settings;
  let status = first;
  const line = el("div", { "data-part": "update" });
  const result = el("div", { role: "status" });
  const press = (label: string, kind: string, pressed: () => void): HTMLButtonElement => {
    const button = el("button", { type: "button", class: kind }, [label]);
    button.addEventListener("click", pressed);
    return button;
  };
  const { updates } = text;
  const checkNow = press(updates.checkNow, "btn", () => askNow());
  const cancel = press(updates.cancel, "btn", () => void api.cancelInstall());
  const install = press(updates.install, "btn primary", () => {
    if (status.available === null) return;
    if (status.install.state !== "ready") moved({ state: "downloading", percent: null });
    api.installUpdate(status.available.version).catch((error: unknown) => moved({ state: "failed", why: reasonOf(error, locale) }));
  });
  const download = (kind: string): HTMLButtonElement =>
    press(updates.download, kind, () => {
      line.querySelector("[role=alert]")?.remove();
      api.openUpdate().catch((error: unknown) => line.append(alert(reasonOf(error, locale))));
    });
  const buttons = (): HTMLButtonElement[] => {
    if (status.install.state === "downloading") return [cancel];
    if (status.install.state === "installing") return [];
    if (status.available === null) return [checkNow];
    return status.canInstall ? [install, download("btn"), checkNow] : [download("btn primary"), checkNow];
  };
  const show = (): void => {
    result.replaceChildren(...checkResult(status, locale), ...installResult(status.install, locale));
    line.replaceChildren(el("p", {}, [`openSkydive ${status.current}`]), result, el("div", { class: "actions" }, buttons()));
  };
  const moved = (now: Install): void => {
    status = { ...status, install: now };
    show();
  };
  const askNow = (): void => {
    checkNow.disabled = true;
    result.replaceChildren(el("p", { class: "hint" }, [text.checking]));
    void api
      .checkForUpdate()
      .catch((error: unknown): UpdateStatus => ({ ...status, lastCheck: { failed: reasonOf(error, locale) } }))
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

/** Why, when this very key has another action already under another name: by its place, from an earlier version. */
function usedElsewhere(action: Action, pressed: PressedKeys, bindings: Bindings, platform: Platform, text: SettingsText): string | null {
  const now = usedBy(pressed, bindings, platform);
  return now === undefined || now === action ? null : fill(text.shortcuts.usedBy, { keys: keysLabel(pressed.letter, platform), actions: text.actions[now] });
}

/** Why these keys cannot be bound to the action, or `null` when they can. */
function refusal(action: Action, pressed: PressedKeys, bindings: Bindings, platform: Platform, locale: UiLocale): string | null {
  const text = textIn(locale).settings;
  const keys = recordedKeys(action, pressed, platform);
  if (isGlobal(action) && !keys.includes("+")) {
    return platform === "mac" ? text.shortcuts.needsModifierMac : text.shortcuts.needsModifier;
  }
  const clash = findClashes({ ...bindings, [action]: keys })[0];
  if (clash === undefined) return usedElsewhere(action, pressed, bindings, platform, text);
  const actions = listed(clash.actions.map((each) => text.actions[each]), locale);
  return fill(text.shortcuts.usedBy, { keys: keysLabel(clash.keys, platform), actions });
}

/** Tab alone moves on to the next control, so it is not recorded. */
const isLeaving = (keys: string): boolean => keys === "Tab" || keys === "Shift+Tab";

/** A button that shows an action's keys; click it, then press new keys. Esc or leaving it cancels. */
function keyRecorder(action: Action, shown: string, asks: string, pressed: (keys: PressedKeys) => void): HTMLButtonElement {
  const button = el("button", { type: "button", class: "btn key-recorder", "data-action": action }, [shown]);
  let recording = false;
  const showKeys = (text: string, listening: boolean): void => {
    recording = listening;
    button.textContent = text;
  };
  button.addEventListener("click", () => {
    showKeys(asks, true);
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
  text: SettingsText,
): HTMLElement {
  const parts: HTMLElement[] = [el("span", { class: "label" }, [text.actions[action]]), keyRecorder(action, shown, text.shortcuts.press, (keys) => record(action, keys))];
  if (changed) {
    const button = el("button", { type: "button", class: "btn link" }, [text.shortcuts.reset]);
    button.addEventListener("click", () => reset(action));
    parts.push(button);
  }
  if (note !== null) parts.push(el("span", { class: "hint" }, [note]));
  return el("div", { class: "field-row shortcut-row" }, parts);
}

interface PrivateModeDeps extends Saving {
  running: () => Promise<string[]>;
}

/** The Private mode switch and, while it is on, the app it shares. */
function privateModeRows({ follow, save, running }: PrivateModeDeps, locale: UiLocale): HTMLElement[] {
  const text = textIn(locale).settings.privacy;
  const input = el("input", { type: "checkbox" });
  const row = field(text.private, input);
  const shared = el("div", { "data-part": "shared-app" });
  let drawShared: Draw = () => {};
  input.addEventListener("change", () => {
    const privateMode = input.checked;
    void save(() => ({ privateMode }), input);
  });
  follow((stored) => {
    input.checked = stored.privateMode;
    if (!stored.privateMode) shared.replaceChildren();
    else if (!shared.hasChildNodes()) drawShared = addSharedApp(shared, stored, running(), save, locale);
    drawShared(stored);
  });
  return [row, shared];
}

/** Adds the choice of the running app to share, with the app picked earlier on top when it is not running now. */
function addSharedApp(into: HTMLElement, initial: Settings, running: Promise<string[]>, save: Saving["save"], locale: UiLocale): Draw {
  const text = textIn(locale).settings.privacy;
  const select = el("select");
  const row = field(text.shared, select);
  let stored = initial;
  let apps: string[] = [];
  const draw: Draw = (next) => {
    stored = next;
    const picked = stored.privateApp;
    const names = picked === null || apps.includes(picked) ? apps : [picked, ...apps];
    select.replaceChildren(el("option", { value: "" }, [text.pickApp]), ...names.map((name) => el("option", { value: name }, [name])));
    select.value = picked === null ? "" : picked;
  };
  running.then(
    (found) => {
      apps = found;
      draw(stored);
    },
    (error: unknown) => row.after(alert(reasonOf(error, locale))),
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
export async function createSettingsView(root: HTMLElement, api: SettingsApi, initial: string, voice: boolean, voiceWhy: Said | null = null, onDevice?: boolean): Promise<SettingsView> {
  const stored = new StoredSettings(await api.load(), (next) => api.save(next));
  const follow = (draw: Draw): void => stored.follow(draw);
  const locale = (): UiLocale => resolveUiLocale(stored.now.uiLanguage);
  const settingsText = (): SettingsText => textFor(stored.now);
  let pane = paneOf(initial);
  let justUpdated = initial === UPDATED;
  const body = el("section", { class: "pane" });
  const nav = el("nav");
  root.replaceChildren(el("div", { class: "settings" }, [nav, body]));

  /** Looks again, on the open Models page, which modes can be picked: a key may have been saved elsewhere. */
  let activeModes: TaskModes | undefined;
  let busy = false;

  const refusals = new Refusals(body, () => textFor(stored.now));
  const drafts = new Drafts<Pane>(body);
  const save = async (change: Change, control: HTMLElement): Promise<boolean> => {
    refusals.clear();
    try {
      await stored.change(change);
      return true;
    } catch (error) {
      refusals.say(reasonOf(error, locale()), control);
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

  type Switch = "showMascot" | "confirmRisky" | "confirmAll" | "pauseOnInput" | "backgroundInput" | "voiceApprovals" | "keepHistory" | "mcpEnabled" | "micOn" | "keepListening" | "speakAnswers" | "showShortcutHints" | "checkUpdates";
  const toggle = (named: Named, key: Switch) => {
    const input = el("input", { type: "checkbox" });
    follow((now) => (input.checked = now[key]));
    input.addEventListener("change", () => {
      const on = input.checked;
      void save(() => ({ [key]: on }), input);
    });
    return field(named, input);
  };

  /** Normal or Safe mode: one saved switch, shown as the two things it chooses between. */
  const askingModes = (text: SettingsText["privacy"]["asking"]): HTMLElement => {
    const rows = ([["normal", false], ["safe", true]] as const).map(([mode, asks]) => {
      const hintId = `asking-${mode}-hint`;
      const input = el("input", { type: "radio", name: "asking", value: mode, "aria-describedby": hintId });
      follow((now) => (input.checked = now.confirmRisky === asks));
      input.addEventListener("change", () => void save(() => ({ confirmRisky: asks }), group));
      return el("div", { class: "mode-row" }, [
        el("label", {}, [input, el("span", { class: "mode-name" }, [text[mode].label])]),
        el("span", { class: "hint", id: hintId }, [text[mode].help]),
      ]);
    });
    const group = el("div", { role: "radiogroup", "aria-label": text.title, "data-part": "asking" }, rows);
    return group;
  };

  const dictationToggle = (named: Named, key: Switch) => (voice ? toggle(named, key) : unavailableToggle(named.label, voiceUnavailable()));

  /** A switch shown off and greyed out, which saves nothing. */
  const unavailableToggle = (label: string, why: string) => {
    const input = el("input", { type: "checkbox" });
    input.disabled = true;
    return field({ label, help: why }, input);
  };
  const voiceUnavailable = (): string => wordsIfAny(voiceWhy, locale()) ?? settingsText().appearance.noVoice;

  const setupCheck = (): HTMLElement => {
    const text = settingsText().models;
    const run = el("button", { type: "button", class: "btn" }, [text.check]);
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
      const copy = textIn(locale()).onboarding;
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
            const { name, status, text: found } = row;
            const label = status === "ok" ? copy.localCheckOk : status === "missing" ? copy.localCheckActionNeeded : copy.localCheckWarn;
            const hint = modelCheckHint(row, locale());
            return el("p", { class: status === "ok" ? "ok" : "warn", ...(name === undefined ? {} : { "data-row": name }) }, [
              label + " · " + wordsOf(found, locale()) + hint,
            ]);
          }),
        );
      } catch (error) {
        if (revision === current) results.textContent = reasonOf(error, locale());
      } finally {
        run.disabled = online.checked = false;
        online.disabled = localOnly;
      }
    });
    return el("div", { "data-part": "setup-check" }, [
      run,
      field(text.online, online),
      results,
    ]);
  };

  /** Filled in when the check answers, a few seconds later; the pane is usable meanwhile. */
  const localModelLine = (): HTMLElement => {
    const line = el("div", { "data-part": "local-model" }, [el("p", { class: "hint" }, [settingsText().checking])]);
    api.localModelStatus().then(
      (found) => {
        const parts = [el("p", { class: found.status === "ok" ? "ok" : "warn" }, [wordsOf(found.text, locale())])];
        if (found.fix !== null) parts.push(el("p", { class: "hint" }, [wordsOf(found.fix, locale())]));
        line.replaceChildren(...parts);
      },
      (error: unknown) => line.replaceChildren(el("p", { class: "warn" }, [fill(settingsText().models.localUnchecked, { reason: reasonOf(error, locale()) })])),
    );
    return line;
  };

  /** The Start at login switch. The system's login item is its only state, so it asks the system each time it is drawn. */
  const startAtLoginRow = async (): Promise<HTMLElement> => {
    const text = settingsText().appearance;
    const row = el("div", { "data-part": "start-at-login" });
    /** Draws what the system says and returns it, or null when the system cannot be read. */
    const redraw = async (): Promise<boolean | null> => {
      let on: boolean;
      try {
        on = await api.startAtLogin();
      } catch (error) {
        row.replaceChildren(unavailableToggle(text.login.label, fill(text.loginUnread, { reason: reasonOf(error, locale()) })));
        return null;
      }
      const input = el("input", { type: "checkbox" });
      input.checked = on;
      input.addEventListener("change", async () => {
        refusals.clear();
        const asked = input.checked;
        // Locked until redraw() draws a fresh switch, so a second change cannot be compared with the first one's answer.
        input.disabled = true;
        try {
          await api.setStartAtLogin(asked);
        } catch (error) {
          await redraw();
          refusals.say(reasonOf(error, locale()), row);
          return;
        }
        // The system can accept a change and keep the item as it was, for example one it cannot remove.
        const now = await redraw();
        if (now !== null && now !== asked) {
          refusals.say(now ? text.loginStillOn : text.loginStillOff, row);
        }
      });
      row.replaceChildren(field(text.login, input));
      return on;
    };
    await redraw();
    return row;
  };

  // Cloud voice does not start with the bar on Linux (`voiceOnOpen` in main.ts).
  const makeVoicePane = () => new VoicePane({ locale: locale(), setup: api.voiceSetup, keeper: api.voiceKeeper, startsWithBar: api.platform() !== "linux",
    dictation: dictationNote({ available: voice, reason: wordsIfAny(voiceWhy, locale()), onDevice }, textIn(locale()).dictation) });

  let voicePane = makeVoicePane();
  let displayed = locale();
  const panes: Record<Pane, (into: HTMLElement) => Promise<void>> = {
    async models(into) {
      const { models: text, save: saveLabel } = settingsText();
      const demoOn = el("p", { class: "ok" }, [text.demoOn]);
      const demo = el("button", { type: "button", class: "btn" }, [text.useDemo]);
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
          openRepository: () => api.openRepository(),
          keyStatus: (provider, server) => api.keyStatus(provider, server),
          storeKey: async (variable, key, server) => {
            await api.storeKey(variable, key, server);
            await modes.refresh();
          },
          saveModel: async (change) => {
            await stored.change(({ model, customAddress, serverAddresses }) => changed({ model, customAddress, serverAddresses }, change));
            refusals.clear();
          },
          chatgpt: api.chatgpt,
          ...(api.openKeyPage === undefined ? {} : { openKeyPage: (provider) => api.openKeyPage!(provider) }),
        },
        {
          inUse: stored.now,
          tasks: () => stored.now,
          saveLabel,
          locale: locale(),
          actions: [demo],
          saved: ({ model }) => {
            saved.say(model, stored.now);
            verifyHint.textContent = checkPrompt(model.provider, settingsText());
            verifyHint.hidden = isDemoModel(model) || stored.now.privateMode;
            drafts.forget("models", picker, () => void render());
          },
          refused: (reason) => refusals.sayForForm(reason, picker),
        },
      );
      picker.dataset["draft"] = "model";
      follow(() => picker.dispatchEvent(new Event(TASKS_CHANGED)));
      picker.addEventListener("input", () => {
        saved.clear();
        verifyHint.hidden = true;
      });
      picker.addEventListener("change", () => (verifyHint.hidden = true));
      demo.addEventListener("click", async () => {
        if (!(await whileLocked(demo, () => save(() => ({ model: DEMO_MODEL }), picker)))) return;
        picker.reset();
        drafts.forget("models", picker, () => {});
        await show("models");
      });
      const copy = textIn(resolveUiLocale(stored.now.uiLanguage)).onboarding;
      into.append(
        savedModels({ follow, save, switched: render }),
        modelSection(follow, [
          demoOn,
          picker,
          el("p", { class: "hint" }, [text.aboutDemo]),
        ]),
        saved.node,
        verifyHint,
      );
      into.append(
        fold(copy.liveModels, stored.now.taskModel !== "configured", [modes.node]),
        fold(copy.clickHelper, false, [el("p", { class: "hint" }, [copy.aboutClickHelper]), localModelLine()]),
        fold(copy.checkWholeSetup, false, [setupCheck()]),
      );
    },
    async voice(into) {
      into.append(voicePane.node);
      const { dictationTitle, keepListening, speakAnswers } = settingsText();
      into.append(el("h3", {}, [dictationTitle]), dictationToggle(keepListening, "keepListening"), toggle(speakAnswers, "speakAnswers"));
      follow((now) => voicePane.draw(now));
      voicePane.open();
    },
    async appearance(into) {
      const text = settingsText().appearance;
      into.append(
        toggle(text.mascot, "showMascot"),
        dictationToggle(text.mic, "micOn"),
      );
      into.append(await startAtLoginRow());
      const language = el("select", { name: "language" });
      const languages: [Language, string][] = [["auto", text.automatic], ...LANGUAGES];
      language.replaceChildren(...languages.map(([value, label]) => el("option", { value }, [label])));
      follow((now) => (language.value = now.language));
      language.addEventListener("change", () => {
        const picked = language.value as Language;
        void save(() => ({ language: picked }), language);
      });
      into.append(el("h3", {}, [text.languageTitle]), field(text.language, language));
    },
    async shortcuts(into) {
      const text = settingsText();
      const bindings = (await api.bindings()) as Bindings;
      const platform = api.platform();
      const { open } = await api.keyTrouble();
      const recorderOf = (action: Action): HTMLElement => into.querySelector(`[data-action="${action}"]`) as HTMLElement;
      const store = async (action: Action, change: (shortcuts: Record<string, string>) => Record<string, string>): Promise<void> => {
        if (await save((now) => ({ shortcuts: change(now.shortcuts) }), recorderOf(action))) await show("shortcuts");
      };
      const record = (action: Action, pressed: PressedKeys): void => {
        refusals.clear();
        const refused = refusal(action, pressed, bindings, platform, locale());
        if (refused !== null) return refusals.say(refused, recorderOf(action));
        void store(action, (shortcuts) => ({ ...shortcuts, [action]: recordedKeys(action, pressed, platform) }));
      };
      const reset = (action: Action): void => void store(action, ({ [action]: _dropped, ...rest }) => rest);
      const row = (action: Action): HTMLElement =>
        shortcutRow(
          action,
          bindings[action] === "" ? text.shortcuts.notSet : keysLabel(bindings[action], platform),
          action in stored.now.shortcuts,
          action === "toggle" && open !== null ? openKeyLost(open, platform, locale()) : action === "mic" && !voice ? voiceUnavailable() : null,
          record,
          reset,
          text,
        );
      into.append(
        el("h3", {}, [text.shortcuts.anywhere]),
        ...ACTIONS.filter(isGlobal).map(row),
        el("p", { class: "hint" }, [text.shortcuts.stop]),
        el("h3", {}, [text.shortcuts.panel]),
        ...ACTIONS.filter((action) => !isGlobal(action)).map(row),
        el("p", { class: "hint" }, [text.shortcuts.about]),
        toggle(text.shortcuts.hints, "showShortcutHints"),
      );
    },
    async privacy(into) {
      const text = settingsText().privacy;
      into.append(
        el("h3", {}, [text.asking.title]),
        askingModes(text.asking),
        toggle(text.all, "confirmAll"),
        toggle(text.pause, "pauseOnInput"),
        toggle(text.byVoice, "voiceApprovals"),
        ...(api.platform() === "windows" ? [toggle(text.direct, "backgroundInput")] : []),
        ...privateModeRows({ follow, save, running: () => api.runningApps() }, displayed),
        toggle(text.history, "keepHistory"),
        toggle(text.mcp, "mcpEnabled"),
      );
    },
    notes: (into) => notesPane(into, api, displayed),
    async history(into) {
      const text = settingsText().history;
      const list = el("ul", { "data-part": "history", class: "history" });
      const show = (entries: HistoryItem[]) => {
        if (entries.length === 0) return list.replaceChildren(el("li", { class: "empty" }, [text.empty]));
        list.replaceChildren(
          ...entries.map((entry) =>
            el("li", { "data-outcome": entry.outcome }, [
              el("span", { class: "request" }, [shownRequest(entry.request, displayed)]),
              el("span", { class: "summary" }, [entry.summary || outcomeText(entry.outcome, displayed)]),
              el("span", { class: "meta" }, [historyMeta(entry.steps, entry.durationMs, displayed)]),
              el("span", { class: "when" }, [historyDate(entry.atMs, displayed)]),
            ]),
          ),
        );
      };
      const clear = el("button", { type: "button", class: "btn" }, [text.clear]);
      clear.addEventListener("click", async () => {
        refusals.clear();
        try {
          await api.clearHistory();
          show([]);
        } catch (error) {
          refusals.say(reasonOf(error, locale()), clear);
        }
      });
      show(await api.history());
      into.append(list, clear);
    },
    async updates(into) {
      const text = settingsText();
      const status = await api.updateStatus();
      const update = updateLine(status, checking !== null, updateCalls, displayed);
      installMoved = update.moved;
      if (justUpdated) into.append(await updatedNotice(status.current, api, displayed, () => (justUpdated = false)));
      into.append(
        update.line,
        toggle(text.updates.daily, "checkUpdates"),
        repositoryLink(() => api.openRepository(), displayed),
      );
    },
  };

  const brand = el("div", { class: "brand" }, [
    el("img", { src: "/brand/logo.svg", alt: "", width: "28", height: "28" }),
    el("span", {}, ["openSkydive"]),
  ]);

  const likeSystem = el("option", { value: "system" });
  const uiLanguage = el("select", { name: "uiLanguage" }, [likeSystem, ...LOCALES.map(([tag, name]) => el("option", { value: tag }, [name]))]);
  const pickedLanguage = (): string => stored.now.uiLanguage ?? "system";
  uiLanguage.addEventListener("change", async () => {
    const picked = uiLanguage.value === "system" ? "system" : resolveUiLocale(uiLanguage.value);
    uiLanguage.disabled = true;
    try {
      if (await save(() => ({ uiLanguage: picked }), uiLanguage)) await refreshLanguage();
    } finally {
      uiLanguage.value = pickedLanguage();
      uiLanguage.disabled = false;
    }
  });

  const refreshLanguage = async (): Promise<void> => {
    const next = locale();
    if (next === displayed) return;
    displayed = next;
    voicePane = makeVoicePane();
    voicePane.busy(busy);
    await render();
  };

  let revision = 0;
  const render = async (): Promise<void> => {
    const current = ++revision;
    const text = settingsText();
    root.lang = displayed;
    nav.setAttribute("aria-label", text.title);
    likeSystem.textContent = text.uiLanguageSystem;
    uiLanguage.value = pickedLanguage();
    nav.replaceChildren(
      brand,
      ...PANES.map((id) => {
        const item = el("button", { type: "button", class: "nav-item" }, [text.panes[id]]);
        if (id === pane) item.setAttribute("aria-current", "page");
        item.addEventListener("click", () => void show(id));
        return item;
      }),
      el("label", { class: "ui-language" }, [text.uiLanguage, uiLanguage]),
    );
    const drawn = pane;
    const content = el("div", { class: "pane-body" });
    const shown = stored.startPage();
    await refusals.whileLoading(async () => {
      await panes[drawn](content);
      if (current !== revision) return; // another page was asked for meanwhile
      drafts.show(drawn, [el("h1", {}, [text.panes[drawn]]), content]);
      shown();
    });
  };

  const show = async (next: string): Promise<void> => {
    pane = paneOf(next);
    justUpdated ||= next === UPDATED;
    await render();
  };

  await render();
  const update = (next: Settings): void => {
    stored.update(next);
    uiLanguage.value = pickedLanguage();
    if (resolveUiLocale(next.uiLanguage) !== displayed) return void refreshLanguage();
    if (pane === "models") void activeModes?.refresh();
  };

  return { show, update, voiceBusy(on) { busy = on; voicePane.busy(on); activeModes?.busy(on); } };
}
